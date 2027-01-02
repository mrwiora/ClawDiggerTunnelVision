package control

import (
	"errors"
	"fmt"
	"io/fs"
	"log/slog"
	"net/url"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/the78mole/ClawDiggerTunnelVision/internal/config"
)

// Folder has what a person has set on the web page: one small file for everything.
type Folder string

func (f Folder) file(kind, name string) string {
	return filepath.Join(string(f), kind+"-"+url.PathEscape(name))
}

// PausedSince says whether a repository is paused, and from when on.
//
// @relation(REV-049, scope=function)
func (f Folder) PausedSince(repository string) (since time.Time, paused bool, err error) {
	facts, err := os.Stat(f.file("pause", repository))
	if errors.Is(err, fs.ErrNotExist) {
		return time.Time{}, false, nil
	} else if err != nil {
		return time.Time{}, false, err
	}
	return facts.ModTime(), true, nil
}

// BeginsAnew says whether the repository was activated and the service has not looked at it since.
//
// @relation(REV-128, scope=function)
func (f Folder) BeginsAnew(repository string) (bool, error) {
	return exists(f.file("first", repository))
}

// FinishFirstLook ends that.
func (f Folder) FinishFirstLook(repository string) error {
	if err := os.Remove(f.file("first", repository)); err != nil && !errors.Is(err, fs.ErrNotExist) {
		return err
	}
	return nil
}

func exists(path string) (bool, error) {
	_, err := os.Lstat(path)
	if errors.Is(err, fs.ErrNotExist) {
		return false, nil
	}
	return err == nil, err
}

// Accounts: for each name of the settings, a file has the number of the account that first used it here. On GitHub,
// somebody else can take a name after its owner has changed it. The number never changes.

// IsListed says whether the list contains this account. Another account that has taken over a name does not count, and
// neither does one whose number cannot be kept.
//
// @relation(REV-058, REV-125, scope=function)
func (f Folder) IsListed(listed []config.Account, number int64, login string) bool {
	name := strings.ToLower(login)
	if number <= 0 {
		return false
	}
	if slices.Contains(listed, config.Account{Number: number}) {
		return true
	}
	if name == "" || !slices.Contains(listed, config.Account{Name: name}) {
		return false
	}
	path := f.file("account", name)
	known, err := f.firstAccount(path, number)
	if err != nil {
		slog.Error("not let in: the number of this account cannot be kept in the volume control. Write the number into the settings",
			"account", name, "number", number, "error", err)
		return false
	}
	if known != number {
		slog.Warn("not let in: this name belonged to another account before. If that is right, delete the file",
			"account", name, "before", known, "now", number, "file", path)
	}
	return known == number
}

// IsBlocked says whether the list contains this account, or its name, or a name it had here when that was listed. So a
// block also holds for an earlier owner of the name. If that cannot be read, the account counts as blocked.
//
// @relation(REV-125, scope=function)
func (f Folder) IsBlocked(listed []config.Account, number int64, login string) bool {
	name := strings.ToLower(login)
	if number > 0 && slices.Contains(listed, config.Account{Number: number}) {
		return true
	}
	if name != "" && slices.Contains(listed, config.Account{Name: name}) {
		if err := touch(f.blocked(name, number)); err != nil {
			slog.Warn("this account would not stay blocked under a new name", "account", name, "error", err)
		}
		return true
	}
	if number <= 0 {
		return false
	}
	for _, other := range listed {
		if other.Name == "" {
			continue
		}
		before, err := exists(f.blocked(other.Name, number))
		if err == nil && !before {
			var kept int64
			kept, err = numberIn(f.file("account", other.Name))
			if errors.Is(err, fs.ErrNotExist) {
				err = nil
			}
			before = kept == number
		}
		if err != nil {
			slog.Error("it is not known whether this account is blocked, so it is", "account", name, "error", err)
		}
		if before || err != nil {
			return true
		}
	}
	return false
}

// blocked is one file for each account, because several can use a blocked name one after the other.
func (f Folder) blocked(name string, number int64) string {
	return f.file("blocked", name) + "-" + strconv.FormatInt(number, 10)
}

func touch(path string) error {
	file, err := os.OpenFile(path, os.O_CREATE|os.O_WRONLY, 0o600)
	if err != nil {
		return err
	}
	return file.Close()
}

// firstAccount keeps the number if there is none yet. The web page and the service may do that at the same time.
func (f Folder) firstAccount(path string, number int64) (int64, error) {
	if known, err := numberIn(path); !errors.Is(err, fs.ErrNotExist) {
		return known, err
	}
	file, err := os.CreateTemp(string(f), "new-account-")
	if err != nil {
		return 0, err
	}
	defer os.Remove(file.Name())
	_, err = file.WriteString(strconv.FormatInt(number, 10))
	if err = errors.Join(err, file.Close()); err != nil {
		return 0, err
	}
	if err := os.Link(file.Name(), path); err != nil && !errors.Is(err, fs.ErrExist) {
		return 0, err
	}
	return numberIn(path)
}

func numberIn(path string) (int64, error) {
	text, err := os.ReadFile(path)
	if err != nil {
		return 0, err
	}
	number, err := strconv.ParseInt(strings.TrimSpace(string(text)), 10, 64)
	if err != nil || number <= 0 {
		return 0, fmt.Errorf("%s has no number of an account", path)
	}
	return number, nil
}
