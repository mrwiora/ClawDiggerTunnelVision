package config

// @relation(REV-030, REV-105, REV-136, scope=file)

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
)

const good = "github: {app_id: 7, private_key_file: /k}\nanthropic: {api_key_file: /m}\nrepositories: [a/b, c/D]\n"

type oneCase struct {
	Text     string
	Error    string
	Settings any
}

// compare what Go has found with what the Python service says, see tests/test_go_settings.py.
func compare(t *testing.T, one oneCase, found any, err error) {
	t.Helper()
	switch {
	case one.Error == "syntax":
		if err == nil {
			t.Errorf("%.90q: accepted, although it is no YAML", one.Text)
		}
	case one.Error != "":
		if err == nil || err.Error() != one.Error {
			t.Errorf("%.90q:\n  %v\ninstead of\n  %s", one.Text, err, one.Error)
		}
	case err != nil:
		t.Errorf("%.90q: %v", one.Text, err)
	default:
		text, err := json.Marshal(found)
		if err != nil {
			t.Fatal(err)
		}
		var same any
		if err := json.Unmarshal(text, &same); err != nil {
			t.Fatal(err)
		}
		if got, want := clean(same), clean(one.Settings); !reflect.DeepEqual(got, want) {
			for name, value := range want.(map[string]any) {
				if other := got.(map[string]any)[name]; !reflect.DeepEqual(other, value) {
					t.Errorf("%.90q: %s is %v instead of %v", one.Text, name, other, value)
				}
			}
			for name := range got.(map[string]any) {
				if _, known := want.(map[string]any)[name]; !known {
					t.Errorf("%s is unknown in Python", name)
				}
			}
		}
	}
}

// clean makes an absent file name look the same in both.
func clean(value any) any {
	if found, ok := value.(map[string]any); ok && found["checkers"] == nil && found["app_id"] != nil {
		found["checkers"] = ""
	}
	return value
}

func TestReadsLikeThePythonService(t *testing.T) {
	data, err := os.ReadFile(filepath.Join("testdata", "cases.json"))
	if err != nil {
		t.Fatal(err)
	}
	var cases struct {
		Installation, Repository []oneCase
		Base                     string
	}
	if err := json.Unmarshal(data, &cases); err != nil {
		t.Fatal(err)
	}
	if len(cases.Installation) < 100 || len(cases.Repository) < 50 {
		t.Fatal("cases are missing")
	}
	for _, one := range cases.Installation {
		found, err := Parse(one.Text)
		compare(t, one, found, err)
	}
	base, err := Parse(cases.Base)
	if err != nil {
		t.Fatal(err)
	}
	before, _ := json.Marshal(base)
	for _, one := range cases.Repository {
		found, err := base.ForRepository(Files[0], one.Text)
		compare(t, one, found, err)
	}
	if after, _ := json.Marshal(base); string(before) != string(after) {
		t.Error("a repository has changed the settings of the installation")
	}
}

func TestOnlyForTheBroker(t *testing.T) {
	found, err := Parse(good)
	if err != nil || found.AppKeyFile != "/k" || found.ModelKeyFile != "/m" {
		t.Error(found.AppKeyFile, found.ModelKeyFile, err)
	}
	if text, _ := json.Marshal(found); strings.Contains(string(text), `"/k"`) || strings.Contains(string(text), `"/m"`) {
		t.Error("the places of the keys can get into a log")
	}
}

func TestFilesThatPythonNeverSees(t *testing.T) {
	for name, text := range map[string]string{
		"too long": good + strings.Repeat("#", maxFile), "no UTF-8": good + "# \xff", "deep": strings.Repeat("[", 20_000),
		"alias as a repository": good + "x: &x [a/b]\npublish: *x\n",
	} {
		if _, err := Parse(text); err == nil || !strings.HasPrefix(err.Error(), "line ") {
			t.Error(name, err)
		}
	}
	path := filepath.Join(t.TempDir(), "x.yml")
	if _, err := Load(path); err == nil {
		t.Error("a missing file")
	}
	if err := os.WriteFile(path, []byte("a: 1"), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := Load(path); err == nil || !strings.HasPrefix(err.Error(), path+", line 1: ") {
		t.Error(err)
	}
}

// A search through the whole list for every value would take hours here.
func TestLongLists(t *testing.T) {
	values := make([]int, 2_000_000)
	for i := range values {
		values[i] = i % 1_500_000
	}
	if found := unique(values); len(found) != 1_500_000 || found[1_499_999] != 1_499_999 {
		t.Error(len(found))
	}
	base, _ := Parse(good)
	var file strings.Builder
	for i := range maxUnknown {
		fmt.Fprintf(&file, "u%d: 1\n", i)
	}
	found, err := base.ForRepository(Files[0], file.String()+"ignore: ["+strings.Repeat("x, y, ", 1000)+"]\n")
	if err != nil || len(found.Ignore) != len(Generated)+2 || len(found.Unknown) != maxUnknown {
		t.Error(len(found.Ignore), len(found.Unknown), err)
	}
}

func TestOwnRules(t *testing.T) {
	base, _ := Parse(good)
	review, err := base.ForRepository(Files[1], "rules: [{file: .clawdigger/rules/a.md}, {file: .clawdigger/rules/b.md, paths: [x]}]")
	if err != nil {
		t.Fatal(err)
	}
	files := map[string]string{".clawdigger/rules/a.md": " one \n", ".clawdigger/rules/b.md": "two"}
	read := func(path string) (string, bool, error) {
		text, ok := files[path]
		return text, ok, nil
	}
	found, err := review.WithOwnRules(read)
	if err != nil || found.OwnRules[0].Text != "one" || found.OwnRules[1].Text != "two" || found.OwnRules[1].Only[0] != "x" {
		t.Error(found.OwnRules, err)
	}
	if review.OwnRules[0].Text != "" {
		t.Error("changed the settings that others use")
	}
	for text, want := range map[string]string{" \n": "is empty", "\xff": "not UTF-8", strings.Repeat("ü", MaxOwnRules-2): "20001 characters"} {
		files[".clawdigger/rules/b.md"] = text
		if _, err := review.WithOwnRules(read); err == nil || !strings.Contains(err.Error(), want) {
			t.Errorf("%.9q: %v", text, err)
		}
	}
	files[".clawdigger/rules/b.md"] = strings.Repeat("ü", MaxOwnRules-3)
	if _, err := review.WithOwnRules(read); err != nil {
		t.Error("the longest possible rules:", err)
	}
	delete(files, ".clawdigger/rules/b.md")
	if _, err := review.WithOwnRules(read); err == nil || !strings.Contains(err.Error(), "b.md: the file with rules does not exist") {
		t.Error(err)
	}
	down := errors.New("down")
	if _, err := review.WithOwnRules(func(string) (string, bool, error) { return "", false, down }); !errors.Is(err, down) {
		t.Error(err)
	}
}

func FuzzParse(f *testing.F) {
	f.Add(good)
	f.Add("web: {address: 'http://a.lan', sign_in: {github: {client_id: Iv1, client_secret_file: /s, accounts: [1, Mole]}}}\n" + good)
	f.Fuzz(func(t *testing.T, text string) {
		found, err := Parse(text)
		if err != nil {
			return
		}
		if found.AppID < 1 || len(found.Repositories) == 0 || found.Limits.Month <= 0 {
			t.Errorf("%+v", found)
		}
		if (found.GitHubSignIn != nil || found.Password != nil) && found.OpenToEveryone {
			t.Error("a sign-in that nobody needs")
		}
	})
}

func FuzzForRepository(f *testing.F) {
	base, err := Parse(good)
	if err != nil {
		f.Fatal(err)
	}
	f.Add("rules: [kicad, {file: .clawdigger/rules/api.md, paths: ['api/**']}]\napprove: {enabled: true, not_files: [x]}\n")
	f.Fuzz(func(t *testing.T, text string) {
		found, err := base.ForRepository(Files[0], text)
		if err != nil {
			return
		}
		if found.Model != base.Review.Model {
			t.Error("a model that the installation does not allow:", found.Model)
		}
		for _, pattern := range Generated {
			if !strings.Contains(strings.Join(found.Ignore, " "), pattern) {
				t.Error("generated files are reviewed")
			}
		}
		for _, own := range found.OwnRules {
			if path := filepath.Clean(own.Path); !strings.HasPrefix(path, Folder+"/rules/") {
				t.Error("leads to another folder:", own.Path)
			}
		}
	})
}
