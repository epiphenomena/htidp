package main

import (
	"bytes"
	"encoding/json"
	"io"
	"mime"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"unicode/utf8"
)

// Form is what negotiation picks (00 §2).
type Form int

const (
	HTML Form = iota
	JSON
	VCard
)

// negotiate reads Accept by 00 §2: only the three exact types count, wildcards and q=0 are
// ignored, the highest q wins, and a tie goes JSON, vCard, HTML.
func negotiate(accept string, hasVCard bool) Form {
	best, bestQ := HTML, -1.0
	rank := map[Form]int{JSON: 0, VCard: 1, HTML: 2}
	for _, part := range strings.Split(accept, ",") {
		params := strings.Split(part, ";")
		mt := strings.ToLower(strings.TrimSpace(params[0]))
		var f Form
		switch mt {
		case "application/json":
			f = JSON
		case "text/vcard":
			if !hasVCard {
				continue
			}
			f = VCard
		case "text/html":
			f = HTML
		default:
			continue
		}
		q := 1.0
		for _, p := range params[1:] {
			k, v, ok := strings.Cut(strings.TrimSpace(p), "=")
			if ok && strings.ToLower(strings.TrimSpace(k)) == "q" {
				if n, err := strconv.ParseFloat(strings.TrimSpace(v), 64); err == nil {
					q = n
				} else {
					q = 0
				}
			}
		}
		if q <= 0 {
			continue
		}
		if q > bestQ || (q == bestQ && rank[f] < rank[best]) {
			best, bestQ = f, q
		}
	}
	if bestQ < 0 {
		return HTML
	}
	return best
}

// Body is an action request body, read by 00 §5. Values are kept as the JSON body gave them
// (string, float64, bool, []any, any) or as form strings.
type Body struct {
	vals    map[string]any
	form    bool
	lists   map[string]bool // form: names in _lists
	repeats map[string]int  // form: how often each name came
}

type bodyError struct {
	status int
	detail string
}

func (e *bodyError) Error() string { return e.detail }

const maxBody = 64 << 10

// readBody reads the body. limit is the largest size allowed.
func readBody(r *http.Request, limit int64) (*Body, error) {
	raw, err := readRaw(r, limit)
	if err != nil {
		return nil, err
	}
	return parseBody(r, raw)
}

// readRaw reads the bytes of a body: a signed request is checked against them (20 §9.3).
func readRaw(r *http.Request, limit int64) ([]byte, error) {
	raw, err := io.ReadAll(io.LimitReader(r.Body, limit+1))
	if err != nil {
		return nil, &bodyError{400, "The body could not be read."}
	}
	if int64(len(raw)) > limit {
		return nil, &bodyError{413, "The body is too large."}
	}
	return raw, nil
}

func parseBody(r *http.Request, raw []byte) (*Body, error) {
	b := &Body{vals: map[string]any{}, lists: map[string]bool{}, repeats: map[string]int{}}
	mt, _, _ := mime.ParseMediaType(r.Header.Get("Content-Type"))
	if len(bytes.TrimSpace(raw)) == 0 {
		// An empty form is a form with no fields: its booleans are false (00 §5 rule 4).
		b.form = mt == "application/x-www-form-urlencoded"
		return b, nil
	}
	switch mt {
	case "application/json":
		if !utf8.Valid(raw) {
			return nil, &bodyError{400, "The body is not UTF-8."}
		}
		var v any
		dec := json.NewDecoder(bytes.NewReader(raw))
		if err := dec.Decode(&v); err != nil {
			return nil, &bodyError{400, "The body is not JSON."}
		}
		if dec.More() {
			return nil, &bodyError{400, "The body is more than one JSON value."}
		}
		obj, ok := v.(map[string]any)
		if !ok {
			return nil, &bodyError{400, "The body is not a JSON object."}
		}
		b.vals = obj
	case "application/x-www-form-urlencoded":
		if !utf8.Valid(raw) {
			return nil, &bodyError{400, "The body is not UTF-8."}
		}
		q, err := url.ParseQuery(string(raw))
		if err != nil {
			return nil, &bodyError{400, "The form encoding is bad."}
		}
		b.form = true
		for k, vs := range q {
			if k == "_lists" {
				for _, v := range vs {
					b.lists[v] = true
				}
				continue
			}
			b.repeats[k] = len(vs)
			items := make([]any, len(vs))
			for i, v := range vs {
				if !utf8.ValidString(v) {
					return nil, &bodyError{400, "The body is not UTF-8."}
				}
				items[i] = v
			}
			b.vals[k] = items
		}
	default:
		return nil, &bodyError{415, "The body is neither form-encoded nor JSON."}
	}
	return b, nil
}

// Fields reads a body against declared fields, by 00 §5. It gives the problems it finds as
// field errors; the caller answers 422 with them.
type Fields struct {
	b    *Body
	errs []FieldError
}

type FieldError struct {
	Field, Detail string
}

func (b *Body) fields() *Fields { return &Fields{b: b} }

func (f *Fields) fail(field, detail string) { f.errs = append(f.errs, FieldError{field, detail}) }

func (f *Fields) Errs() []FieldError { return f.errs }

// raw gives the single value of a field that is not a list, and whether it was present.
func (f *Fields) raw(name string) (any, bool) {
	v, ok := f.b.vals[name]
	if !ok {
		return nil, false
	}
	if f.b.form {
		items := v.([]any)
		if len(items) > 1 {
			f.fail(name, "The field appears more than once.")
			return nil, false
		}
		return items[0], true
	}
	return v, true
}

// Text gives a trimmed text value: present is false when the field was left out. Empty means
// "no value" (00 §5 rule 8).
func (f *Fields) Text(name string, max int, required bool) (string, bool) {
	v, ok := f.raw(name)
	if !ok {
		if required && !f.has(name) {
			f.fail(name, "Required.")
		}
		return "", false
	}
	s, isStr := v.(string)
	if !isStr {
		switch n := v.(type) {
		case float64:
			s = strconv.FormatFloat(n, 'f', -1, 64)
		case bool:
			s = strconv.FormatBool(n)
		default:
			f.fail(name, "Must be a string.")
			return "", false
		}
	}
	s = strings.TrimSpace(s)
	if required && s == "" {
		f.fail(name, "Required.")
		return "", true
	}
	if max > 0 && utf8.RuneCountInString(s) > max {
		f.fail(name, "Longer than "+strconv.Itoa(max)+" characters.")
		return "", true
	}
	return s, true
}

func (f *Fields) has(name string) bool {
	for _, e := range f.errs {
		if e.Field == name {
			return true
		}
	}
	return false
}

// Int gives an integer field. present is false when it was left out or empty.
func (f *Fields) Int(name string) (int, bool) {
	v, ok := f.raw(name)
	if !ok {
		return 0, false
	}
	switch n := v.(type) {
	case float64:
		if n != float64(int64(n)) {
			f.fail(name, "Must be a whole number.")
			return 0, false
		}
		return int(n), true
	case string:
		s := strings.TrimSpace(n)
		if s == "" {
			return 0, false
		}
		i, err := strconv.Atoi(s)
		if err != nil {
			f.fail(name, "Must be a whole number.")
			return 0, false
		}
		return i, true
	}
	f.fail(name, "Must be a whole number.")
	return 0, false
}

// Bool gives a boolean field. A form that leaves it out means false (00 §5 rule 4).
func (f *Fields) Bool(name string) (bool, bool) {
	v, ok := f.raw(name)
	if !ok {
		if f.b.form {
			return false, true
		}
		return false, false
	}
	switch x := v.(type) {
	case bool:
		return x, true
	case string:
		switch strings.TrimSpace(x) {
		case "true":
			return true, true
		case "false", "":
			return false, true
		}
	}
	f.fail(name, "Must be true or false.")
	return false, false
}

// List gives a list field, cleaned by 00 §3: items trimmed, empties dropped, repeats removed.
// present is false when the list is left out.
func (f *Fields) List(name string) ([]string, bool) {
	v, ok := f.b.vals[name]
	if !ok {
		if f.b.form && f.b.lists[name] {
			return []string{}, true
		}
		return nil, false
	}
	var items []any
	if f.b.form {
		items = v.([]any)
	} else {
		arr, isArr := v.([]any)
		if !isArr {
			f.fail(name, "Must be a list of strings.")
			return nil, false
		}
		items = arr
	}
	out := []string{}
	seen := map[string]bool{}
	for _, it := range items {
		s, isStr := it.(string)
		if !isStr {
			f.fail(name, "Must be a list of strings.")
			return nil, false
		}
		s = strings.TrimSpace(s)
		if s == "" || seen[s] {
			continue
		}
		seen[s] = true
		out = append(out, s)
	}
	return out, true
}

// JSON gives a json field: the value itself in a JSON body, JSON text in a form.
func (f *Fields) JSON(name string, max int) (any, bool) {
	v, ok := f.raw(name)
	if !ok {
		return nil, false
	}
	if f.b.form {
		s := strings.TrimSpace(v.(string))
		if s == "" {
			return nil, false
		}
		if max > 0 && len(s) > max {
			f.fail(name, "Too large.")
			return nil, false
		}
		var out any
		if err := json.Unmarshal([]byte(s), &out); err != nil {
			f.fail(name, "Not JSON.")
			return nil, false
		}
		return out, true
	}
	if s, ok := v.(string); ok && strings.TrimSpace(s) == "" {
		return nil, false // empty is no value (00 §5 rule 8)
	}
	if max > 0 {
		enc, _ := json.Marshal(v)
		if len(enc) > max {
			f.fail(name, "Too large.")
			return nil, false
		}
	}
	return v, true
}
