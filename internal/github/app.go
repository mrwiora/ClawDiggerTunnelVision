// Package github proves to GitHub that requests come from the GitHub App, and gets access tokens for single
// repositories. https://docs.github.com/apps/creating-github-apps/authenticating-with-a-github-app
//
// @relation(REV-019, scope=file)
package github

import (
	"bytes"
	"context"
	"crypto"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha256"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strings"
	"sync"
	"time"

	"github.com/the78mole/ClawDiggerTunnelVision/internal/repository"
)

const (
	publicURL = "https://github.com"
	version   = "2022-11-28" // also known to older versions of GitHub Enterprise Server
	maxAnswer = 16 << 20
	maxPages  = 20
	// A token ends after an hour. This long before, there is a new one.
	reserve = 5 * time.Minute
)

// Error of GitHub, or 0 as the status if there was no answer.
type Error struct {
	Status int
	Text   string
}

func (e *Error) Error() string { return e.Text }

// Permissions of a token, such as contents: read.
type Permissions map[string]string

// App is the GitHub App.
type App struct {
	api    string
	id     int64
	key    *rsa.PrivateKey
	client *http.Client
	now    func() time.Time

	mutex  sync.Mutex
	tokens map[string]Token
	name   string
}

// Token gives access to one repository.
type Token struct {
	Secret string
	Until  time.Time
}

// String keeps the secret out of logs.
func (Token) String() string { return "(token)" }

// API is the address of the API that belongs to the web page url.
func API(url string) string {
	if url == publicURL {
		return "https://api.github.com"
	}
	return url + "/api/v3"
}

// New takes the key as GitHub gives it, in a PEM file.
func New(url string, id int64, key string) (*App, error) {
	parsed, err := parseKey(key)
	if err != nil {
		return nil, err
	}
	return &App{api: API(url), id: id, key: parsed, now: time.Now, tokens: map[string]Token{}, client: &http.Client{
		Timeout: 30 * time.Second,
		// A redirect would send the token to another address.
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}}, nil
}

func parseKey(text string) (*rsa.PrivateKey, error) {
	block, _ := pem.Decode([]byte(text))
	if block == nil {
		return nil, errors.New("the private key of the GitHub App is no PEM file")
	}
	key, err := x509.ParsePKCS1PrivateKey(block.Bytes)
	if err != nil {
		other, otherErr := x509.ParsePKCS8PrivateKey(block.Bytes)
		var isRSA bool
		if key, isRSA = other.(*rsa.PrivateKey); otherErr != nil || !isRSA {
			return nil, errors.New("the private key of the GitHub App is not usable") // without details of the key
		}
	}
	if key.N.BitLen() < 2048 { // RFC 7518, section 3.3
		return nil, errors.New("the private key of the GitHub App has less than 2048 bits")
	}
	return key, nil
}

// proof shows for some minutes that a request comes from the app: a JWT (RFC 7519) with RS256 (RFC 7518, section 3.3).
func (a *App) proof() (string, error) {
	now := a.now().Unix()
	claims, err := json.Marshal(map[string]any{"iat": now - 60, "exp": now + 540, "iss": fmt.Sprint(a.id)})
	if err != nil {
		return "", err
	}
	encode := base64.RawURLEncoding.EncodeToString
	signed := encode([]byte(`{"alg":"RS256","typ":"JWT"}`)) + "." + encode(claims)
	sum := sha256.Sum256([]byte(signed))
	signature, err := rsa.SignPKCS1v15(rand.Reader, a.key, crypto.SHA256, sum[:])
	if err != nil {
		return "", err
	}
	return signed + "." + encode(signature), nil
}

type installation struct {
	ID          int64       `json:"id"`
	Permissions Permissions `json:"permissions"`
	SuspendedAt *string     `json:"suspended_at"`
}

// Token gives one for this repository with no more than these rights.
func (a *App) Token(ctx context.Context, name string, rights Permissions) (Token, bool, error) {
	if !repository.Valid(name) {
		return Token{}, false, &Error{Text: "no name of a repository"}
	}
	kind, err := json.Marshal(rights) // sorted by key
	if err != nil {
		return Token{}, false, err
	}
	place := strings.ToLower(name) + " " + string(kind)
	a.mutex.Lock()
	known, ok := a.tokens[place]
	a.mutex.Unlock()
	if ok && a.now().Before(known.Until.Add(-reserve)) {
		return known, false, nil
	}
	found, err := a.installation(ctx, name)
	if err != nil {
		return Token{}, false, err
	}
	_, short, _ := strings.Cut(name, "/")
	token, err := a.issue(ctx, found.ID, map[string]any{"repositories": []string{short}, "permissions": rights}, rights)
	if err != nil {
		return Token{}, false, err
	}
	a.mutex.Lock()
	defer a.mutex.Unlock()
	for old, one := range a.tokens {
		if !a.now().Before(one.Until) {
			delete(a.tokens, old)
		}
	}
	a.tokens[place] = token
	return token, true, nil
}

func (a *App) installation(ctx context.Context, name string) (installation, error) {
	var found installation
	err := a.call(ctx, http.MethodGet, "/repos/"+name+"/installation", "", nil, &found)
	if err == nil && found.ID <= 0 {
		err = &Error{Text: "GitHub gave no usable answer about the installation"}
	}
	return found, err
}

func (a *App) issue(ctx context.Context, id int64, body map[string]any, rights Permissions) (Token, error) {
	var answer struct {
		Token       string      `json:"token"`
		ExpiresAt   time.Time   `json:"expires_at"`
		Permissions Permissions `json:"permissions"`
	}
	if err := a.call(ctx, http.MethodPost, fmt.Sprintf("/app/installations/%d/access_tokens", id), "", body, &answer); err != nil {
		return Token{}, err
	}
	if answer.Token == "" || !a.now().Before(answer.ExpiresAt) {
		return Token{}, &Error{Text: "GitHub gave no usable token"}
	}
	for right, level := range answer.Permissions {
		if wanted, asked := rights[right]; !asked || level != wanted {
			return Token{}, &Error{Text: "GitHub gave a token with other rights than asked for: " + right}
		}
	}
	return Token{answer.Token, answer.ExpiresAt}, nil
}

// Granted are the rights that the app has in a repository.
func (a *App) Granted(ctx context.Context, name string) (Permissions, error) {
	if !repository.Valid(name) {
		return nil, &Error{Text: "no name of a repository"}
	}
	found, err := a.installation(ctx, name)
	return found.Permissions, err
}

// Name of the account with which the app writes.
func (a *App) Name(ctx context.Context) (string, error) {
	a.mutex.Lock()
	name := a.name
	a.mutex.Unlock()
	if name != "" {
		return name, nil
	}
	var answer struct{ Slug string }
	if err := a.call(ctx, http.MethodGet, "/app", "", nil, &answer); err != nil {
		return "", err
	}
	if answer.Slug == "" {
		return "", &Error{Text: "GitHub gave no name of the app"}
	}
	a.mutex.Lock()
	defer a.mutex.Unlock()
	a.name = answer.Slug + "[bot]"
	return a.name, nil
}

// Repositories in which the app is installed, with their default branches.
func (a *App) Repositories(ctx context.Context) (map[string]string, error) {
	rights := Permissions{"metadata": "read"}
	found := map[string]string{}
	for page := 1; page <= maxPages; page++ {
		var all []installation
		if err := a.call(ctx, http.MethodGet, fmt.Sprintf("/app/installations?per_page=100&page=%d", page), "", nil, &all); err != nil {
			return nil, err
		}
		for _, one := range all {
			if one.SuspendedAt != nil {
				continue
			}
			token, err := a.issue(ctx, one.ID, map[string]any{"permissions": rights}, rights)
			if err != nil {
				return nil, err
			}
			if err := a.addRepositories(ctx, token, found); err != nil {
				return nil, err
			}
		}
		if len(all) < 100 {
			return found, nil
		}
	}
	return nil, &Error{Text: "the GitHub App has too many installations"}
}

func (a *App) addRepositories(ctx context.Context, token Token, found map[string]string) error {
	for page := 1; page <= maxPages; page++ {
		var answer struct {
			Repositories []struct {
				FullName      string `json:"full_name"`
				DefaultBranch string `json:"default_branch"`
			}
		}
		path := fmt.Sprintf("/installation/repositories?per_page=100&page=%d", page)
		if err := a.call(ctx, http.MethodGet, path, token.Secret, nil, &answer); err != nil {
			return err
		}
		for _, one := range answer.Repositories {
			if repository.Valid(one.FullName) {
				found[one.FullName] = one.DefaultBranch
			}
		}
		if len(answer.Repositories) < 100 {
			return nil
		}
	}
	return &Error{Text: "an installation has too many repositories"}
}

// call uses the proof of the app if there is no token.
func (a *App) call(ctx context.Context, method, path, token string, body, answer any) error {
	var content io.Reader
	if body != nil {
		data, err := json.Marshal(body)
		if err != nil {
			return err
		}
		content = bytes.NewReader(data)
	}
	if token == "" {
		var err error
		if token, err = a.proof(); err != nil {
			return err
		}
	}
	request, err := http.NewRequestWithContext(ctx, method, a.api+path, content)
	if err != nil {
		return err
	}
	request.Header.Set("Accept", "application/vnd.github+json")
	request.Header.Set("Authorization", "Bearer "+token)
	request.Header.Set("User-Agent", "clawdigger")
	request.Header.Set("X-GitHub-Api-Version", version)
	where, _, _ := strings.Cut(path, "?")
	where = method + " " + where
	response, err := a.client.Do(request)
	if err != nil {
		return &Error{Text: where + ": no answer: " + err.Error()}
	}
	defer response.Body.Close()
	data, err := io.ReadAll(io.LimitReader(response.Body, maxAnswer+1))
	if err != nil || len(data) > maxAnswer {
		return &Error{Text: where + ": the answer is not readable or too long"}
	}
	if response.StatusCode/100 != 2 {
		return refused(where, response, data)
	}
	if err := json.Unmarshal(data, answer); err != nil {
		return &Error{Text: where + ": the answer is no usable JSON"}
	}
	return nil
}

func refused(where string, response *http.Response, data []byte) error {
	var said struct{ Message string }
	_ = json.Unmarshal(data, &said)
	if len(said.Message) > 300 {
		said.Message = said.Message[:300]
	}
	status, hint := response.StatusCode, ""
	if status/100 == 3 {
		hint = " (renamed or moved?)"
	}
	text := fmt.Sprintf("%s: %d %s%s", where, status, said.Message, hint)
	// GitHub also uses 403 when there were too many requests, which has nothing to do with rights.
	if status == http.StatusForbidden && (response.Header.Get("Retry-After") != "" ||
		response.Header.Get("X-RateLimit-Remaining") == "0" || strings.Contains(strings.ToLower(said.Message), "rate limit")) {
		status = http.StatusTooManyRequests
	}
	return &Error{status, text}
}
