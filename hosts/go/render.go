package main

import (
	"html/template"
	"sort"
	"strconv"
	"strings"
	"time"
)

// The HTML form (00 §4). One function writes any resource: members as data-member elements,
// links as <a rel>, actions as forms. The page shell is an html/template; everything inside
// <body> is built here with every value escaped.

var pageTmpl = template.Must(template.New("page").Parse(`<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{.Title}}</title>
<link rel="stylesheet" href="{{.Style}}">
{{- if .Self}}
<link rel="self" href="{{.Self}}">
{{- end}}
</head>
<body data-type="{{.Type}}">
{{.Nav}}
{{.Body}}
</body>
</html>
`))

const stylesheet = `body{font:16px/1.5 system-ui,sans-serif;max-width:42rem;margin:0 auto;padding:1rem;color:#222;background:#fff}
@media (prefers-color-scheme:dark){body{color:#ddd;background:#181818}a{color:#8cf}}
h1{font-size:1.6rem;margin:.5rem 0}h2{font-size:1.2rem;margin-top:1.5rem}
nav{font-size:.9rem;margin-bottom:1rem}nav a{margin-right:.8rem}
form{margin:1rem 0;padding:.6rem .8rem;border:1px solid #8884;border-radius:6px}
label{display:block}input,select,textarea{font:inherit;max-width:100%}
input:not([type=checkbox]),select,textarea{display:block;width:100%;box-sizing:border-box}
fieldset{border:1px solid #8884;border-radius:6px}fieldset label{display:block}
.items{list-style:none;padding:0}.items>li{border-top:1px solid #8884;padding:.5rem 0}
.h-card{padding:.4rem .8rem;border-left:3px solid #8888;margin:.5rem 0}
.meta{color:#777;font-size:.9rem}code,data{font-family:inherit}
`

type pageData struct {
	Title, Style, Self, Type string
	Nav, Body                template.HTML
}

// Nav is a plain link (no rel, so not a link of the resource) shown at the top of a page.
type Nav struct{ Href, Text string }

func renderPage(base string, res *Res, nav []Nav) []byte {
	var navHTML strings.Builder
	if len(nav) > 0 {
		navHTML.WriteString("<nav>")
		for _, n := range nav {
			navHTML.WriteString(`<a href="` + esc(n.Href) + `">` + esc(n.Text) + `</a>`)
		}
		navHTML.WriteString("</nav>")
	}
	var b strings.Builder
	title := res.Title
	if title == "" {
		title = res.Type
	}
	b.WriteString("<h1>" + esc(title) + "</h1>\n")
	writeRes(&b, res, true)
	var out strings.Builder
	pageTmpl.Execute(&out, pageData{Title: title, Style: base + "/style.css", Self: res.Self(), Type: res.Type,
		Nav: template.HTML(navHTML.String()), Body: template.HTML(b.String())})
	return []byte(out.String())
}

var memberLabels = map[string]string{
	"id": "Id", "state": "State", "name": "Name", "note": "Note", "petname": "Your name for them",
	"view": "View", "also": "Also shown", "except": "Never shown", "one-sided": "One-sided", "created": "Made",
	"was": "Earlier URL of your side", "fetched": "Fetched", "summary": "Summary", "photo": "Photo",
	"peer": "Peer", "expires": "Open until", "url": "Invite URL", "review": "Review", "uses-left": "Uses left",
	"property": "Property", "value": "Value", "label": "Label", "entries": "Entries", "status": "Status",
	"title": "Title", "detail": "Detail", "field": "Field", "peer-status": "Their host answered",
	"jws": "Key set", "seq": "Sequence", "root-kid": "Root key", "host-key": "Host key", "host-kid": "Host key id",
	"verified": "Verified", "safety-number": "Safety number", "org": "Organization", "role": "Role",
	"until": "Until", "chain": "Chain", "views": "Views", "vouches": "Vouches", "keys": "Keys",
	"conflict": "Conflicting key set", "offered": "Offered key set",
	"policy": "Policy", "may-send": "May send", "kinds": "Kinds", "urgency": "Urgency",
	"digest-times": "Digest times", "zone": "Time zone", "on": "On", "endpoint": "Endpoint",
	"vapid": "Server key", "pushes": "Devices", "requests": "Requests", "messages": "Messages",
	"direction": "Direction", "delivery": "Delivery", "reason": "Reason", "sealed": "Sealed",
	"text": "Text", "fields": "Fields", "retracts": "Retracts", "message": "Message", "tel": "Phone",
	"email": "Email", "received": "Received", "added": "Added", "kind": "Kind", "at": "At",
	"count": "Count", "ice-servers": "Relay servers", "urls": "URLs", "username": "User", "credential": "Password",
}

func labelOf(name string) string {
	if l, ok := memberLabels[name]; ok {
		return l
	}
	return name
}

// writeRes writes the members, links and actions of a resource. The root's own type and self
// link are on <body> and in <head>; a nested resource carries both on its <li>.
func writeRes(b *strings.Builder, res *Res, root bool) {
	inSection := map[string]bool{}
	for _, s := range res.Sections {
		inSection[s.Member], inSection["action:"+s.Action] = true, true
	}
	for _, kv := range res.Members {
		if !inSection[kv.K] {
			writeMember(b, kv.K, kv.V)
		}
	}
	writeSections(b, res)
	var links []Link
	for _, l := range res.Links {
		if root && l.Rel == "self" {
			continue
		}
		links = append(links, l)
	}
	if len(links) > 0 {
		b.WriteString(`<p class="links">`)
		for i, l := range links {
			if i > 0 {
				b.WriteString(" · ")
			}
			text := l.Text
			if text == "" {
				text = linkText(l.Rel)
			}
			extra := ""
			if l.Rel == "vcard" {
				extra = ` type="text/vcard" download`
			}
			b.WriteString(`<a rel="` + esc(l.Rel) + `" href="` + esc(l.Href) + `"` + extra + `>` + esc(text) + `</a>`)
		}
		b.WriteString("</p>\n")
	}
	for _, a := range res.Actions {
		if !inSection["action:"+a.Name] {
			writeForm(b, a, res.Members)
		}
	}
}

// writeSections writes each section: its heading, its list and the form that adds to it, when
// either is there.
func writeSections(b *strings.Builder, res *Res) {
	for _, s := range res.Sections {
		v, _ := res.Members.Get(s.Member)
		items, _ := v.([]*Res)
		var act *Action
		for _, a := range res.Actions {
			if a.Name == s.Action {
				act = a
			}
		}
		if len(items) == 0 && act == nil {
			continue
		}
		b.WriteString("<h2>" + esc(s.Heading) + "</h2>\n")
		if len(items) > 0 {
			b.WriteString("<ol class=\"items\">\n")
			for _, r := range items {
				b.WriteString(`<li data-member="` + esc(s.Member) + `" data-type="` + esc(r.Type) + `">` + "\n")
				if r.Title != "" {
					b.WriteString("<h3>" + esc(r.Title) + "</h3>\n")
				}
				writeRes(b, r, false)
				b.WriteString("</li>\n")
			}
			b.WriteString("</ol>\n")
		}
		if act != nil {
			writeForm(b, act, res.Members)
		}
	}
}

func linkText(rel string) string {
	switch rel {
	case "self":
		return "Open"
	case "vcard":
		return "Save to contacts"
	case "owner":
		return "Home"
	case "side":
		return "Your side"
	case "peer":
		return "Their side"
	}
	return strings.ToUpper(rel[:1]) + rel[1:]
}

func writeMembers(b *strings.Builder, o Obj) {
	for _, kv := range o {
		writeMember(b, kv.K, kv.V)
	}
}

func writeMember(b *strings.Builder, name string, v any) {
	dm := `data-member="` + esc(name) + `"`
	switch x := v.(type) {
	case Card:
		b.WriteString(string(cardHTML(x)) + "\n")
	case Time:
		b.WriteString(`<p class="meta">` + esc(labelOf(name)) + `: <time ` + dm + ` datetime="` + esc(string(x)) + `">` +
			esc(humanTime(string(x))) + `</time></p>` + "\n")
	case string:
		b.WriteString(`<p>` + esc(labelOf(name)) + `: <data ` + dm + ` value="` + esc(x) + `">` + esc(x) + `</data></p>` + "\n")
	case int:
		s := strconv.Itoa(x)
		b.WriteString(`<p>` + esc(labelOf(name)) + `: <data ` + dm + ` value="` + s + `">` + s + `</data></p>` + "\n")
	case bool:
		s := strconv.FormatBool(x)
		b.WriteString(`<p>` + esc(labelOf(name)) + `: <data ` + dm + ` value="` + s + `">` + s + `</data></p>` + "\n")
	case IDs:
		if len(x) == 0 {
			b.WriteString(`<p>` + esc(labelOf(name)) + `: none</p>` + "\n")
			return
		}
		b.WriteString(`<p>` + esc(labelOf(name)) + `: `)
		for i, s := range x {
			if i > 0 {
				b.WriteString(", ")
			}
			b.WriteString(`<data ` + dm + ` value="` + esc(s) + `">` + esc(s) + `</data>`)
		}
		b.WriteString("</p>\n")
	case []string:
		b.WriteString(`<p>` + esc(labelOf(name)) + ":</p>\n<ol>\n")
		for _, s := range x {
			b.WriteString(`<li><code ` + dm + `>` + esc(s) + "</code></li>\n")
		}
		b.WriteString("</ol>\n")
	case Obj:
		b.WriteString(`<div class="obj" ` + dm + `>` + "\n")
		writeMembers(b, x)
		b.WriteString("</div>\n")
	case []Obj:
		b.WriteString("<ul>\n")
		for _, o := range x {
			b.WriteString(`<li ` + dm + `>`)
			writeMembers(b, o)
			b.WriteString("</li>\n")
		}
		b.WriteString("</ul>\n")
	case map[string]any: // JSON as another host sent it: a sealed payload (32 §5)
		b.WriteString(`<div class="obj" ` + dm + `>` + "\n")
		keys := make([]string, 0, len(x))
		for k := range x {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		for _, k := range keys {
			writeMember(b, k, x[k])
		}
		b.WriteString("</div>\n")
	case []any:
		for _, item := range x {
			writeMember(b, name, item)
		}
	case float64:
		s := strconv.FormatFloat(x, 'f', -1, 64)
		b.WriteString(`<p>` + esc(labelOf(name)) + `: <data ` + dm + ` value="` + s + `">` + s + `</data></p>` + "\n")
	case int64:
		s := strconv.FormatInt(x, 10)
		b.WriteString(`<p>` + esc(labelOf(name)) + `: <data ` + dm + ` value="` + s + `">` + s + `</data></p>` + "\n")
	case []*Res:
		b.WriteString(`<ul class="items">` + "\n")
		for _, r := range x {
			b.WriteString(`<li ` + dm + ` data-type="` + esc(r.Type) + `">` + "\n")
			if r.Title != "" {
				b.WriteString("<h2>" + esc(r.Title) + "</h2>\n")
			}
			writeRes(b, r, false)
			b.WriteString("</li>\n")
		}
		b.WriteString("</ul>\n")
	}
}

func humanTime(s string) string {
	t, err := time.Parse(time.RFC3339, s)
	if err != nil {
		return s
	}
	return t.In(chicago).Format("2 January 2006, 15:04 MST")
}

var chicago = func() *time.Location {
	l, err := time.LoadLocation("America/Chicago")
	if err != nil {
		return time.UTC
	}
	return l
}()

var actionLabels = map[string]string{
	"update": "Save", "remove": "Remove", "add-entry": "Add", "create": "Create", "revoke": "Revoke",
	"accept": "Accept", "approve": "Approve", "share": "Save", "rename": "Rename", "refresh": "Fetch their card now",
	"end": "End this connection", "forward": "Forward", "export": "Download a copy", "import": "Import",
	"connect": "Connect", "leave-card": "Send", "changed": "Tell this side it changed", "moved": "Moved",
	"verify": "Save", "publish": "Publish", "add": "Add", "policy": "Save", "digest": "Save", "send": "Send",
	"invite": "Invite", "delete": "Delete",
}

func writeForm(b *strings.Builder, a *Action, members Obj) {
	if a.Disclose != "" {
		b.WriteString("<details><summary>" + esc(a.Disclose) + "</summary>\n")
	}
	b.WriteString(`<form method="post" action="` + esc(a.Href) + `" data-action="` + esc(a.Name) + `">` + "\n")
	for _, f := range a.Fields {
		if f.Type == "list" {
			b.WriteString(`<input type="hidden" name="_lists" value="` + esc(f.Name) + `">` + "\n")
		}
	}
	// a run of fields in one group goes in a fieldset with the group's legend
	groupOf := map[string]string{}
	for _, g := range a.Groups {
		for _, n := range g.Names {
			groupOf[n] = g.Legend
		}
	}
	open := ""
	for _, f := range a.Fields {
		if f.NoHTML {
			continue
		}
		g := groupOf[f.Name]
		if open != "" && g != open {
			b.WriteString("</fieldset>\n")
		}
		if g != "" && g != open {
			b.WriteString("<fieldset><legend>" + esc(g) + "</legend>\n")
		}
		open = g
		writeField(b, f, a, members)
	}
	if open != "" {
		b.WriteString("</fieldset>\n")
	}
	label := a.Label
	if label == "" {
		label = actionLabels[a.Name]
		if label == "" {
			label = a.Name
		}
	}
	b.WriteString(`<p><button>` + esc(label) + `</button></p>` + "\n</form>\n")
	if a.Disclose != "" {
		b.WriteString("</details>\n")
	}
}

// current gives the current value of a field with options (00 §3): the member of the same name.
func current(members Obj, name string) (map[string]bool, bool) {
	v, ok := members.Get(name)
	if !ok {
		return nil, false
	}
	m := map[string]bool{}
	switch x := v.(type) {
	case string:
		m[x] = true
	case IDs:
		for _, s := range x {
			m[s] = true
		}
	default:
		return nil, false
	}
	return m, true
}

func writeField(b *strings.Builder, f *Field, a *Action, members Obj) {
	label := f.Label
	if label == "" {
		label = labelOf(f.Name)
	}
	name := esc(f.Name)
	reqAttr := ""
	if f.Required {
		reqAttr = " required"
	}
	maxAttr := ""
	if f.Max > 0 && !f.HasOpts {
		maxAttr = ` maxlength="` + strconv.Itoa(f.Max) + `"`
	}
	prefill := ""
	if a.Prefill {
		if v, ok := members.Get(f.Name); ok {
			if s, ok := v.(string); ok {
				prefill = s
			}
		} else if v, ok := members.Get("value"); ok {
			if o, ok := v.(Obj); ok { // an address entry: its parts
				if s, ok := o.Get(f.Name); ok {
					prefill, _ = s.(string)
				}
			}
		}
	}
	switch {
	case f.Type == "list":
		cur, _ := current(members, f.Name)
		b.WriteString("<fieldset><legend>" + esc(label) + "</legend>\n")
		for _, o := range f.Options {
			checked := ""
			if cur[o.Value] {
				checked = " checked"
			}
			b.WriteString(`<label><input type="checkbox" name="` + name + `" value="` + esc(o.Value) + `"` + checked + `> ` +
				esc(o.Label) + `</label>` + "\n")
		}
		b.WriteString("</fieldset>\n")
	case f.HasOpts:
		cur, has := current(members, f.Name)
		b.WriteString(`<p><label>` + esc(label) + ` <select name="` + name + `"` + reqAttr + `>`)
		if !f.Required && !has {
			b.WriteString(`<option value=""></option>`)
		}
		for _, o := range f.Options {
			sel := ""
			if cur[o.Value] {
				sel = " selected"
			}
			b.WriteString(`<option value="` + esc(o.Value) + `"` + sel + `>` + esc(o.Label) + `</option>`)
		}
		b.WriteString("</select></label></p>\n")
	case f.Type == "json":
		b.WriteString(`<p><label>` + esc(label) + ` <textarea name="` + name + `" data-field-type="json"` + reqAttr + maxAttr +
			` rows="6"></textarea></label></p>` + "\n")
	case f.Type == "url":
		b.WriteString(`<p><label>` + esc(label) + ` <input name="` + name + `" type="url"` + reqAttr + maxAttr + `></label></p>` + "\n")
	case f.Type == "integer":
		mx := ""
		if f.Max > 0 {
			mx = ` max="` + strconv.Itoa(f.Max) + `"`
		}
		b.WriteString(`<p><label>` + esc(label) + ` <input name="` + name + `" type="number" min="1"` + reqAttr + mx + `></label></p>` + "\n")
	case f.Type == "boolean":
		checked := ""
		if a.Prefill {
			if v, ok := members.Get(f.Name); ok && v == true {
				checked = " checked"
			}
		}
		b.WriteString(`<p><label><input name="` + name + `" type="checkbox" value="true"` + checked + `> ` + esc(label) + `</label></p>` + "\n")
	case f.Long:
		b.WriteString(`<p><label>` + esc(label) + ` <textarea name="` + name + `"` + reqAttr + maxAttr + `>` + esc(prefill) +
			`</textarea></label></p>` + "\n")
	default:
		typ := ""
		if f.Input != "" {
			typ = ` type="` + f.Input + `"`
		}
		val := ""
		if prefill != "" {
			val = ` value="` + esc(prefill) + `"`
		}
		b.WriteString(`<p><label>` + esc(label) + ` <input name="` + name + `"` + typ + reqAttr + maxAttr + val + `></label></p>` + "\n")
	}
}

// signInPage is the 401 page of the HTML form: a problem, and the form that takes the token.
func signInPage(base string) []byte {
	var b strings.Builder
	b.WriteString("<h1>Sign in</h1>\n")
	writeMembers(&b, Obj{{"status", 401}, {"title", "Unauthorized"}, {"detail", "Sign in to see this page."}})
	b.WriteString(`<form method="post" action="` + esc(base) + `/signin">` + "\n" +
		`<p><label>Token <input name="token" type="password" required autocomplete="current-password"></label></p>` + "\n" +
		`<p><button>Sign in</button></p>` + "\n</form>\n")
	var out strings.Builder
	pageTmpl.Execute(&out, pageData{Title: "Sign in", Style: base + "/style.css", Type: "problem", Body: template.HTML(b.String())})
	return []byte(out.String())
}
