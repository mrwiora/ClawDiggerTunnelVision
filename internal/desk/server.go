package desk

import (
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"strings"
	"time"

	"github.com/the78mole/ClawDiggerTunnelVision/internal/control"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/money"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/rights"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/store"
)

const maxBody = 50_000 // a token can name many repositories

// API is for the container of the API and the MCP server. Without a token that holds, it tells nothing at all.
//
// @relation(REV-130, scope=function)
func (d *Desk) API() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /v1/token", d.withToken(func(w http.ResponseWriter, r *http.Request, token store.Token) {
		found, err := d.describe(r, token)
		reply(w, found, err)
	}))
	mux.HandleFunc("POST /v1/actions", d.withToken(d.postAction))
	mux.HandleFunc("GET /v1/actions/{id}", d.withToken(func(w http.ResponseWriter, r *http.Request, token store.Token) {
		action, err := d.store.Action(r.Context(), r.PathValue("id"), token.ID)
		if errors.Is(err, store.ErrUnknown) {
			err = missing
		}
		reply(w, show(action), err)
	}))
	return limited(mux)
}

func (d *Desk) withToken(next func(http.ResponseWriter, *http.Request, store.Token)) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		secret, _ := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
		token, err := d.tokens.Find(r.Context(), secret)
		if errors.Is(err, rights.ErrNoToken) {
			w.Header().Set("WWW-Authenticate", "Bearer") // RFC 6750, section 3
			write(w, http.StatusUnauthorized, map[string]string{"error": "This access token does not hold."})
			return
		}
		if err != nil {
			reply(w, nil, err)
			return
		}
		next(w, r, token)
	}
}

func (d *Desk) postAction(w http.ResponseWriter, r *http.Request, token store.Token) {
	var given struct {
		Way string `json:"way"`
		Order
	}
	if !read(w, r, &given) {
		return
	}
	switch rights.Level(token, given.Way) {
	case rights.Write:
	case rights.Read:
		reply(w, nil, Refusal("This access token may only read here. Its owner can change that on the web page."))
		return
	default:
		reply(w, nil, missing)
		return
	}
	action, err := d.act(r.Context(), token, given.Way, given.Order)
	reply(w, show(action), err)
}

type shownAction struct {
	ID     string `json:"id"`
	State  string `json:"state"`
	Answer string `json:"answer"`
	Job    int64  `json:"job,omitempty"`
}

func show(action store.Action) shownAction {
	return shownAction{action.ID, action.State, action.Answer, action.Job}
}

type shownToken struct {
	ID           string      `json:"id"`
	Name         string      `json:"name"`
	API          string      `json:"api"`
	MCP          string      `json:"mcp"`
	Security     bool        `json:"security"`
	Repositories []string    `json:"repositories"` // null: all
	Budget       money.Money `json:"budget"`
	Spent        money.Money `json:"spent"`
	Created      time.Time   `json:"created"`
	Until        time.Time   `json:"until"`
}

func (d *Desk) describe(r *http.Request, token store.Token) (*shownToken, error) {
	found := &shownToken{ID: token.ID, Name: token.Name, API: token.API, MCP: token.MCP, Security: token.Security, Budget: token.Budget,
		Created: token.Created, Until: token.Until}
	windows, err := d.store.Windows(r.Context(), store.Limits{MonthStartsOn: 1, Also: []store.Budget{rights.Budget(token, d.settings.Limits.MonthStartsOn)}}, d.now())
	if err != nil {
		return nil, err
	}
	for _, window := range windows {
		if window.Name == rights.BudgetName {
			found.Spent = window.Used
		}
	}
	if token.Everywhere {
		return found, nil
	}
	found.Repositories = []string{}
	for _, id := range token.Repositories {
		about, err := d.byID(r.Context(), id)
		if errors.Is(err, store.ErrUnknown) { // somebody else has the name now
			continue
		} else if err != nil {
			return nil, err
		}
		found.Repositories = append(found.Repositories, about.Name)
	}
	return found, nil
}

type person struct {
	Name   string `json:"name"`
	Number int64  `json:"number"` // of the account on the platform, 0: signed in with the password
}

type wish struct {
	Person       person      `json:"person"`
	Name         string      `json:"name"`
	API          string      `json:"api"`
	MCP          string      `json:"mcp"`
	Security     bool        `json:"security"`
	Everywhere   bool        `json:"everywhere"`
	Repositories []string    `json:"repositories"`
	Budget       json.Number `json:"budget"` // dollars per month
	Days         int         `json:"days"`   // only for a new one
}

// Web is for the container of the web page. It can order what a person can there, and manage the tokens of that person. It
// never gets the secret of a token that exists already.
func (d *Desk) Web() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("POST /v1/sign-in", d.signIn)
	mux.HandleFunc("POST /v1/orders", d.postOrder)
	mux.HandleFunc("POST /v1/tokens", d.postToken)
	mux.HandleFunc("POST /v1/tokens/list", d.listTokens)
	mux.HandleFunc("POST /v1/tokens/{id}", d.changeToken)
	mux.HandleFunc("POST /v1/tokens/{id}/revoke", d.revokeToken)
	return limited(mux)
}

// signIn says whether an account of the platform may sign in to the web page. The first one with a name of the list keeps it.
//
// @relation(REV-058, scope=function)
func (d *Desk) signIn(w http.ResponseWriter, r *http.Request) {
	var given person
	if !read(w, r, &given) {
		return
	}
	ways := d.settings.GitHubSignIn
	reply(w, map[string]bool{"allowed": ways != nil && d.people.IsListed(r.Context(), ways.Accounts, given.Number, given.Name)}, nil)
}

func (d *Desk) postOrder(w http.ResponseWriter, r *http.Request) {
	var given struct {
		Person person `json:"person"`
		Order
	}
	if !read(w, r, &given) {
		return
	}
	who := rights.Creator(given.Person)
	if !d.settings.OpenToEveryone && !d.tokens.MaySignIn(r.Context(), who) {
		reply(w, nil, Refusal("This person may not do that."))
		return
	}
	from := customer{label: "web page, " + who.Name}
	answer, job, err := d.carryOut(r.Context(), from, given.Order)
	state, _ := outcome(answer, err)
	d.log(from, given.Order, state, err)
	reply(w, map[string]any{"answer": answer, "job": job}, err)
}

func (d *Desk) postToken(w http.ResponseWriter, r *http.Request) {
	var given wish
	if !read(w, r, &given) {
		return
	}
	wanted, err := d.rights(r, given)
	if err != nil {
		reply(w, nil, err)
		return
	}
	token, secret, err := d.tokens.Create(r.Context(), rights.Creator(given.Person), given.Name, wanted, given.Days)
	if err == nil {
		slog.Info("an access token was created", "token", token.ID, "name", token.Name, "by", token.Creator)
	}
	reply(w, map[string]string{"id": token.ID, "secret": secret}, err)
}

func (d *Desk) changeToken(w http.ResponseWriter, r *http.Request) {
	var given wish
	if !read(w, r, &given) {
		return
	}
	wanted, err := d.rights(r, given)
	if err == nil && given.Days != 0 {
		err = rights.ErrWish // the end stays
	}
	if err == nil {
		err = d.tokens.Change(r.Context(), rights.Creator(given.Person), r.PathValue("id"), given.Name, wanted)
	}
	if err == nil {
		slog.Info("an access token was changed", "token", r.PathValue("id"), "by", given.Person.Name)
	}
	reply(w, struct{}{}, err)
}

func (d *Desk) revokeToken(w http.ResponseWriter, r *http.Request) {
	var given struct {
		Person person `json:"person"`
	}
	if !read(w, r, &given) {
		return
	}
	err := d.tokens.Revoke(r.Context(), rights.Creator(given.Person), r.PathValue("id"))
	if err == nil {
		slog.Info("an access token was revoked", "token", r.PathValue("id"), "by", given.Person.Name)
	}
	reply(w, struct{}{}, err)
}

func (d *Desk) listTokens(w http.ResponseWriter, r *http.Request) {
	var given struct {
		Person person `json:"person"`
	}
	if !read(w, r, &given) {
		return
	}
	all, err := d.tokens.Of(r.Context(), rights.Creator(given.Person))
	shown := make([]*shownToken, 0, len(all))
	for _, token := range all {
		one, failed := d.describe(r, token)
		err = errors.Join(err, failed)
		shown = append(shown, one)
	}
	reply(w, map[string]any{"tokens": shown}, err)
}

// rights that a person has chosen on the form.
func (d *Desk) rights(r *http.Request, given wish) (store.Rights, error) {
	budget, err := money.Parse(given.Budget.String())
	if err != nil || given.Everywhere && len(given.Repositories) > 0 {
		return store.Rights{}, rights.ErrWish
	}
	wanted := store.Rights{API: given.API, MCP: given.MCP, Security: given.Security, Everywhere: given.Everywhere, Budget: budget}
	for _, name := range given.Repositories {
		about, err := d.store.Known(r.Context(), d.settings.URL, name)
		if errors.Is(err, store.ErrUnknown) {
			return store.Rights{}, rights.ErrWish
		} else if err != nil {
			return store.Rights{}, err
		}
		wanted.Repositories = append(wanted.Repositories, about.ID)
	}
	return wanted, nil
}

// Broker is for the container with the keys. It asks before every token for GitHub whether the service works in that
// repository.
//
// @relation(REV-904, scope=function)
func (d *Desk) Broker() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /v1/access/{owner}/{name}", func(w http.ResponseWriter, r *http.Request) {
		access, err := d.repositories.Access(r.Context(), r.PathValue("owner")+"/"+r.PathValue("name"))
		words := map[control.Access]string{control.Full: "full", control.Ending: "ending", control.None: "none"}
		reply(w, map[string]string{"access": words[access]}, err)
	})
	return mux
}

// limited keeps a flood of requests away from the platform and the database.
func limited(next http.Handler) http.Handler {
	busy := make(chan struct{}, atOnce)
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		select {
		case busy <- struct{}{}:
			defer func() { <-busy }()
			next.ServeHTTP(w, r)
		case <-time.After(5 * time.Second):
			write(w, http.StatusServiceUnavailable, map[string]string{"error": "Too many orders at the same time."})
		case <-r.Context().Done():
		}
	})
}

// read exactly one JSON object without unknown fields.
func read(w http.ResponseWriter, r *http.Request, into any) bool {
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, maxBody))
	decoder.DisallowUnknownFields()
	err := decoder.Decode(into)
	if err == nil {
		if _, more := decoder.Token(); !errors.Is(more, io.EOF) {
			err = errors.New("more than one value")
		}
	}
	if err != nil {
		write(w, http.StatusBadRequest, map[string]string{"error": "The request is not readable."})
		return false
	}
	return true
}

// reply with what was found, or with an error that tells nothing about the inside of the service.
func reply(w http.ResponseWriter, found any, err error) {
	var refusal Refusal
	status, text := http.StatusInternalServerError, "This did not work. The log of the service says why."
	switch {
	case err == nil:
		write(w, http.StatusOK, found)
		return
	case errors.Is(err, missing), errors.Is(err, rights.ErrNoToken):
		status, text = http.StatusNotFound, string(missing)
	case errors.As(err, &refusal):
		status, text = http.StatusForbidden, string(refusal)
	case errors.Is(err, rights.ErrWish):
		status, text = http.StatusBadRequest, "An access token cannot be like this."
	default:
		slog.Error("the desk", "error", err)
	}
	write(w, status, map[string]string{"error": text})
}

func write(w http.ResponseWriter, status int, body any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(body)
}
