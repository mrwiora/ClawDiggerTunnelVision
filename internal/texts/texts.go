// Package texts has the fixed texts of reviews, checks and answers in other languages. English and German are part of the
// program. For every other language, a small model translates them once.
//
// @relation(REV-047, scope=file)
package texts

import (
	_ "embed" // for the table
	"encoding/json"
	"fmt"
	"strconv"
	"strings"
)

// The Python service writes this file, see tests/test_go_intake.py.
//
//go:embed german.json
var table []byte

var german = func() map[string]string {
	found := map[string]string{}
	if err := json.Unmarshal(table, &found); err != nil {
		panic("german.json is part of the program: " + err.Error())
	}
	return found
}()

// Texts in one language. What is not known stays English.
type Texts struct{ known map[string]string }

// IsGerman says whether the German texts are meant.
func IsGerman(language string) bool {
	language = strings.ToLower(language)
	return strings.HasPrefix(language, "german") || strings.HasPrefix(language, "deutsch")
}

// New gives the texts of a language, with the translations that are known.
func New(language string, known map[string]string) Texts {
	if IsGerman(language) {
		known = german
	}
	return Texts{known}
}

// Say a text with these values in its gaps, {} or {0}. The values are never read as texts with gaps.
func (t Texts) Say(text string, values ...any) string {
	if translated, ok := t.known[text]; ok {
		text = translated
	}
	var out strings.Builder
	for next := 0; ; next++ {
		before, rest, found := strings.Cut(text, "{")
		place, after, closed := strings.Cut(rest, "}")
		if !found || !closed {
			out.WriteString(text)
			return out.String()
		}
		out.WriteString(before)
		at, err := next, error(nil)
		if place != "" {
			at, err = strconv.Atoi(place)
		}
		if err == nil && at >= 0 && at < len(values) {
			fmt.Fprint(&out, values[at])
		} else { // no gap of ours
			out.WriteString("{" + place + "}")
		}
		text = after
	}
}
