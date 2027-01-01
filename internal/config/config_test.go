package config

import (
	"strings"
	"testing"
)

const good = `github: {app_id: 7, private_key_file: /k}
anthropic: {api_key_file: /m}
repositories: [a/b, c/D]
`

func TestParse(t *testing.T) {
	got, err := Parse([]byte(good + "limits: {week: 5}\ncontrol: /c\n"))
	if err != nil {
		t.Fatal(err)
	}
	if got.AppID != 7 || got.AppKeyFile != "/k" || got.ModelKeyFile != "/m" || got.URL != "https://github.com" ||
		got.Control != "/c" || strings.Join(got.Repositories, " ") != "a/b c/D" {
		t.Errorf("%+v", got)
	}
}

func TestErrorsNameTheLine(t *testing.T) {
	for text, want := range map[string]string{
		"":                   "line 1: the file is empty",
		"# x\n":              "line 1: the file is empty",
		"[]":                 "line 1: expected settings",
		"a: 1":               "missing: github",
		good + "---\na: 1\n": "only one YAML document",
		strings.Replace(good, "app_id: 7", "app_id: 7, app_ID: 8", 1):             `line 1: unknown setting "app_ID"`,
		strings.Replace(good, "app_id: 7", "app_id: 7, app_id: 8", 1):             `line 1: "app_id" is set twice`,
		strings.Replace(good, "app_id: 7", "app_id: '7'", 1):                      "line 1: expected a whole number",
		strings.Replace(good, "app_id: 7", "app_id: 0", 1):                        "line 1: expected a whole number",
		strings.Replace(good, "app_id: 7", "app_id: 7, url: 'http://x.de'", 1):    "line 1: expected an address",
		strings.Replace(good, "app_id: 7", "app_id: 7, url: 'https://x.de/a'", 1): "line 1: expected an address",
		strings.Replace(good, "app_id: 7", "app_id: 7, url: 'https://u@x.de'", 1): "line 1: expected an address",
		strings.Replace(good, "/m", "", 1):                                        "line 2: expected a text",
		strings.Replace(good, "[a/b, c/D]", "[]", 1):                              "line 3: expected a list",
		strings.Replace(good, "c/D", "../x", 1):                                   "line 3: expected a repository",
		strings.Replace(good, "c/D", "*", 1):                                      "",
		strings.Replace(good, "[a/b, c/D]", "&x [a/b]\ncontrol: *x", 1):           "line 4: aliases are not possible",
		good + strings.Repeat("#", maxFile):                                       "too long",
	} {
		if _, err := Parse([]byte(text)); err == nil || !strings.Contains(err.Error(), want) {
			t.Errorf("%.70q: %v, expected %q", text, err, want)
		}
	}
}

func FuzzParse(f *testing.F) {
	f.Add([]byte(good))
	f.Fuzz(func(t *testing.T, data []byte) {
		if found, err := Parse(data); err == nil && (found.AppID < 1 || found.ModelKeyFile == "" || len(found.Repositories) == 0) {
			t.Errorf("%+v", found)
		}
	})
}
