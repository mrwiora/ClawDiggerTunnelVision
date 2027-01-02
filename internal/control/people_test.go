package control

import (
	"os"
	"path/filepath"
	"slices"
	"testing"
	"time"

	"github.com/the78mole/ClawDiggerTunnelVision/internal/config"
)

func write(t *testing.T, folder, name, text string) {
	t.Helper()
	if err := os.WriteFile(filepath.Join(folder, name), []byte(text), 0o600); err != nil {
		t.Fatal(err)
	}
}

// @relation(REV-058, REV-125, scope=function)
func TestNameBelongsToItsFirstAccount(t *testing.T) {
	folder := Folder(t.TempDir())
	listed := []config.Account{{Name: "mole"}, {Number: 9}}
	for _, one := range []struct {
		number int64
		login  string
		want   bool
	}{{7, "Mole", true}, {8, "mole", false}, {7, "mole", true}, {9, "anybody", true}, {7, "new-name", false}, {0, "mole", false}, {5, "", false}} {
		if got := folder.IsListed(listed, one.number, one.login); got != one.want {
			t.Errorf("%+v: %v", one, got)
		}
	}
	left, _ := os.ReadDir(string(folder))
	if len(left) != 1 || left[0].Name() != "account-mole" {
		t.Error(left)
	}
	write(t, string(folder), "account-mole", "nonsense")
	if folder.IsListed(listed, 7, "mole") {
		t.Error("let in although nobody knows whose name it is")
	}
	if Folder(filepath.Join(string(folder), "missing")).IsListed(listed, 7, "mole") {
		t.Error("let in although the number cannot be kept")
	}
}

// @relation(REV-125, scope=function)
func TestBlockStaysAfterANewName(t *testing.T) {
	folder := Folder(t.TempDir())
	listed := []config.Account{{Name: "troll"}, {Number: 9}, {Name: "renovate[bot]"}}
	if folder.IsBlocked(listed, 7, "new-name") {
		t.Error("blocked without a reason")
	}
	if !folder.IsBlocked(listed, 7, "Troll") || !folder.IsBlocked(listed, 7, "new-name") {
		t.Error("a new name ends the block")
	}
	if !folder.IsBlocked(listed, 9, "x") || !folder.IsBlocked(listed, 0, "troll") || !folder.IsBlocked(listed, 3, "renovate[bot]") {
		t.Error("not blocked")
	}
	write(t, string(folder), "account-troll", "12") // was let in under this name before
	if !folder.IsBlocked(listed, 12, "other") || folder.IsBlocked(listed, 13, "other") || folder.IsBlocked(listed, 0, "other") {
		t.Error("the earlier owner of the name")
	}
	write(t, string(folder), "account-troll", "nonsense")
	if !folder.IsBlocked(listed, 13, "other") {
		t.Error("nobody knows whether it is blocked, but it counts as not blocked")
	}
}

// @relation(REV-049, REV-128, scope=function)
func TestPauseAndFirstLook(t *testing.T) {
	folder := Folder(t.TempDir())
	if _, paused, err := folder.PausedSince("a/b"); paused || err != nil {
		t.Error(paused, err)
	}
	write(t, string(folder), "pause-a%2Fb", "")
	write(t, string(folder), "first-a%2Fb", "")
	if since, paused, err := folder.PausedSince("a/b"); !paused || since.IsZero() || err != nil {
		t.Error(since, paused, err)
	}
	for _, want := range []bool{true, false} {
		if anew, err := folder.BeginsAnew("a/b"); anew != want || err != nil {
			t.Error(anew, err)
		}
		if err := folder.FinishFirstLook("a/b"); err != nil {
			t.Error(err)
		}
	}
}

// @relation(REV-086, scope=function)
func TestActiveAndPublished(t *testing.T) {
	folder := t.TempDir()
	for name, text := range map[string]string{"active-c%2Fd": "publish", "active-c%2Fquiet": "quiet", "active-c%2Fleft": "publish ended",
		"active-A%2FB": "publish", "active-c%2F..": "publish", "active-%zz": "publish", "active-c%2Fodd": "nonsense", "pause-x%2Fy": ""} {
		write(t, folder, name, text)
	}
	r := Repositories{Fixed: []string{"a/b", "a/c"}, Publish: []string{"a/c"}, Folder: folder, Now: time.Now}
	active, err := r.Active()
	if want := []string{"a/b", "a/c", "c/d", "c/quiet"}; !slices.Equal(active, want) || err != nil {
		t.Error(active, err)
	}
	for name, want := range map[string]bool{"a/b": false, "a/c": true, "c/d": true, "c/quiet": false, "c/left": false, "A/B": false, "x/y": false} {
		if got := r.Publishes(name); got != want {
			t.Error(name, got)
		}
	}
	r.Folder = filepath.Join(folder, "missing")
	if active, err := r.Active(); len(active) != 2 || err != nil {
		t.Error(active, err)
	}
}
