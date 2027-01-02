package publish

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"reflect"
	"strings"
	"testing"
	"time"
	"unicode/utf8"

	"github.com/the78mole/ClawDiggerTunnelVision/internal/config"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/platform"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/store"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/texts"
)

// The cases are from tests/test_go_publish.py.
func cases[T any](t *testing.T, name string, least int) (found []T) {
	t.Helper()
	data, err := os.ReadFile("testdata/" + name + ".json")
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(data, &found); err != nil || len(found) < least {
		t.Fatal(err, len(found))
	}
	return found
}

// kept is a text as the cases have it: a long one as a hash.
func kept(text string) string {
	if length := utf8.RuneCountInString(text); length > 300 {
		sum := sha256.Sum256([]byte(text))
		return fmt.Sprint(length, " ", hex.EncodeToString(sum[:]))
	}
	return text
}

func TestSafeAsInPython(t *testing.T) {
	for i, one := range cases[struct {
		Times                              int
		Text, Safe, Line, Cell, Code, HTML string
	}](t, "safe", 200) {
		text := strings.Repeat(one.Text, one.Times)
		for _, pair := range [][3]string{{"safe", one.Safe, safe(text)}, {"line", one.Line, line(text)}, {"cell", one.Cell, cell(text)}, {"code", one.Code, asCode(text)}, {"html", one.HTML, asHTML(text)}} {
			if kept(pair[2]) != pair[1] {
				t.Errorf("%d %s of %.60q:\n got %.300q\nwant %.300q", i, pair[0], text, pair[2], pair[1])
			}
		}
	}
}

type recorded struct {
	Language   string
	Known      map[string]string
	Job        int64
	Written    int64
	Times      int
	Review     Review
	Described  *Described
	Earlier    [][2]json.RawMessage
	Placed     []platform.Placed
	Talks      map[int64]platform.Conversation
	Visible    map[string][]int
	Overruled  string
	Unknown    [][2]any
	Guide      string
	Overview   string
	Remarks    [][3]any
	Files      [][3]any
	Texts      []string
	States     [][3]any
	Result     [2]any
	Replaced   string
	Title      string
	Issue      []string
	Advisory   [2]string
	Confidence []bool `json:"confidential"`
}

func TestReviewsAsInPython(t *testing.T) {
	const pull, repository = "https://github.com/a/b/pull/5", "https://github.com/a/b"
	for i, one := range cases[recorded](t, "reviews", 30) {
		say, review := texts.New(one.Language, one.Known), one.Review
		review.Findings = nil
		for range one.Times {
			review.Findings = append(review.Findings, one.Review.Findings...)
		}
		var earlier []EarlierFix
		for _, pair := range one.Earlier {
			var fix EarlierFix
			if json.Unmarshal(pair[0], &fix.Commit) != nil || json.Unmarshal(pair[1], &fix.Fixed) != nil {
				t.Fatal(pair)
			}
			earlier = append(earlier, fix)
		}
		var unknown []config.Unknown
		for _, pair := range one.Unknown {
			unknown = append(unknown, config.Unknown{Line: int(pair[0].(float64)), Name: pair[1].(string)})
		}
		same := func(what, got, want string) {
			t.Helper()
			if kept(got) != want {
				t.Errorf("%d %s:\n got %.1500q\nwant %.700q", i, what, got, want)
			}
		}
		var standing []int64
		for job := range one.Written {
			standing = append(standing, job+1)
		}
		found := entries(&review, one.Job, earlier, one.Placed, one.Talks, standing)
		for j, entry := range found[:min(len(found), 12)] {
			id := 0.0
			if entry.remark != nil {
				id = float64(entry.remark.ID)
			}
			if got := [3]any{entry.state, id, entry.by}; got != one.States[j] {
				t.Errorf("%d entry %d: %v instead of %v", i, j, got, one.States[j])
			}
			same("text", remarkText(entry, say, false), one.Texts[2*j])
			same("closed text", remarkText(entry, say, true), one.Texts[2*j+1])
		}
		remarks := func(what string, got []platform.Remark, want [][3]any) {
			t.Helper()
			if len(got) != len(want) {
				t.Errorf("%d %s: %d instead of %d", i, what, len(got), len(want))
				return
			}
			for j, remark := range got {
				if pair := [3]any{remark.Path, float64(remark.Line), kept(remark.Text)}; pair != want[j] {
					t.Errorf("%d %s: %q instead of %q", i, what, pair, want[j])
				}
			}
		}
		writing := newRemarks(&review, one.Job, one.Visible, found, standing, say)
		remarks("remarks", writing, one.Remarks)
		remarks("files", fileRemarks(&review, one.Job, one.Visible, found, standing, repository, say), one.Files)
		same("guide", guide(&review, one.Described, say, found, one.Overruled, unknown), one.Guide)
		same("overview", overview(&review, found, pull, say, writing), one.Overview)
		same("replaced", replaced(pull, say), one.Replaced)
		if text, pending := result(found); [2]any{text, float64(pending)} != one.Result {
			t.Errorf("%d result: %s %d instead of %v", i, text, pending, one.Result)
		}
		same("title", wholeTitle(&review, say), one.Title)
		for j, links := range [][]string{nil, {"https://a"}, {"https://a", "https://b"}} {
			same("issue", wholeIssue(&review, "M", links, repository, say), one.Issue[j])
		}
		text, severity := wholeAdvisory(&review, "M", repository, say)
		same("advisory", text, one.Advisory[0])
		same("severity", severity, one.Advisory[1])
		for j, want := range one.Confidence {
			if review.Findings[j].Confidential() != want {
				t.Errorf("%d: %+v is confidential: %v", i, review.Findings[j], !want)
			}
		}
	}
}

func TestChecksAsInPython(t *testing.T) {
	now := time.Unix(1_000_000, 0)
	for i, one := range cases[struct {
		Language string
		Known    map[string]string
		Row      struct {
			State, Reason, Post, Verdict, Progress string
			Pending, Attempts                      int
			Ready                                  float64 `json:"ready_at"`
		}
		Command string
		Check   *platform.Check
	}](t, "checks", 100) {
		job := store.Shown{State: one.Row.State, Reason: one.Row.Reason, Attempts: one.Row.Attempts, Ready: now.Add(time.Duration(one.Row.Ready) * time.Second),
			Progress: one.Row.Progress, Post: one.Row.Post, Verdict: one.Row.Verdict, Pending: one.Row.Pending}
		if job.Post == "off" {
			job.Post = "skipped"
		}
		if got := check(job, texts.New(one.Language, one.Known), now, one.Command); !reflect.DeepEqual(got, one.Check) {
			t.Errorf("%d %+v:\n got %+v\nwant %+v", i, one.Row, got, one.Check)
		}
	}
}
