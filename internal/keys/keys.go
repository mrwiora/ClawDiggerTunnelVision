// Package keys asks the broker, the only program that has keys. This process reads content of strangers, so it must never
// have a key itself: without the broker nothing goes on, and there is no other way.
//
// @relation(REV-019, scope=file)
package keys

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net"
	"net/http"
	"time"

	"github.com/the78mole/ClawDiggerTunnelVision/internal/github"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/platform"
)

const maxAnswer = 20 << 20

// Broker behind a Unix socket.
type Broker struct{ client *http.Client }

// New does not connect yet, so the broker can start later.
func New(socket string) *Broker {
	return &Broker{&http.Client{
		Timeout: 3 * time.Minute, // GitHub is asked many times for the repositories of a large installation
		// No variable of the environment and no address can lead past the broker.
		Transport: &http.Transport{DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
			return (&net.Dialer{}).DialContext(ctx, "unix", socket)
		}},
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}}
}

// Token for one repository and one purpose.
func (b *Broker) Token(ctx context.Context, repository, purpose string) (string, error) {
	var answer struct{ Token string }
	err := b.ask(ctx, http.MethodPost, "/v1/token", map[string]string{"repository": repository, "purpose": purpose}, &answer)
	return present(answer.Token, err)
}

// Name of the account with which the app writes.
func (b *Broker) Name(ctx context.Context) (string, error) {
	var answer struct{ Name string }
	err := b.ask(ctx, http.MethodGet, "/v1/app", nil, &answer)
	return present(answer.Name, err)
}

// Installed are the repositories in which the app is installed, with their default branches.
func (b *Broker) Installed(ctx context.Context) (map[string]string, error) {
	var answer struct{ Repositories map[string]string }
	err := b.ask(ctx, http.MethodGet, "/v1/repositories", nil, &answer)
	if err == nil && answer.Repositories == nil {
		err = &github.Error{Text: "the broker gave no usable answer"}
	}
	return answer.Repositories, err
}

// Repositories are the same, with their numbers on the platform.
func (b *Broker) Repositories(ctx context.Context) ([]platform.Installed, error) {
	var answer struct {
		Repositories map[string]string
		Numbers      map[string]int64
	}
	if err := b.ask(ctx, http.MethodGet, "/v1/repositories", nil, &answer); err != nil {
		return nil, err
	}
	if answer.Repositories == nil {
		return nil, &github.Error{Text: "the broker gave no usable answer"}
	}
	found := make([]platform.Installed, 0, len(answer.Repositories))
	for name, branch := range answer.Repositories {
		if answer.Numbers[name] <= 0 {
			return nil, &github.Error{Text: "the broker gave no number for a repository"}
		}
		found = append(found, platform.Installed{Number: answer.Numbers[name], Name: name, Branch: branch})
	}
	return found, nil
}

func present(text string, err error) (string, error) {
	if err == nil && text == "" {
		err = &github.Error{Text: "the broker gave no usable answer"}
	}
	return text, err
}

// ask gives errors of GitHub with their status. Without an answer of the broker it is 0, so the service tries again.
func (b *Broker) ask(ctx context.Context, method, path string, question, answer any) error {
	var body io.Reader
	if question != nil {
		data, err := json.Marshal(question)
		if err != nil {
			return err
		}
		body = bytes.NewReader(data)
	}
	request, err := http.NewRequestWithContext(ctx, method, "http://broker"+path, body)
	if err != nil {
		return err
	}
	response, err := b.client.Do(request)
	if err != nil {
		return &github.Error{Text: "the broker does not answer: " + err.Error()}
	}
	defer response.Body.Close()
	data, err := io.ReadAll(io.LimitReader(response.Body, maxAnswer))
	if err != nil {
		return &github.Error{Text: "the broker does not answer: " + err.Error()}
	}
	if response.StatusCode != http.StatusOK {
		var refused struct {
			Error  string
			Status int
		}
		if json.Unmarshal(data, &refused) != nil || refused.Error == "" {
			return &github.Error{Text: "the broker gave no usable answer"}
		}
		return &github.Error{Status: refused.Status, Text: refused.Error}
	}
	if json.Unmarshal(data, answer) != nil {
		return &github.Error{Text: "the broker gave no usable answer"}
	}
	return nil
}
