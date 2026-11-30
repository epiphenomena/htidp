package main

import (
	"bytes"
	"encoding/json"
	"html"
	"html/template"
	"net/url"
	"regexp"
	"sort"
	"strings"
	"unicode/utf8"
)

// Entries and the card built from them (11, 12 §4).

var adrParts = []string{"street-address", "locality", "region", "postal-code", "country-name"}

type Entry struct {
	ID       string
	Property string
	Value    string            // every property but adr
	Adr      map[string]string // adr: the parts present
	Label    string
}

func (e *Entry) jsonValue() any {
	if e.Property == "adr" {
		o := Obj{}
		for _, p := range adrParts {
			o.Add(p, e.Adr[p])
		}
		return o
	}
	return e.Value
}

// plain is the value as one line: an address gives its parts joined by a comma and a space.
func (e *Entry) plain() string {
	if e.Property == "adr" {
		return adrLine(e.Adr)
	}
	return e.Value
}

func adrLine(parts map[string]string) string {
	var out []string
	for _, p := range adrParts {
		if parts[p] != "" {
			out = append(out, parts[p])
		}
	}
	return strings.Join(out, ", ")
}

// optionLabel is 12 §2: `tel (mobile): +15555550100`, at most 200 code points.
func (e *Entry) optionLabel() string {
	s := e.Property
	if e.Label != "" {
		s += " (" + e.Label + ")"
	}
	s += ": " + e.plain()
	s = strings.Join(strings.Fields(s), " ")
	if utf8.RuneCountInString(s) > 200 {
		s = string([]rune(s)[:199]) + "…"
	}
	return s
}

func hAdr(parts map[string]string) map[string]any {
	props := map[string]any{}
	for _, p := range adrParts {
		if parts[p] != "" {
			props[p] = []any{parts[p]}
		}
	}
	return map[string]any{"type": []any{"h-adr"}, "properties": props, "value": adrLine(parts)}
}

// buildCard is 11 §6: the entries chosen, in card order, with name added when missing.
func buildCard(entries []*Entry, chosen map[string]bool, name string) Card {
	props := map[string]any{}
	order := []string{}
	for _, e := range entries {
		if !chosen[e.ID] {
			continue
		}
		if _, seen := props[e.Property]; !seen {
			order = append(order, e.Property)
		}
		var item any = e.Value
		if e.Property == "adr" {
			item = hAdr(e.Adr)
		}
		if e.Label != "" {
			item = map[string]any{
				"type":       []any{"h-x-labeled"},
				"properties": map[string]any{"label": []any{e.Label}, "value": []any{item}},
				"value":      e.plain(),
			}
		}
		list, _ := props[e.Property].([]any)
		props[e.Property] = append(list, item)
	}
	if _, ok := props["name"]; !ok {
		props["name"] = []any{name}
		order = append([]string{"name"}, order...)
	}
	return Card{"type": []any{"h-card"}, "properties": props, orderKey: order}
}

// orderKey holds a built card's property order (11 §6: the owner's card order). Go maps have no
// order, so MarshalJSON writes the properties in this order and leaves the key itself out.
const orderKey = "\x00order"

func (c Card) order() []string {
	props, _ := c["properties"].(map[string]any)
	known, _ := c[orderKey].([]string)
	out := []string{}
	seen := map[string]bool{}
	for _, k := range known {
		if _, ok := props[k]; ok && !seen[k] {
			out = append(out, k)
			seen[k] = true
		}
	}
	var rest []string
	for k := range props {
		if !seen[k] {
			rest = append(rest, k)
		}
	}
	sort.Strings(rest)
	return append(out, rest...)
}

func (c Card) MarshalJSON() ([]byte, error) {
	var b bytes.Buffer
	b.WriteByte('{')
	keys := []string{}
	for k := range c {
		if k != orderKey && k != "properties" {
			keys = append(keys, k)
		}
	}
	sort.Strings(keys)
	first := true
	put := func(k string, v any) error {
		if !first {
			b.WriteByte(',')
		}
		first = false
		kb, _ := json.Marshal(k)
		vb, err := json.Marshal(v)
		if err != nil {
			return err
		}
		b.Write(kb)
		b.WriteByte(':')
		b.Write(vb)
		return nil
	}
	for _, k := range keys {
		if err := put(k, c[k]); err != nil {
			return nil, err
		}
	}
	if props, ok := c["properties"].(map[string]any); ok {
		if !first {
			b.WriteByte(',')
		}
		first = false
		b.WriteString(`"properties":{`)
		for i, k := range c.order() {
			if i > 0 {
				b.WriteByte(',')
			}
			kb, _ := json.Marshal(k)
			vb, err := json.Marshal(props[k])
			if err != nil {
				return nil, err
			}
			b.Write(kb)
			b.WriteByte(':')
			b.Write(vb)
		}
		b.WriteByte('}')
	}
	b.WriteByte('}')
	return b.Bytes(), nil
}

// chosenIDs is the view's entries, plus also, minus except.
func chosenIDs(view, also, except []string) map[string]bool {
	m := map[string]bool{}
	for _, id := range view {
		m[id] = true
	}
	for _, id := range also {
		m[id] = true
	}
	for _, id := range except {
		delete(m, id)
	}
	return m
}

var propName = regexp.MustCompile(`^[a-z][a-z0-9-]*$`)

// validCard checks a card from elsewhere against 11 §1 and its limits. It gives the card in
// the shape this host stores, or nil.
func validCard(v any) Card {
	m, ok := v.(map[string]any)
	if !ok {
		return nil
	}
	types, ok := m["type"].([]any)
	if !ok || !containsStr(types, "h-card") {
		return nil
	}
	props, ok := m["properties"].(map[string]any)
	if !ok {
		return nil
	}
	count := 0
	for k, vals := range props {
		if !propName.MatchString(k) || len(k) > 64 {
			return nil
		}
		list, ok := vals.([]any)
		if !ok || len(list) == 0 {
			return nil
		}
		for _, it := range list {
			count++
			if !validItem(k, it, true) {
				return nil
			}
		}
	}
	if count > 100 {
		return nil
	}
	names, _ := props["name"].([]any)
	if len(names) == 0 {
		return nil
	}
	enc, _ := json.Marshal(m)
	if len(enc) > 16384 {
		return nil
	}
	return Card(m)
}

func validItem(prop string, it any, top bool) bool {
	switch x := it.(type) {
	case string:
		return utf8.RuneCountInString(x) <= 1024
	case map[string]any:
		types, _ := x["type"].([]any)
		switch {
		case prop == "photo" && types == nil:
			s, ok := x["value"].(string)
			if !ok || utf8.RuneCountInString(s) > 1024 {
				return false
			}
			if alt, has := x["alt"]; has {
				if _, ok := alt.(string); !ok {
					return false
				}
			}
			return true
		case containsStr(types, "h-adr"):
			p, ok := x["properties"].(map[string]any)
			if !ok || len(p) == 0 {
				return false
			}
			for k, vals := range p {
				list, ok := vals.([]any)
				if !ok || len(list) == 0 || !propName.MatchString(k) {
					return false
				}
				for _, v := range list {
					s, ok := v.(string)
					if !ok || utf8.RuneCountInString(s) > 200 {
						return false
					}
				}
			}
			return true
		case top && containsStr(types, "h-x-labeled"):
			p, ok := x["properties"].(map[string]any)
			if !ok {
				return false
			}
			labels, _ := p["label"].([]any)
			values, _ := p["value"].([]any)
			if len(labels) != 1 || len(values) != 1 {
				return false
			}
			l, ok := labels[0].(string)
			if !ok || utf8.RuneCountInString(l) > 40 {
				return false
			}
			return validItem(prop, values[0], false)
		}
	}
	return false
}

func containsStr(list []any, s string) bool {
	for _, v := range list {
		if v == s {
			return true
		}
	}
	return false
}

// sortedProps gives the properties of a card with name first, the rest in card order (by name
// for a card from elsewhere), so that a page lists them the same way every time.
func sortedProps(c Card) []string {
	props, _ := c["properties"].(map[string]any)
	var keys []string
	for _, k := range c.order() {
		if k != "name" {
			keys = append(keys, k)
		}
	}
	if _, ok := props["name"]; ok {
		keys = append([]string{"name"}, keys...)
	}
	return keys
}

func cardValues(c Card, prop string) []any {
	props, _ := c["properties"].(map[string]any)
	list, _ := props[prop].([]any)
	return list
}

// firstPlain gives the first value of a property as a string.
func firstPlain(c Card, prop string) string {
	for _, it := range cardValues(c, prop) {
		if s := itemPlain(it); s != "" {
			return s
		}
	}
	return ""
}

func itemPlain(it any) string {
	switch x := it.(type) {
	case string:
		return x
	case map[string]any:
		if s, ok := x["value"].(string); ok {
			return s
		}
	}
	return ""
}

// ---------------------------------------------------------------------------------------------
// The HTML form of a card (11 §5, §8). Every value is escaped; links are made only from known
// schemes; a photo loads only from https.

func cardHTML(c Card) template.HTML {
	var b strings.Builder
	b.WriteString(`<section class="h-card" data-member="card">`)
	for _, prop := range sortedProps(c) {
		for _, it := range cardValues(c, prop) {
			b.WriteString("\n  ")
			b.WriteString(itemHTML(prop, it))
		}
	}
	b.WriteString("\n</section>")
	return template.HTML(b.String())
}

var esc = html.EscapeString

func className(prop string) string {
	switch prop {
	case "photo", "url", "impp":
		return "u-" + prop
	case "bday":
		return "dt-" + prop
	}
	return "p-" + prop
}

func schemeOK(raw string, schemes ...string) bool {
	u, err := url.Parse(raw)
	if err != nil {
		return false
	}
	for _, s := range schemes {
		if strings.EqualFold(u.Scheme, s) {
			return true
		}
	}
	return false
}

// linkTo gives the href a value may have, or "" when it gets none.
func linkTo(prop, v string) string {
	switch prop {
	case "tel":
		return "tel:" + v
	case "email":
		return "mailto:" + v
	case "url":
		if schemeOK(v, "http", "https") {
			return v
		}
	case "impp":
		if schemeOK(v, "xmpp", "sip", "sips") {
			return v
		}
	}
	return ""
}

func itemHTML(prop string, it any) string {
	cls := className(prop)
	switch x := it.(type) {
	case string:
		switch {
		case prop == "photo" && schemeOK(x, "https"):
			return `<p><img class="u-photo" src="` + esc(x) + `" width="96" height="96"></p>`
		case prop == "bday":
			return `<p>Birthday <time class="dt-bday" datetime="` + esc(x) + `">` + esc(x) + `</time></p>`
		}
		if href := linkTo(prop, x); href != "" {
			return `<p><a class="` + cls + `" href="` + esc(href) + `">` + esc(x) + `</a></p>`
		}
		return `<p class="` + cls + `">` + esc(x) + `</p>`
	case map[string]any:
		types, _ := x["type"].([]any)
		switch {
		case types == nil: // a photo with alt text
			src, _ := x["value"].(string)
			alt, _ := x["alt"].(string)
			if schemeOK(src, "https") {
				return `<p><img class="u-photo" src="` + esc(src) + `" alt="` + esc(alt) + `" width="96" height="96"></p>`
			}
			return `<p class="` + cls + `">` + esc(src) + `</p>`
		case containsStr(types, "h-adr"):
			return `<p class="` + cls + ` h-adr">` + adrSpans(x) + `</p>`
		case containsStr(types, "h-x-labeled"):
			p, _ := x["properties"].(map[string]any)
			labels, _ := p["label"].([]any)
			values, _ := p["value"].([]any)
			label, _ := labels[0].(string)
			var inner string
			switch v := values[0].(type) {
			case string:
				inner = `<span class="p-value value">`
				if href := linkTo(prop, v); href != "" {
					inner += `<a href="` + esc(href) + `">` + esc(v) + `</a>`
				} else {
					inner += esc(v)
				}
				inner += `</span>`
			case map[string]any:
				inner = `<span class="p-value value h-adr">` + adrSpans(v) + `</span>`
			}
			return `<p class="` + cls + ` h-x-labeled"><span class="p-label">` + esc(label) + `</span> ` + inner + `</p>`
		}
	}
	return ""
}

func adrSpans(item map[string]any) string {
	p, _ := item["properties"].(map[string]any)
	var parts []string
	seen := map[string]bool{}
	emit := func(k string) {
		vals, _ := p[k].([]any)
		for _, v := range vals {
			s, _ := v.(string)
			parts = append(parts, `<span class="p-`+k+`">`+esc(s)+`</span>`)
		}
		seen[k] = true
	}
	for _, k := range adrParts {
		emit(k)
	}
	var rest []string
	for k := range p {
		if !seen[k] {
			rest = append(rest, k)
		}
	}
	sort.Strings(rest)
	for _, k := range rest {
		emit(k)
	}
	return strings.Join(parts, ", ")
}

// ---------------------------------------------------------------------------------------------
// The vCard form (11 §7).

var e164 = regexp.MustCompile(`^\+[1-9][0-9]{1,14}$`)

var simpleVCard = map[string]string{"nickname": "NICKNAME", "email": "EMAIL", "url": "URL", "org": "ORG",
	"job-title": "TITLE", "note": "NOTE", "impp": "IMPP"}

func vEscape(s string) string {
	r := strings.NewReplacer(`\`, `\\`, `,`, `\,`, `;`, `\;`, "\r\n", `\n`, "\n", `\n`, "\r", `\n`)
	return r.Replace(s)
}

// foldLine folds one content line at 75 bytes, never inside a UTF-8 sequence.
func foldLine(line string) string {
	var b strings.Builder
	limit := 75
	n := 0
	for _, r := range line {
		size := utf8.RuneLen(r)
		if n+size > limit {
			b.WriteString("\r\n ")
			n = 1
			limit = 75
		}
		b.WriteRune(r)
		n += size
	}
	b.WriteString("\r\n")
	return b.String()
}

func vcard(c Card, fallback string) []byte {
	var b strings.Builder
	line := func(s string) { b.WriteString(foldLine(s)) }
	line("BEGIN:VCARD")
	line("VERSION:4.0")
	fn := firstPlain(c, "name")
	if fn == "" {
		fn = fallback
	}
	line("FN:" + vEscape(fn))
	for _, prop := range vcardOrder(c) {
		for _, it := range cardValues(c, prop) {
			label, inner := "", it
			if m, ok := it.(map[string]any); ok {
				if types, _ := m["type"].([]any); containsStr(types, "h-x-labeled") {
					p, _ := m["properties"].(map[string]any)
					ls, _ := p["label"].([]any)
					vs, _ := p["value"].([]any)
					if len(ls) > 0 && len(vs) > 0 {
						label, _ = ls[0].(string)
						inner = vs[0]
					}
				}
			}
			params := ""
			switch {
			case label == "home" || label == "work":
				params = ";TYPE=" + label
			case label == "mobile" && prop == "tel":
				params = ";TYPE=cell"
			}
			s, _ := inner.(string)
			switch prop {
			case "photo":
				if m, ok := inner.(map[string]any); ok {
					s, _ = m["value"].(string)
				}
				line("PHOTO" + params + ":" + vEscape(s))
			case "tel":
				if e164.MatchString(s) {
					line("TEL;VALUE=uri" + params + ":" + vEscape("tel:"+s))
				} else {
					line("TEL" + params + ":" + vEscape(s))
				}
			case "adr":
				parts := []string{s, "", "", "", ""}
				if m, ok := inner.(map[string]any); ok {
					p, _ := m["properties"].(map[string]any)
					for i, k := range adrParts {
						vals, _ := p[k].([]any)
						parts[i] = ""
						if len(vals) > 0 {
							parts[i], _ = vals[0].(string)
						}
					}
				}
				for i := range parts {
					parts[i] = vEscape(parts[i])
				}
				line("ADR" + params + ":;;" + strings.Join(parts, ";"))
			case "bday":
				if strings.HasPrefix(s, "--") {
					s = "--" + strings.ReplaceAll(s[2:], "-", "")
				} else {
					s = strings.ReplaceAll(s, "-", "")
				}
				line("BDAY" + params + ":" + vEscape(s))
			default:
				if name, ok := simpleVCard[prop]; ok {
					line(name + params + ":" + vEscape(s))
				}
			}
		}
	}
	line("END:VCARD")
	return []byte(b.String())
}

func vcardOrder(c Card) []string {
	var out []string
	for _, p := range sortedProps(c) {
		if p != "name" {
			out = append(out, p)
		}
	}
	return out
}

// summaryLine is the one line a contacts list shows (12 §7): organisation and first phone, or
// failing those the first email or locality.
func summaryLine(c Card, note string) string {
	var parts []string
	for _, p := range []string{"org", "job-title", "tel", "email"} {
		if s := firstPlain(c, p); s != "" {
			parts = append(parts, s)
		}
		if len(parts) == 2 {
			break
		}
	}
	s := strings.Join(parts, " · ")
	if s == "" {
		s = note
	}
	s = strings.Join(strings.Fields(s), " ")
	if utf8.RuneCountInString(s) > 120 {
		s = string([]rune(s)[:119]) + "…"
	}
	return s
}

// firstPhoto is the URL of the first photo, when it is https.
func firstPhoto(c Card) string {
	for _, it := range cardValues(c, "photo") {
		var s string
		switch x := it.(type) {
		case string:
			s = x
		case map[string]any:
			if types, _ := x["type"].([]any); containsStr(types, "h-x-labeled") {
				p, _ := x["properties"].(map[string]any)
				vs, _ := p["value"].([]any)
				if len(vs) > 0 {
					s = itemPlain(vs[0])
				}
			} else {
				s, _ = x["value"].(string)
			}
		}
		if strings.HasPrefix(s, "https://") && len(s) <= 2048 {
			return s
		}
		return ""
	}
	return ""
}
