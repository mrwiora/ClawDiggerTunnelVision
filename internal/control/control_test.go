package control

import (
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestAccess(t *testing.T) {
	folder := t.TempDir()
	for name, content := range map[string]string{
		"active-a%2Fpublish": "publish", "active-a%2Fquiet": "quiet", "active-a%2Fended": "publish ended",
		"active-a%2Fold": "quiet ended", "active-a%2Fodd": "yes", "active-a%2Fempty": "", "pause-a%2Fpaused": "publish",
		"new-active-a%2Fnew": "publish",
	} {
		if err := os.WriteFile(filepath.Join(folder, name), []byte(content), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	now := time.Now()
	if err := os.Chtimes(filepath.Join(folder, "active-a%2Fold"), now, now.Add(-Patience-time.Minute)); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink("active-a%2Fpublish", filepath.Join(folder, "active-a%2Flink")); err != nil {
		t.Fatal(err)
	}
	all := Repositories{Fixed: []string{"x/Fixed"}, Folder: folder, Now: func() time.Time { return now }}
	for name, want := range map[string]Access{
		"X/fixed": Full, "a/publish": Full, "A/Quiet": Full, "a/ended": Ending, "a/old": None, "a/odd": None, "a/empty": None,
		"a/paused": None, "a/new": None, "a/link": None, "a/unknown": None, "a%2Fpublish": None, "": None,
	} {
		if got := all.Access(name); got != want {
			t.Errorf("%s: %v instead of %v", name, got, want)
		}
	}
	all.Folder = filepath.Join(folder, "missing")
	if all.Access("x/fixed") != Full || all.Access("a/publish") != None {
		t.Error("without the folder, only the settings count")
	}
}
