// Package control reads what a person has set on the web page: active and paused repositories. It also keeps which accounts
// the names in the settings belong to.
package control

import (
	"errors"
	"io/fs"
	"log/slog"
	"net/url"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"time"

	"github.com/the78mole/ClawDiggerTunnelVision/internal/repository"
)

// Access to a repository.
type Access int

const (
	None   Access = iota
	Ending        // deactivated a short time ago: what has begun is finished
	Full
)

var words = map[Access]string{None: "none", Ending: "ending", Full: "full"}

// MarshalText gives the word for it.
func (a Access) MarshalText() ([]byte, error) {
	if word, known := words[a]; known {
		return []byte(word), nil
	}
	return nil, errors.New("no access of this kind")
}

// UnmarshalText reads one of these words. Another one is an error, and then there is no access.
func (a *Access) UnmarshalText(text []byte) error {
	*a = None
	for access, word := range words {
		if word == string(text) {
			*a = access
			return nil
		}
	}
	return errors.New("no access of this kind")
}

// Patience after a repository was deactivated. A batch takes up to a day, and failures are repeated for some hours.
const Patience = 48 * time.Hour

const prefix, ended = "active-", " ended"

// Repositories are those of the settings and those that were activated on the web page.
type Repositories struct {
	Fixed   []string
	Publish []string // those of Fixed in which the service writes
	Folder  string
	Now     func() time.Time
}

// Access says what is possible for a repository. Whatever is not clear counts as None.
func (r Repositories) Access(name string) Access {
	for _, fixed := range r.Fixed {
		if strings.EqualFold(fixed, name) {
			return Full
		}
	}
	files, err := os.ReadDir(r.Folder)
	if err != nil {
		slog.Error("the repositories of the web page are not readable", "error", err)
		return None
	}
	best := None
	for _, file := range files {
		quoted, found := strings.CutPrefix(file.Name(), prefix)
		if !found || !file.Type().IsRegular() {
			continue
		}
		if known, err := url.PathUnescape(quoted); err != nil || !strings.EqualFold(known, name) {
			continue
		}
		best = max(best, r.state(filepath.Join(r.Folder, file.Name())))
	}
	return best
}

func (r Repositories) state(path string) Access {
	content, err := os.ReadFile(path)
	if err != nil {
		return None
	}
	switch string(content) {
	case "publish", "quiet":
		return Full
	case "publish" + ended, "quiet" + ended:
		if facts, err := os.Stat(path); err == nil && r.Now().Sub(facts.ModTime()) < Patience {
			return Ending
		}
	}
	return None
}

// Active are the repositories in which the service works: those of the settings, and those of the web page.
//
// @relation(REV-086, scope=function)
func (r Repositories) Active() ([]string, error) {
	found := append([]string{}, r.Fixed...)
	files, err := os.ReadDir(r.Folder)
	if errors.Is(err, fs.ErrNotExist) { // without the web page
		return found, nil
	} else if err != nil {
		return found, err
	}
	for _, file := range files {
		quoted, activated := strings.CutPrefix(file.Name(), prefix)
		if !activated || !file.Type().IsRegular() {
			continue
		}
		name, err := url.PathUnescape(quoted)
		if err != nil || !repository.Valid(name) || r.isFixed(name) {
			continue
		}
		if r.state(filepath.Join(r.Folder, file.Name())) == Full {
			found = append(found, name)
		}
	}
	return found, nil
}

func (r Repositories) isFixed(name string) bool {
	return slices.ContainsFunc(r.Fixed, func(fixed string) bool { return strings.EqualFold(fixed, name) })
}

// Publishes says whether the service writes into this repository. The settings decide for those that they contain.
func (r Repositories) Publishes(name string) bool {
	if r.isFixed(name) {
		return slices.Contains(r.Publish, name)
	}
	content, err := os.ReadFile(filepath.Join(r.Folder, prefix+url.PathEscape(name)))
	return err == nil && string(content) == "publish"
}
