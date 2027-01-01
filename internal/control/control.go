// Package control reads which repositories a person has activated on the web page.
package control

import (
	"log/slog"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"time"
)

// Access to a repository.
type Access int

const (
	None   Access = iota
	Ending        // deactivated a short time ago: what has begun is finished
	Full
)

// Patience after a repository was deactivated. A batch takes up to a day, and failures are repeated for some hours.
const Patience = 48 * time.Hour

const prefix, ended = "active-", " ended"

// Repositories are those of the settings and those that were activated on the web page.
type Repositories struct {
	Fixed  []string
	Folder string
	Now    func() time.Time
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
