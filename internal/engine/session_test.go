package engine

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"reflect"
	"strings"
	"testing"
	"time"
)

type host struct {
	seen  []string
	plan  error
	reply error
}

func (h *host) note(text string, more ...any) { h.seen = append(h.seen, fmt.Sprintf(text, more...)) }

func (h *host) Plan(_ context.Context, plan Plan) error { h.note("plan %+v", plan); return h.plan }

func (h *host) Message(context.Context, *Request) (*Answer, error) {
	h.note("message")
	return &Answer{Message: json.RawMessage(`{"a":1}`)}, h.reply
}

func (h *host) Check(_ context.Context, check Check) (json.RawMessage, error) {
	h.note("check %v", check)
	return json.RawMessage(`{"rows":[]}`), h.reply
}

func (h *host) List(_ context.Context, name string) (string, error) {
	h.note("list %s", name)
	return "2027-01-01", h.reply
}

func (h *host) Progress(_ context.Context, progress Progress) error {
	h.note("progress %d", progress.Done)
	return nil
}

// play is an engine that sends its lines and gives the answers.
func play(t *testing.T, with *host, lines ...string) (*Result, error, []string) {
	t.Helper()
	here, there := net.Pipe()
	answers := make(chan []string, 1)
	go func() {
		defer there.Close()
		source := bufio.NewReader(there)
		first, _ := source.ReadString('\n')
		pack := make([]byte, 4)
		_, _ = io.ReadFull(source, pack)
		found := []string{first + string(pack)}
		for _, line := range lines {
			if _, err := io.WriteString(there, line+"\n"); err != nil {
				break
			}
			if strings.HasPrefix(line, `{"ask"`) {
				answer, err := source.ReadString('\n')
				if err != nil {
					break
				}
				found = append(found, strings.TrimSpace(answer))
			}
		}
		answers <- found
	}()
	result, err := Run(t.Context(), here, Job{Base: "b", Head: "h", Settings: json.RawMessage("{}"), Earlier: json.RawMessage("[]"), Pack: 4},
		strings.NewReader("PACKmore"), Policy{"claude-opus-5-6", "high", false}, with)
	return result, err, <-answers
}

const planned = `{"ask":"plan","unread":["a"],"same":false,"free":false,"skip":"","lines":7}`

func TestSession(t *testing.T) {
	message := `{"ask":"message","request":` + string(requests(t)[0].Request) + `}`
	check := `{"ask":"check","job":{"number":3,"files":{"a.py":"eA=="}}}`
	list := `{"ask":"list","name":"rustsec"}`
	with := &host{}
	result, err, answers := play(t, with, planned, `{"tell":"progress","progress":{"steps":["a"],"done":1,"found":[],"dropped":[],"decided":false}}`, message, check, list,
		`{"result":{"review":{"findings":[{},{"a":1}]},"text":"T","lines":7,"findings":2}}`)
	if err != nil || result.Text != "T" || result.Lines != 7 || result.Findings != 2 || string(result.Review) != `{"findings":[{},{"a":1}]}` {
		t.Fatal(result, err)
	}
	if want := []string{"plan {Unread:[a] Same:false Free:false Skip: Lines:7}", "progress 1", "message", "check {3 map[a.py:eA==]}", "list rustsec"}; !reflect.DeepEqual(with.seen, want) {
		t.Errorf("%q", with.seen)
	}
	if !strings.HasSuffix(answers[0], "\"pack\":4}\nPACK") || !reflect.DeepEqual(answers[1:], []string{`{"answer":{}}`,
		`{"answer":{"message":{"a":1},"batched":false}}`, `{"answer":{"rows":[]}}`, `{"answer":"2027-01-01"}`}) {
		t.Errorf("%q", answers)
	}
	// The engine learns that it does not get something, and goes on.
	result, err, answers = play(t, &host{reply: Refused("no")}, planned, message, check, list, `{"result":{"skip":"nothing"}}`)
	if err != nil || result.Skip != "nothing" || !reflect.DeepEqual(answers[2:], []string{`{"error":"no"}`, `{"error":"no"}`, `{"error":"no"}`}) {
		t.Error(result, err, answers)
	}
	pause := &Pause{Reason: "limit"}
	if _, err, answers := play(t, &host{reply: pause}, planned, message); !errors.Is(err, pause) || len(answers) != 2 {
		t.Error("a pause does not end the connection", err, answers)
	}
	if _, err, _ := play(t, &host{plan: pause}, planned, message); !errors.Is(err, pause) {
		t.Error(err)
	}
	var failed Failed
	if _, err, _ := play(t, &host{}, planned, `{"failed":"ProviderError: x"}`); !errors.As(err, &failed) || failed != "ProviderError: x" {
		t.Error(err)
	}
}

func TestHostileEngine(t *testing.T) {
	message := `{"ask":"message","request":` + string(requests(t)[0].Request) + `}`
	many := []string{planned}
	for range maxRequests + 1 {
		many = append(many, message)
	}
	for name, lines := range map[string][]string{
		"nothing": {}, "no JSON": {"x"}, "unknown": {"{}"}, "unknown question": {planned, `{"ask":"key"}`}, "before the plan": {message},
		"two plans": {planned, planned}, "no plan": {`{"result":{"skip":"x"}}`}, "no review": {planned, `{"result":{"text":"x"}}`},
		"no finding": {planned, `{"result":{"review":{"findings":[null]},"findings":1}}`}, "other findings": {planned, `{"result":{"review":{"findings":[{}]},"findings":2}}`},
		"findings of another kind": {planned, `{"result":{"review":{"findings":{}},"findings":0}}`},
		"negative":                 {planned, `{"result":{"review":{},"findings":-1}}`}, "goes on": {planned, `{"result":{"skip":"x"}}`, message},
		"negative plan": {`{"ask":"plan","lines":-1}`}, "no analyser": {planned, `{"ask":"check"}`}, "bad analyser": {planned, `{"ask":"check","job":{"number":-1}}`},
		"bad request": {planned, `{"ask":"message","request":{"tools":[{"type":"web_fetch_20260318"}]}}`}, "only a result": {planned, `{"result":null}`}, "many": many,
	} {
		with := &host{}
		if result, err, _ := play(t, with, lines...); result != nil || !errors.Is(err, ErrBroken) {
			t.Errorf("%s: %v %v", name, result, err)
		}
		if name == "before the plan" && len(with.seen) != 0 {
			t.Error("costs before the limits are checked")
		}
	}
}

func TestEndsWithTheContext(t *testing.T) {
	here, there := net.Pipe()
	defer there.Close()
	ctx, cancel := context.WithTimeout(t.Context(), 50*time.Millisecond)
	defer cancel()
	if _, err := Run(ctx, here, Job{}, strings.NewReader(""), Policy{}, &host{}); !errors.Is(err, context.DeadlineExceeded) {
		t.Error(err)
	}
}
