package coordinator

import (
	"context"
	"errors"
	"path/filepath"
	"reflect"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/the78mole/ClawDiggerTunnelVision/internal/config"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/github"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/platform"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/store"
)

// The whole program is tested in cmd/clawdigger-coordinator.

// @relation(REV-905, scope=function)
func TestEveryReviewHasItsContainer(t *testing.T) {
	got := Engines(config.Settings{Engines: "/e", ReviewsAtOnce: 3})
	if want := []string{"/e/1/checkers.sock", "/e/2/checkers.sock", "/e/3/checkers.sock"}; !reflect.DeepEqual(got, want) {
		t.Error(got)
	}
}

func TestOnlyOneCoordinator(t *testing.T) {
	settings := config.Settings{Data: t.TempDir()}
	lock, err := Alone(settings)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := Alone(settings); err == nil || !strings.Contains(err.Error(), "another coordinator") {
		t.Error(err)
	}
	if err := lock.Close(); err != nil {
		t.Fatal(err)
	}
	again, err := Alone(settings)
	if err != nil {
		t.Fatal("the lock stays after the end", err)
	}
	_ = again.Close()
	if _, err := Alone(config.Settings{Data: filepath.Join(settings.Data, "none")}); err == nil {
		t.Error("no folder")
	}
}

func TestBugEndsOnlyOnePart(t *testing.T) {
	ctx, stop := context.WithTimeout(t.Context(), 300*time.Millisecond)
	defer stop()
	var other atomic.Int64
	done := make(chan bool)
	go func() {
		keep(ctx, "other", func(context.Context) { other.Add(1); time.Sleep(time.Millisecond) })
		close(done)
	}()
	calls := 0
	keep(ctx, "bad", func(context.Context) { calls++; panic("x") })
	<-done
	if calls != 1 || other.Load() < 10 { // it rests after a bug
		t.Error(calls, other.Load())
	}
}

// hub only knows entries among the checks.
type hub struct {
	Platform
	status string
	fail   error
	shown  int
	heads  []string // commits with an entry
}

func (h *hub) OwnName(context.Context) (string, error) { return "digger[bot]", nil }

func (h *hub) File(context.Context, string, string) (string, bool, error) { return "", false, nil }

func (h *hub) ShowCheck(_ context.Context, _, head string, _, _ int64, _ string, check platform.Check) (int64, error) {
	h.shown++
	h.heads = append(h.heads, head)
	if h.fail == nil {
		h.status = check.Status
	}
	return 1, h.fail
}

// @relation(REV-044, REV-128, scope=function)
func TestChecksEndWithTheRepository(t *testing.T) {
	for name, refused := range map[string]bool{"taken": false, "refused": true} {
		t.Run(name, func(t *testing.T) {
			ctx := t.Context()
			s, err := store.Open(ctx, filepath.Join(t.TempDir(), "x.db"))
			if err != nil {
				t.Fatal(err)
			}
			defer s.Close()
			now, at := time.Now(), &hub{}
			settings := config.Settings{URL: "https://github.com", Limits: config.Limits{MonthStartsOn: 1}, Review: config.Review{Language: "English"}}
			c := New(settings, s, Outside{Platform: at, Now: func() time.Time { return now }})
			if err := s.KeepInstalled(ctx, settings.URL, []platform.Installed{{Number: 7, Name: "a/b"}}, now); err != nil {
				t.Fatal(err)
			}
			if err := s.Activate(ctx, 1, store.Publish); err != nil {
				t.Fatal(err)
			}
			if _, _, err := s.Add(ctx, store.Order{Repository: 1, Number: 5, Head: "h", Ready: now.Add(time.Hour)}, now); err != nil {
				t.Fatal(err)
			}
			if err := c.showChecks(ctx); err != nil || at.status != "queued" {
				t.Fatal(at.status, err)
			}
			if err := s.Deactivate(ctx, 1, now); err != nil {
				t.Fatal(err)
			}
			if busy, err := s.IsBusy(ctx, 1); !busy || err != nil {
				t.Error("the service loses its access before it can say so", err)
			}
			if refused {
				at.fail = &github.Error{Status: 403}
			}
			if err := c.showChecks(ctx); err != nil || (at.status == "completed") == refused {
				t.Error(at.status, err)
			}
			if busy, err := s.IsBusy(ctx, 1); busy || err != nil {
				t.Error("the access never ends", err)
			}
			shown := at.shown
			if err := c.showChecks(ctx); err != nil || at.shown != shown {
				t.Error("again and again", at.shown-shown, err)
			}
		})
	}
}

// A person can choose that the service only shows its results, while an entry still says that a review waits.
//
// @relation(REV-044, REV-128, scope=function)
func TestChecksEndInAQuietRepository(t *testing.T) {
	for name, isActive := range map[string]bool{"active": true, "deactivated again": false} {
		t.Run(name, func(t *testing.T) {
			ctx := t.Context()
			s, err := store.Open(ctx, filepath.Join(t.TempDir(), "x.db"))
			if err != nil {
				t.Fatal(err)
			}
			defer s.Close()
			now, at := time.Now(), &hub{}
			settings := config.Settings{URL: "https://github.com", Limits: config.Limits{MonthStartsOn: 1}, Review: config.Review{Language: "English"}}
			c := New(settings, s, Outside{Platform: at, Now: func() time.Time { return now }})
			step := func(problems ...error) {
				t.Helper()
				if err := errors.Join(problems...); err != nil {
					t.Fatal(err)
				}
			}
			step(s.KeepInstalled(ctx, settings.URL, []platform.Installed{{Number: 7, Name: "a/b"}}, now), s.Activate(ctx, 1, store.Publish))
			_, _, err = s.Add(ctx, store.Order{Repository: 1, Number: 5, Head: "h", Ready: now.Add(time.Hour)}, now)
			step(err, c.showChecks(ctx), s.Deactivate(ctx, 1, now), s.Activate(ctx, 1, store.Quiet))
			if at.status != "queued" {
				t.Fatal(at.status)
			}
			// What runs by now must not appear there.
			_, _, err = s.Add(ctx, store.Order{Repository: 1, Number: 6, Head: "new", Ready: now}, now)
			if step(err); !isActive {
				if _, err := s.Claim(ctx, now, time.Hour); err != nil {
					t.Fatal(err)
				}
				step(s.Deactivate(ctx, 1, now))
			}
			at.heads = nil
			step(c.showChecks(ctx))
			if !reflect.DeepEqual(at.heads, []string{"h"}) {
				t.Error("there are entries for", at.heads)
			}
			if open, err := s.HasOpenChecks(ctx, 1); at.status != "completed" || open || err != nil {
				t.Error(at.status, open, err)
			}
			shown := at.shown
			if step(c.showChecks(ctx)); at.shown != shown {
				t.Error("again and again")
			}
		})
	}
}
