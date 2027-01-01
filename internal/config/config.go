// Package config reads what the programs in Go need from clawdigger.yml: the blocks github, anthropic and
// repositories, and the folder control. The service checks the rest.
//
// Every error names the line, because a typing error must not silently switch off a restriction.
package config

import (
	"bytes"
	"errors"
	"fmt"
	"io"
	"net/url"
	"os"
	"regexp"
	"strconv"

	"go.yaml.in/yaml/v3"

	"github.com/the78mole/ClawDiggerTunnelVision/internal/repository"
)

const maxFile = 100_000

// Settings of the broker.
type Settings struct {
	URL          string // of the web page of GitHub, without a slash at the end
	AppID        int64
	AppKeyFile   string
	ModelKeyFile string
	Repositories []string
	Control      string // folder with what a person has set on the web page
}

// Load reads the file.
func Load(path string) (Settings, error) {
	file, err := os.Open(path)
	if err != nil {
		return Settings{}, err
	}
	defer file.Close()
	data, err := io.ReadAll(io.LimitReader(file, maxFile+1))
	if err != nil {
		return Settings{}, err
	}
	found, err := Parse(data)
	if err != nil {
		return Settings{}, fmt.Errorf("%s, %w", path, err)
	}
	return found, nil
}

// Parse reads the content of the file.
func Parse(data []byte) (Settings, error) {
	found := Settings{URL: "https://github.com", Control: "/control"}
	if len(data) > maxFile {
		return found, errors.New("line 1: the file is too long")
	}
	var document, second yaml.Node
	decoder := yaml.NewDecoder(bytes.NewReader(data))
	if err := decoder.Decode(&document); errors.Is(err, io.EOF) {
		return found, errors.New("line 1: the file is empty")
	} else if err != nil {
		return found, err
	}
	if err := decoder.Decode(&second); !errors.Is(err, io.EOF) {
		return found, errors.New("line 1: only one YAML document is possible")
	}
	if err := noAliases(&document); err != nil {
		return found, err
	}
	top, err := mapping(document.Content[0], nil, "github", "anthropic", "repositories")
	if err != nil {
		return found, err
	}
	github, err := mapping(top["github"], []string{"app_id", "private_key_file", "url"}, "app_id", "private_key_file")
	if err != nil {
		return found, err
	}
	anthropic, err := mapping(top["anthropic"], []string{"api_key_file"}, "api_key_file")
	if err != nil {
		return found, err
	}
	id, err := strconv.ParseInt(github["app_id"].Value, 10, 64)
	if err != nil || id < 1 || id > 1e12 || github["app_id"].Tag != "!!int" {
		return found, fail(github["app_id"], "expected a whole number from 1 to 1000000000000")
	}
	found.AppID = id
	if found.AppKeyFile, err = text(github["private_key_file"]); err != nil {
		return found, err
	}
	if found.ModelKeyFile, err = text(anthropic["api_key_file"]); err != nil {
		return found, err
	}
	if node := github["url"]; node != nil {
		if found.URL, err = text(node); err != nil {
			return found, err
		}
		if !address.MatchString(found.URL) {
			return found, fail(node, "expected an address such as https://github.example.com, without a path")
		}
		if _, err := url.Parse(found.URL); err != nil {
			return found, fail(node, "expected an address such as https://github.example.com, without a path")
		}
	}
	if node := top["control"]; node != nil {
		if found.Control, err = text(node); err != nil {
			return found, err
		}
	}
	list := top["repositories"]
	if list.Kind != yaml.SequenceNode || len(list.Content) == 0 {
		return found, fail(list, "expected a list with at least one repository")
	}
	for _, node := range list.Content {
		name, err := text(node)
		if err != nil {
			return found, err
		}
		if !repository.Valid(name) {
			return found, fail(node, "expected a repository as owner/name")
		}
		found.Repositories = append(found.Repositories, name)
	}
	return found, nil
}

var address = regexp.MustCompile(`^https://[A-Za-z0-9.-]+(:[0-9]+)?$`)

func fail(node *yaml.Node, reason string) error { return fmt.Errorf("line %d: %s", node.Line, reason) }

func noAliases(node *yaml.Node) error {
	if node.Kind == yaml.AliasNode {
		return fail(node, "aliases are not possible")
	}
	for _, inner := range node.Content {
		if err := noAliases(inner); err != nil {
			return err
		}
	}
	return nil
}

// mapping gives the values by their keys. Without known, unknown keys are left to the service.
func mapping(node *yaml.Node, known []string, required ...string) (map[string]*yaml.Node, error) {
	if node.Kind != yaml.MappingNode {
		return nil, fail(node, "expected settings")
	}
	allowed := map[string]bool{}
	for _, name := range known {
		allowed[name] = true
	}
	found := map[string]*yaml.Node{}
	for i := 0; i+1 < len(node.Content); i += 2 {
		key, value := node.Content[i], node.Content[i+1]
		if known != nil && !allowed[key.Value] {
			return nil, fail(key, fmt.Sprintf("unknown setting %q", key.Value))
		}
		if found[key.Value] != nil {
			return nil, fail(key, fmt.Sprintf("%q is set twice", key.Value))
		}
		found[key.Value] = value
	}
	for _, name := range required {
		if found[name] == nil {
			return nil, fail(node, "missing: "+name)
		}
	}
	return found, nil
}

func text(node *yaml.Node) (string, error) {
	if node.Kind != yaml.ScalarNode || node.Tag != "!!str" || node.Value == "" {
		return "", fail(node, "expected a text")
	}
	return node.Value, nil
}
