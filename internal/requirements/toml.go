package requirements

import (
	"errors"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

// A small reader for TOML 1.0, as far as the configuration of StrictDoc needs it: texts, lists and tables. All other values are
// only checked. A file with an error gives nothing.

const (
	maxKey    = 1000 // parts of a name such as a.b.c
	maxValues = 480  // lists and tables inside of each other
)

var errTOML = errors.New("no correct TOML")

// table of a file. Its values are string, []any, *table, or nil for everything else.
type table struct {
	values map[string]any
	flags  map[string]uint8
}

func newTable() *table { return &table{map[string]any{}, map[string]uint8{}} }

// What may still happen to the value behind a name.
const (
	named  uint8 = 1 << iota // a header or a dotted name has made this table, no other header may open it
	frozen                   // a list or table in one line, nothing may be added
)

type tomlReader struct {
	text string
	at   int
}

// readTOML gives the top table.
func readTOML(text string) (*table, error) {
	r := &tomlReader{text: strings.ReplaceAll(text, "\r\n", "\n")}
	root := newTable()
	current, pending := root, []func(){}
	for {
		r.spaces()
		if r.at >= len(r.text) {
			return root, nil
		}
		switch one := r.text[r.at]; {
		case one == '\n' || one == '#':
		case one == '[':
			for _, mark := range pending { // the dotted names of a section only end with it
				mark()
			}
			pending = nil
			var err error
			if current, err = r.header(root); err != nil {
				return nil, err
			}
		default:
			marks, err := r.pair(current, false)
			if err != nil {
				return nil, err
			}
			pending = append(pending, marks...)
		}
		r.spaces()
		if !r.comment() || r.at < len(r.text) && !r.take("\n") {
			return nil, errTOML
		}
	}
}

func (r *tomlReader) take(text string) bool {
	if strings.HasPrefix(r.text[r.at:], text) {
		r.at += len(text)
		return true
	}
	return false
}

func (r *tomlReader) skip(signs string) {
	for r.at < len(r.text) && strings.IndexByte(signs, r.text[r.at]) >= 0 {
		r.at++
	}
}

func (r *tomlReader) spaces() { r.skip(" \t") }

// until the text comes, without control characters before it. end: the file may also end.
func (r *tomlReader) until(text, allowed string, end bool) (string, bool) {
	before, _, found := strings.Cut(r.text[r.at:], text)
	if !found && !end || strings.ContainsFunc(before, func(one rune) bool { return isControl(one) && !strings.ContainsRune(allowed, one) }) {
		return "", false
	}
	r.at += len(before)
	return before, true
}

func isControl(one rune) bool { return one < 0x20 || one == 0x7F }

func (r *tomlReader) comment() bool {
	if !r.take("#") {
		return true
	}
	_, ok := r.until("\n", "\t", true)
	return ok
}

// gaps in a list can also have comments and several lines.
func (r *tomlReader) gaps() bool {
	for {
		r.skip(" \t\n")
		if r.at >= len(r.text) || r.text[r.at] != '#' {
			return true
		}
		if !r.comment() {
			return false
		}
	}
}

const ofKey = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"

func (r *tomlReader) key() ([]string, error) {
	var parts []string
	for {
		r.spaces()
		from, part, ok := r.at, "", false
		switch {
		case r.take("'"):
			part, ok = r.until("'", "\t", false)
			r.at++
		case r.take(`"`):
			part, ok = r.quoted(false)
		default:
			r.skip(ofKey)
			part = r.text[from:r.at]
			ok = part != ""
		}
		if parts = append(parts, part); !ok || len(parts) > maxKey {
			return nil, errTOML
		}
		if r.spaces(); !r.take(".") {
			return parts, nil
		}
	}
}

// header opens a table, or adds one to a list of tables.
func (r *tomlReader) header(root *table) (*table, error) {
	closing := "]"
	r.take("[")
	several := r.take("[")
	if several {
		closing = "]]"
	}
	key, err := r.key()
	if err != nil {
		return nil, err
	}
	in := root
	for _, part := range key[:len(key)-1] {
		if in = in.below(part, true); in == nil {
			return nil, errTOML
		}
	}
	last := key[len(key)-1]
	if in.flags[last]&frozen != 0 || !several && in.flags[last]&named != 0 {
		return nil, errTOML
	}
	in.flags[last] |= named
	if several {
		before, exists := in.values[last]
		list, isList := before.([]any)
		if exists && !isList {
			return nil, errTOML
		}
		one := newTable()
		in.values[last] = append(list, one)
		in = one
	} else if in = in.below(last, true); in == nil {
		return nil, errTOML
	}
	if !r.take(closing) {
		return nil, errTOML
	}
	return in, nil
}

// below gives the table with a name, and makes it if there is none. Of a list of tables it is the last one. nil: the name has
// another value already, or one that may not change.
func (t *table) below(name string, lists bool) *table {
	value, exists := t.values[name]
	if !exists {
		one := newTable()
		t.values[name] = one
		return one
	}
	if t.flags[name]&frozen != 0 {
		return nil
	}
	if list, ok := value.([]any); ok && lists {
		value = list[len(list)-1]
	}
	one, _ := value.(*table)
	return one
}

// pair of a name and its value. marks have to be called at the end of the section.
func (r *tomlReader) pair(in *table, inline bool) (marks []func(), err error) {
	return r.pairAt(in, inline, 0)
}

func (r *tomlReader) pairAt(in *table, inline bool, depth int) (marks []func(), err error) {
	key, err := r.key()
	if err != nil || !r.take("=") {
		return nil, errTOML
	}
	r.spaces()
	value, err := r.value(depth)
	if err != nil {
		return nil, err
	}
	for _, part := range key[:len(key)-1] {
		if !inline {
			if in.flags[part]&named != 0 {
				return nil, errTOML
			}
			marks = append(marks, func(in *table) func() { return func() { in.flags[part] |= named } }(in))
		}
		if in = in.below(part, !inline); in == nil {
			return nil, errTOML
		}
	}
	last := key[len(key)-1]
	if _, exists := in.values[last]; exists {
		return nil, errTOML
	}
	in.values[last] = value
	switch value.(type) {
	case []any, *table:
		in.flags[last] |= frozen
	}
	return marks, nil
}

var (
	dateTime = regexp.MustCompile(`\A([0-9]{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12][0-9]|3[01]))` +
		`(?:[Tt ](?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](?:\.[0-9]+)?(?:[Zz]|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])?)?`)
	clock  = regexp.MustCompile(`\A(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](?:\.[0-9]+)?`)
	number = regexp.MustCompile(`\A(?:0(?:x[0-9A-Fa-f](?:_?[0-9A-Fa-f])*|b[01](?:_?[01])*|o[0-7](?:_?[0-7])*)|` +
		`[+-]?(?:0|[1-9](?:_?[0-9])*)((?:\.[0-9](?:_?[0-9])*)?(?:[eE][+-]?[0-9](?:_?[0-9])*)?))`)
)

func (r *tomlReader) value(depth int) (any, error) {
	if depth > maxValues || r.at >= len(r.text) {
		return nil, errTOML
	}
	switch r.text[r.at] {
	case '"', '\'':
		if text, ok := r.string(); ok {
			return text, nil
		}
		return nil, errTOML
	case '[':
		r.at++
		return r.list(depth)
	case '{':
		r.at++
		return r.inline(depth)
	}
	if r.take("true") || r.take("false") {
		return nil, nil
	}
	rest := r.text[r.at:]
	if match := dateTime.FindStringSubmatch(rest); match != nil {
		// The year 0 does not exist.
		if _, err := time.Parse(time.DateOnly, match[1]); err != nil || strings.HasPrefix(match[1], "0000") {
			return nil, errTOML
		}
		r.at += len(match[0])
		return nil, nil
	}
	if match := clock.FindString(rest); match != "" {
		r.at += len(match)
		return nil, nil
	}
	if match := number.FindStringSubmatch(rest); match != nil {
		// As in other programs, a number with thousands of digits is an error.
		if len(rest) > 1 && match[1] == "" && !strings.ContainsAny(match[0], "xbo") && len(strings.Trim(strings.ReplaceAll(match[0], "_", ""), "+-")) > 4300 {
			return nil, errTOML
		}
		r.at += len(match[0])
		return nil, nil
	}
	for _, word := range []string{"inf", "nan", "+inf", "-inf", "+nan", "-nan"} {
		if r.take(word) {
			return nil, nil
		}
	}
	return nil, errTOML
}

func (r *tomlReader) list(depth int) (any, error) {
	found := []any{}
	for {
		if !r.gaps() {
			return nil, errTOML
		}
		if r.take("]") {
			return found, nil
		}
		one, err := r.value(depth + 1)
		if err != nil || !r.gaps() {
			return nil, errTOML
		}
		found = append(found, one)
		if r.take("]") {
			return found, nil
		}
		if !r.take(",") {
			return nil, errTOML
		}
	}
}

func (r *tomlReader) inline(depth int) (any, error) {
	found := newTable()
	if r.spaces(); r.take("}") {
		return found, nil
	}
	for {
		if _, err := r.pairAt(found, true, depth+1); err != nil {
			return nil, err
		}
		if r.spaces(); r.take("}") {
			return found, nil
		}
		if !r.take(",") {
			return nil, errTOML
		}
	}
}

func (r *tomlReader) string() (string, bool) {
	quote := r.text[r.at : r.at+1]
	if !r.take(quote + quote + quote) {
		if r.at++; quote == `"` {
			return r.quoted(false)
		}
		text, ok := r.until("'", "\t", false)
		r.at++
		return text, ok
	}
	r.take("\n")
	var text string
	var ok bool
	if quote == `"` {
		text, ok = r.quoted(true)
	} else if text, ok = r.until("'''", "\t\n", false); ok {
		r.at += 3
	}
	for range 2 { // quotes right in front of the last three belong to the text
		if ok && r.take(quote) {
			text += quote
		}
	}
	return text, ok
}

// quoted reads until the closing quotes, of a text that can have escapes.
func (r *tomlReader) quoted(lines bool) (string, bool) {
	var out strings.Builder
	for r.at < len(r.text) {
		switch one := r.text[r.at]; {
		case one == '"':
			if !lines {
				r.at++
				return out.String(), true
			}
			if r.take(`"""`) {
				return out.String(), true
			}
			out.WriteByte(one)
			r.at++
		case one == '\\':
			r.at++
			if !r.escape(&out, lines) {
				return "", false
			}
		case isControl(rune(one)) && one != '\t' && (one != '\n' || !lines):
			return "", false
		default:
			out.WriteByte(one)
			r.at++
		}
	}
	return "", false
}

var tomlEscapes = map[byte]byte{'b': '\b', 't': '\t', 'n': '\n', 'f': '\f', 'r': '\r', '"': '"', '\\': '\\'}

func (r *tomlReader) escape(out *strings.Builder, lines bool) bool {
	if r.at >= len(r.text) {
		return false
	}
	one := r.text[r.at]
	if lines && (one == ' ' || one == '\t' || one == '\n') { // the line goes on with the next character that is no space
		if r.spaces(); r.at < len(r.text) && !r.take("\n") {
			return false
		}
		r.skip(" \t\n")
		return true
	}
	r.at++
	if known, ok := tomlEscapes[one]; ok {
		out.WriteByte(known)
		return true
	}
	size := 0
	if one == 'u' {
		size = 4
	} else if one == 'U' {
		size = 8
	}
	if size == 0 || r.at+size > len(r.text) {
		return false
	}
	code, err := strconv.ParseUint(r.text[r.at:r.at+size], 16, 32)
	if err != nil || code > utf8.MaxRune || !utf8.ValidRune(rune(code)) {
		return false
	}
	out.WriteRune(rune(code))
	r.at += size
	return true
}
