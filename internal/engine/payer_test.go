package engine

import (
	"context"
	"encoding/json"
	"errors"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/the78mole/ClawDiggerTunnelVision/internal/claude"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/model"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/money"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/store"
)

const opus = "claude-opus-5-6"

var noon = time.Date(2027, 1, 1, 12, 0, 0, 0, time.UTC)

// fake is the API. Every request costs one dollar, and in a batch half of it.
type fake struct {
	calls   []string
	ended   bool
	result  claude.Result
	problem error
	partial bool // what was paid before the problem
}

var dollar = model.Usage{Output: 50_000}

func (f *fake) note(text string) error { f.calls = append(f.calls, text); return f.problem }

func (f *fake) Send(_ context.Context, request []byte) (*claude.Message, error) {
	if err := f.note("send " + string(request)); err != nil {
		if f.partial {
			return &claude.Message{Usage: dollar}, err
		}
		return nil, err
	}
	return &claude.Message{Data: json.RawMessage(`{"to":` + string(request) + `}`), Usage: dollar}, nil
}

func (f *fake) CreateBatch(_ context.Context, request []byte) (string, error) {
	return "b1", f.note("batch " + string(request))
}

func (f *fake) Ended(_ context.Context, id string) (bool, error) {
	return f.ended, f.note("look " + id)
}

func (f *fake) Cancel(_ context.Context, id string) (bool, error) {
	return false, f.note("cancel " + id)
}

func (f *fake) Result(_ context.Context, id string) (claude.Result, error) {
	return f.result, f.note("result " + id)
}

type world struct {
	*testing.T
	store *store.Store
	api   *fake
	job   *store.Job
	now   time.Time
}

func begin(t *testing.T) *world {
	t.Helper()
	s, err := store.Open(t.Context(), filepath.Join(t.TempDir(), "x.db"))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = s.Close() })
	id, _, err := s.See(t.Context(), "https://github.com", 1, "a/b", noon)
	if err != nil {
		t.Fatal(err)
	}
	if _, _, err := s.Add(t.Context(), store.Order{Repository: id, Number: 1, Head: "h", Ready: noon}, noon); err != nil {
		t.Fatal(err)
	}
	w := &world{T: t, store: s, api: &fake{}, now: noon}
	w.claim()
	return w
}

func (w *world) claim() {
	w.Helper()
	job, err := w.store.Claim(w.Context(), w.now, time.Hour)
	if err != nil || job == nil {
		w.Fatal(job, err)
	}
	w.job = job
}

// payer of a new attempt.
func (w *world) payer() *Payer {
	hard := store.Limit{Amount: 5 * store.Dollar, Hard: true}
	return &Payer{Store: w.store, Claude: w.api, Lease: w.job.Lease, Model: opus, Now: func() time.Time { return w.now },
		Limits: store.Limits{FiveHours: hard, Week: hard, Month: hard, MonthStartsOn: 1}}
}

func (w *world) spent(want money.Money) {
	w.Helper()
	if got, err := w.store.Cost(w.Context(), w.job.Job); got != want || err != nil {
		w.Errorf("%v spent instead of %v, %v", got, want, err)
	}
}

func (w *world) called(want ...string) {
	w.Helper()
	if got := strings.Join(w.api.calls, ", "); got != strings.Join(want, ", ") {
		w.Errorf("called %s", got)
	}
	w.api.calls = nil
}

func ask(body string) *Request { return &Request{Body: []byte(body), Most: store.Dollar} }

func TestNothingIsPaidTwice(t *testing.T) {
	w := begin(t)
	first := w.payer()
	for _, body := range []string{"1", "2"} {
		got, err := first.Message(t.Context(), ask(body))
		if err != nil || string(got.Message) != `{"to":`+body+`}` || got.Batched {
			t.Fatal(got, err)
		}
	}
	w.called("send 1", "send 2")
	w.spent(2 * store.Dollar)
	again := w.payer() // after an interruption
	for _, body := range []string{"1", "9", "3"} {
		if got, err := again.Message(t.Context(), ask(body)); err != nil || string(got.Message) != `{"to":`+body+`}` {
			t.Fatal(got, err)
		}
	}
	w.called("send 9", "send 3")
	w.spent(4 * store.Dollar)
}

func TestLimitsHoldBeforeEveryRequest(t *testing.T) {
	w := begin(t)
	payer := w.payer()
	for range 5 {
		if _, err := payer.Message(t.Context(), ask("1")); err != nil {
			t.Fatal(err)
		}
	}
	w.api.calls = nil
	var pause *Pause
	if _, err := payer.Message(t.Context(), ask("1")); !errors.As(err, &pause) || pause.API || !pause.Until.Equal(noon.Add(7*24*time.Hour)) && pause.Until.Before(noon.Add(5*time.Hour)) {
		t.Errorf("%+v %v", pause, err)
	}
	w.called()
	if _, err := w.payer().Message(t.Context(), ask("1")); err != nil { // what is paid stays there
		t.Error(err)
	}
	w.called()
}

func TestProblemsOfTheAPI(t *testing.T) {
	w := begin(t)
	w.api.problem = &claude.Error{Status: 400, Type: "invalid_request_error", Text: "no"}
	var refused Refused
	if _, err := w.payer().Message(t.Context(), ask("1")); !errors.As(err, &refused) {
		t.Error(err)
	}
	w.spent(0)
	w.api.problem, w.api.partial = &claude.Error{Text: "the answer broke off"}, true
	var pause *Pause
	if _, err := w.payer().Message(t.Context(), ask("1")); !errors.As(err, &pause) || !pause.API || !pause.Until.Equal(noon.Add(apiPause)) {
		t.Error(err)
	}
	w.spent(store.Dollar) // it is paid
	w.api.problem, w.api.calls = nil, nil
	if _, err := w.payer().Message(t.Context(), ask("1")); err != nil {
		t.Error(err)
	}
	w.called("send 1")
}

func TestAnotherWorkerHasTheJob(t *testing.T) {
	w := begin(t)
	old := w.payer()
	w.now = noon.Add(2 * time.Hour)
	w.claim()
	for _, batch := range []bool{false, true} {
		old.Batch = batch
		if _, err := old.Message(t.Context(), ask("1")); !errors.Is(err, store.ErrLeaseLost) {
			t.Error(err)
		}
	}
	w.called()
}

func TestBatch(t *testing.T) {
	w := begin(t)
	in := func(hurry bool) (*Answer, error) {
		payer := w.payer()
		payer.Batch, payer.Hurry = true, hurry
		return payer.Message(t.Context(), ask("1"))
	}
	waits := func(calls ...string) {
		t.Helper()
		var pause *Pause
		if _, err := in(false); !errors.As(err, &pause) || pause.API || !pause.Until.Equal(noon.Add(batchPoll)) {
			t.Error(err)
		}
		w.called(calls...)
	}
	waits("batch 1")
	waits("look b1")
	w.spent(0)
	w.api.ended, w.api.result = true, claude.Result{Message: &claude.Message{Data: json.RawMessage(`{"x":1}`), Usage: dollar}}
	for _, calls := range [][]string{{"look b1", "result b1"}, nil} { // the second time it is known
		if got, err := in(false); err != nil || !got.Batched || string(got.Message) != `{"x":1}` {
			t.Error(got, err)
		}
		w.called(calls...)
		w.spent(store.Dollar / 2)
	}
}

func TestBatchThatGivesNoAnswer(t *testing.T) {
	w := begin(t)
	batch := w.payer()
	batch.Batch = true
	_, _ = batch.Message(t.Context(), ask("1"))
	w.api.ended, w.api.result, w.api.calls = true, claude.Result{Failed: "invalid"}, nil
	var refused Refused
	if _, err := w.payer().Message(t.Context(), ask("1")); !errors.As(err, &refused) {
		t.Error(err)
	}
	w.called("look b1", "result b1")
	batch.step = 0
	_, _ = batch.Message(t.Context(), ask("1")) // it can go out again
	w.called("batch 1")
	w.api.result = claude.Result{} // the model has not begun with it in time
	if got, err := w.payer().Message(t.Context(), ask("1")); err != nil || got.Batched {
		t.Error(got, err)
	}
	w.called("look b1", "result b1", "send 1")
	w.spent(store.Dollar)
}

func TestHurryTakesABatchBack(t *testing.T) {
	w := begin(t)
	batch := w.payer()
	batch.Batch = true
	_, _ = batch.Message(t.Context(), ask("1"))
	hurry := w.payer()
	hurry.Batch, hurry.Hurry = true, true
	if got, err := hurry.Message(t.Context(), ask("1")); err != nil || got.Batched {
		t.Fatal(got, err)
	}
	w.called("batch 1", "look b1", "send 1")
	settle := func() {
		t.Helper()
		if err := Settle(t.Context(), w.store, w.api, noon); err != nil {
			t.Error(err)
		}
	}
	settle()
	w.called("look b1", "cancel b1")
	w.spent(store.Dollar)
	w.api.ended, w.api.result = true, claude.Result{Message: &claude.Message{Usage: dollar}}
	settle() // the model was faster
	settle()
	w.called("look b1", "result b1")
	w.spent(store.Dollar * 3 / 2)
	left, err := w.store.TakenBack(t.Context())
	if err != nil || !reflect.DeepEqual(left, []store.Batch(nil)) {
		t.Error(left, err)
	}
	_ = w.store.TakeBack(t.Context(), store.Batch{ID: "b2", Job: w.job.Job, Model: opus})
	w.api.problem = &claude.Error{Status: 500}
	if err := Settle(t.Context(), w.store, w.api, noon); err == nil {
		t.Error("a problem is silent")
	}
	w.api.problem = &claude.Error{Status: 404}
	settle()
	if left, _ := w.store.TakenBack(t.Context()); len(left) != 0 {
		t.Error("a batch that is gone is asked for again and again")
	}
}
