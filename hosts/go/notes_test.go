package main

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http/httptest"
	"strings"
	"testing"
)

// Notes on a connection (12 §7) and their move (12 §8), as hosts/python/tests/test_notes.py.

const reply = "Rk3vT9qLm2Wx8Zc4Np6Hd1"

type noteHost struct {
	t *testing.T
	a *App
}

// noteApp is a host with Alice, her view and one active connection to Bob, and no listener.
func noteApp(t *testing.T) *noteHost {
	st, err := openStore(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { st.Close() })
	a := &App{st: st, base: "https://a.example", origin: "https://a.example", ctx: context.Background(),
		kick: make(chan struct{}, 1), clients: map[string]bool{}}
	for _, name := range []string{"alice", "carol"} {
		st.ensureAccount(name, "tok-"+name, strings.ToUpper(name[:1])+name[1:])
	}
	st.putView("alice", &View{ID: "v1", Name: "Friends"})
	st.putConn(&Conn{Account: "alice", ID: "c1", Secret: secret(), State: "active", Name: "Alice", View: "v1",
		Also: []string{}, Except: []string{}, Peer: "https://b.example/c/" + strings.Repeat("x", 22), Checked: true,
		Theirs: Theirs{Name: "Bob"}, Created: now()})
	return &noteHost{t, a}
}

type answer struct {
	status int
	header map[string][]string
	text   string
	json   map[string]any
}

func (h *noteHost) do(method, acct, url string, body any, html bool) answer {
	h.t.Helper()
	var r *strings.Reader
	ctype := "application/json"
	switch x := body.(type) {
	case nil:
		r = strings.NewReader("")
	case string:
		r, ctype = strings.NewReader(x), "application/x-www-form-urlencoded"
	default:
		b, _ := json.Marshal(x)
		r = strings.NewReader(string(b))
	}
	req := httptest.NewRequest(method, url, r)
	if body != nil {
		req.Header.Set("Content-Type", ctype)
	}
	if acct != "" {
		req.Header.Set("Authorization", "Bearer tok-"+acct)
	}
	if html {
		req.Header.Set("Accept", "text/html")
	} else {
		req.Header.Set("Accept", "application/json")
	}
	w := httptest.NewRecorder()
	h.a.ServeHTTP(w, req)
	out := answer{status: w.Code, header: w.Header(), text: w.Body.String()}
	json.Unmarshal(w.Body.Bytes(), &out.json)
	return out
}

func (h *noteHost) post(url string, body any) answer { return h.do("POST", "alice", url, body, false) }

func (h *noteHost) conn() map[string]any {
	h.t.Helper()
	got := h.do("GET", "alice", "https://a.example/o/alice/connections/c1", nil, false)
	if got.status != 200 {
		h.t.Fatalf("connection: %d %s", got.status, got.text)
	}
	return got.json
}

func href(res map[string]any, path ...string) string {
	var v any = res
	for _, k := range path {
		v = v.(map[string]any)[k]
	}
	return v.(map[string]any)["href"].(string)
}

func actionsOf(res map[string]any) []string {
	out := []string{}
	for k := range res["actions"].(map[string]any) {
		out = append(out, k)
	}
	return out
}

func notesOf(res map[string]any) []map[string]any {
	out := []map[string]any{}
	list, _ := res["notes"].([]any)
	for _, n := range list {
		out = append(out, n.(map[string]any))
	}
	return out
}

func (h *noteHost) jobs() int {
	var n int
	h.a.st.db.QueryRow(`SELECT count(*) FROM jobs`).Scan(&n)
	return n
}

func TestNoteAddUpdateRemove(t *testing.T) {
	h := noteApp(t)
	c := h.conn()
	if _, has := c["notes"]; has || !contains(actionsOf(c), "add-note") {
		t.Fatalf("a connection with no notes: %v %v", c["notes"], actionsOf(c))
	}
	side := href(c, "links", "side")
	before := h.do("GET", "", side, nil, false)
	jobs := h.jobs()

	add := href(c, "actions", "add-note")
	r := h.post(add, map[string]any{"property": "email", "value": "bob@home.example", "from": reply})
	if r.status != 201 {
		t.Fatalf("add-note: %d %s", r.status, r.text)
	}
	n1 := r.json
	if r.header["Location"][0] != href(n1, "links", "self") || n1["from"] != reply || n1["type"] != "owner-note" {
		t.Errorf("the note: %v", n1)
	}
	if _, has := n1["at"]; !has {
		t.Error("a note has at")
	}
	keys := []string{}
	for _, k := range h.a.noteRes(h.a.st.conn("alice", "c1"), h.a.st.conn("alice", "c1").Notes[0]).Obj() {
		keys = append(keys, k.K)
	}
	if strings.Join(keys, " ") != "type id property value from at links actions" {
		t.Errorf("members in the order %v", keys)
	}
	r = h.post(add, map[string]any{"property": "adr", "street-address": "4 Elm Street", "label": "flat"})
	n2 := r.json
	if r.status != 201 || fmt.Sprint(n2["value"]) != "map[street-address:4 Elm Street]" || n2["from"] != nil {
		t.Fatalf("an address note: %d %s", r.status, r.text)
	}
	c = h.conn()
	notes := notesOf(c)
	if len(notes) != 2 || notes[0]["id"] != n1["id"] || notes[1]["id"] != n2["id"] {
		t.Fatalf("notes %v", notes)
	}
	page := h.do("GET", "alice", href(n1, "links", "self"), nil, true)
	if page.status != 200 || !strings.Contains(page.text, `data-type="owner-note"`) || !strings.Contains(page.text, reply) {
		t.Errorf("the note's page: %d", page.status)
	}
	html := h.do("GET", "alice", "https://a.example/o/alice/connections/c1", nil, true).text
	if !strings.Contains(html, `<li data-member="notes" data-type="owner-note">`) || !strings.Contains(html, `data-action="add-note"`) {
		t.Error("the connection's page does not hold the notes and add-note")
	}

	// Nothing the peer reads changed, and nothing was queued for Bob's host.
	after := h.do("GET", "", side, nil, false)
	if after.header["Etag"][0] != before.header["Etag"][0] || after.text != before.text {
		t.Error("a note changed the side")
	}
	if strings.Contains(after.text, "Elm") || strings.Contains(after.text, "home.example") {
		t.Error("the side shows a note")
	}
	if h.jobs() != jobs {
		t.Error("a note queued a job")
	}
	list := h.do("GET", "alice", "https://a.example/o/alice/connections", nil, false)
	if strings.Contains(list.text, `"notes"`) {
		t.Error("the list carries notes")
	}

	r = h.post(href(n1, "actions", "update"), map[string]any{"label": "home"})
	if r.status != 200 || r.json["label"] != "home" || r.json["value"] != "bob@home.example" || r.json["from"] != reply {
		t.Errorf("update: %d %s", r.status, r.text)
	}
	if r = h.post(href(n1, "actions", "update"), map[string]any{"value": ""}); r.status != 422 {
		t.Errorf("an empty value: %d", r.status)
	}
	r = h.post(href(n2, "actions", "update"), map[string]any{"street-address": "", "locality": "Springfield"})
	if r.status != 200 || fmt.Sprint(r.json["value"]) != "map[locality:Springfield]" {
		t.Errorf("update an address: %d %s", r.status, r.text)
	}
	if r = h.post(href(n2, "actions", "update"), map[string]any{"label": ""}); r.json["label"] != nil {
		t.Errorf("an empty label stays: %s", r.text)
	}

	if r = h.post(href(n1, "actions", "remove"), nil); r.status != 204 {
		t.Errorf("remove: %d", r.status)
	}
	notes = notesOf(h.conn())
	if len(notes) != 1 || notes[0]["id"] != n2["id"] {
		t.Errorf("after remove: %v", notes)
	}
	if r = h.do("GET", "alice", href(n1, "links", "self"), nil, false); r.status != 404 {
		t.Errorf("a removed note: %d", r.status)
	}
	r = h.post(add, map[string]any{"property": "note", "value": "x"})
	if r.json["id"] == n1["id"] || r.json["id"] == n2["id"] {
		t.Error("an id was used again")
	}
}

func TestNoteHTMLForms(t *testing.T) {
	h := noteApp(t)
	c := h.conn()
	url := href(c, "links", "self")
	r := h.do("POST", "alice", href(c, "actions", "add-note"), "property=tel&value=%2B15555550199", true)
	if r.status != 303 || r.header["Location"][0] != url {
		t.Fatalf("add-note from a form: %d %v", r.status, r.header["Location"])
	}
	note := notesOf(h.conn())[0]
	r = h.do("POST", "alice", href(note, "actions", "remove"), "", true)
	if r.status != 303 || r.header["Location"][0] != url {
		t.Errorf("remove from a form: %d %v", r.status, r.header["Location"])
	}
}

func TestNoteChecksAndLimit(t *testing.T) {
	h := noteApp(t)
	add := href(h.conn(), "actions", "add-note")
	for _, bad := range []map[string]any{
		{"property": "email", "value": "nope"},
		{"property": "Bad", "value": "x"},
		{"property": "adr"},
		{"property": "note", "value": "x", "from": "short"},
		{"property": "note", "value": "x", "from": "has spaces in it, twenty-two"},
		{"property": "note", "value": strings.Repeat("x", 1025)},
	} {
		if r := h.post(add, bad); r.status != 422 {
			t.Errorf("%v: %d", bad, r.status)
		}
	}
	for i := 0; i < 100; i++ {
		if r := h.post(add, map[string]any{"property": "note", "value": fmt.Sprintf("n%d", i)}); r.status != 201 {
			t.Fatalf("note %d: %d %s", i+1, r.status, r.text)
		}
	}
	if r := h.post(add, map[string]any{"property": "note", "value": "one too many"}); r.status != 409 {
		t.Errorf("the 101st: %d", r.status)
	}
	if n := len(notesOf(h.conn())); n != 100 {
		t.Errorf("%d notes", n)
	}
}

func TestNoteEndedAndForwarded(t *testing.T) {
	h := noteApp(t)
	c := h.conn()
	h.post(href(c, "actions", "add-note"), map[string]any{"property": "note", "value": "keep"})
	ended := h.post(href(c, "actions", "end"), nil).json
	got := actionsOf(ended)
	if strings.Join(sorted(got), " ") != "add-note remove rename" {
		t.Errorf("ended shows %v", got)
	}
	if len(notesOf(ended)[0]["actions"].(map[string]any)) != 2 {
		t.Error("an ended connection's notes keep their actions")
	}
	if r := h.post(href(ended, "actions", "add-note"), map[string]any{"property": "note", "value": "after"}); r.status != 201 {
		t.Errorf("add-note when ended: %d", r.status)
	}

	h2 := noteApp(t)
	c = h2.conn()
	h2.post(href(c, "actions", "add-note"), map[string]any{"property": "note", "value": "kept"})
	fwd := h2.post(href(c, "actions", "forward"), map[string]any{"side": "https://elsewhere.example/c/x"}).json
	if strings.Join(sorted(actionsOf(fwd)), " ") != "remove rename" {
		t.Errorf("forwarded shows %v", actionsOf(fwd))
	}
	note := notesOf(fwd)[0]
	if len(note["actions"].(map[string]any)) != 0 {
		t.Error("a forwarded connection's notes show actions")
	}
	if r := h2.post(href(c, "actions", "add-note"), map[string]any{"property": "note", "value": "no"}); r.status != 409 {
		t.Errorf("add-note when forwarded: %d", r.status)
	}
	self := href(note, "links", "self")
	if r := h2.post(self+"/remove", nil); r.status != 409 {
		t.Errorf("remove when forwarded: %d", r.status)
	}
	if r := h2.post(self+"/update", map[string]any{"label": "x"}); r.status != 409 {
		t.Errorf("update when forwarded: %d", r.status)
	}
}

func TestNoteExportImport(t *testing.T) {
	h := noteApp(t)
	add := href(h.conn(), "actions", "add-note")
	h.post(add, map[string]any{"property": "email", "value": "bob@home.example", "from": reply})
	h.post(add, map[string]any{"property": "adr", "street-address": "4 Elm Street", "label": "flat"})
	r := h.post("https://a.example/o/alice/export", nil)
	if r.status != 200 {
		t.Fatalf("export: %d %s", r.status, r.text)
	}
	data := r.json
	conn := data["connections"].([]any)[0].(map[string]any)
	notes := conn["notes"].([]any)
	if len(notes) != 2 || notes[0].(map[string]any)["from"] != reply || notes[1].(map[string]any)["property"] != "adr" {
		t.Fatalf("exported notes %v", notes)
	}
	for _, n := range notes {
		if _, has := n.(map[string]any)["links"]; has {
			t.Error("an exported note carries links")
		}
	}

	r = h.do("POST", "carol", "https://a.example/o/carol/import", map[string]any{"data": data}, false)
	if r.status != 200 {
		t.Fatalf("import: %d %s", r.status, r.text)
	}
	cs := h.a.st.conns("carol")
	if len(cs) != 1 {
		t.Fatalf("%d connections", len(cs))
	}
	moved := h.do("GET", "carol", "https://a.example/o/carol/connections/"+cs[0].ID, nil, false).json
	kept := []any{}
	for _, n := range notesOf(moved) {
		delete(n, "type")
		delete(n, "links")
		delete(n, "actions")
		kept = append(kept, n)
	}
	if a, b := fmt.Sprint(kept), fmt.Sprint(notes); a != b {
		t.Errorf("imported notes\n%s\nwant\n%s", a, b)
	}

	// A note that fails add-note's checks, and too many, are 422; checked before anything is kept.
	bad := func(ns []any) int {
		c := map[string]any{}
		for k, v := range conn {
			c[k] = v
		}
		c["notes"] = ns
		d := map[string]any{}
		for k, v := range data {
			d[k] = v
		}
		d["connections"] = []any{c}
		h.a.st.ensureAccount("dave", "tok-dave", "Dave")
		return h.do("POST", "dave", "https://a.example/o/dave/import", map[string]any{"data": d}, false).status
	}
	first := notes[0].(map[string]any)
	with := func(k string, v any) map[string]any {
		n := map[string]any{}
		for kk, vv := range first {
			n[kk] = vv
		}
		n[k] = v
		return n
	}
	many := []any{}
	for i := 0; i < 101; i++ {
		many = append(many, with("id", fmt.Sprintf("x%d", i)))
	}
	for name, ns := range map[string][]any{
		"bad value":   {with("value", "no at sign")},
		"too many":    many,
		"same id":     {first, first},
		"bad from":    {with("from", "short")},
		"bad at":      {with("at", "yesterday")},
		"empty label": {with("label", "")},
		"adr string":  {with("property", "adr")},
	} {
		if s := bad(ns); s != 422 {
			t.Errorf("%s: %d", name, s)
		}
	}
	if len(h.a.st.allConns("dave")) != 0 {
		t.Error("a refused import kept a connection")
	}
}

func TestNoteStoreOld(t *testing.T) {
	var c Conn
	if err := json.Unmarshal([]byte(`{"state":"active","name":"A","view":"v1","theirs":{"name":"B"}}`), &c); err != nil || c.Notes != nil {
		t.Fatalf("a connection stored before notes: %v %v", err, c.Notes)
	}
	b, _ := json.Marshal(&c)
	if strings.Contains(string(b), "notes") {
		t.Error("no notes are stored as none")
	}
}

func sorted(s []string) []string {
	out := append([]string{}, s...)
	for i := range out {
		for j := i + 1; j < len(out); j++ {
			if out[j] < out[i] {
				out[i], out[j] = out[j], out[i]
			}
		}
	}
	return out
}
