package main

import (
	"bytes"
	"crypto/ecdh"
	"crypto/rand"
	"crypto/sha256"
	"database/sql"
	"encoding/hex"
	"encoding/json"
	"net"
	"net/http"
	"slices"
	"strconv"
	"strings"
	"time"
)

// Level 3 with a store: policy, the inbox of my side, the conversation, notices, push, digests,
// the contact form and its requests (30, 31, 32; 12 §5, §7, §12 to §16).

const (
	deliveryGiveUp = 7 * 86400 // 30 §8
	signalGiveUp   = 60        // 40 §6
	firstGap       = 5
	mostGap        = 3600
	mostPushes     = 20
	mostRequests   = 500
	notesPerHour   = 3 // 31 §6: from one client address
	notesPerDay    = 50
)

var postMembers = []string{"id", "kind", "urgency", "sealed", "file", "text", "fields", "retracts"}

var sendLabels = map[string]string{"id": "Id", "kind": "Kind", "urgency": "Urgency", "sealed": "Sealed",
	"file": "File", "text": "Text", "fields": "Fields", "retracts": "Retracts"}

// ---------------------------------------------------------------------------------------------
// Policy (30 §2.1)

func (a *App) viewPolicy(acct, view string) Policy {
	var s string
	if a.st.db.QueryRow(`SELECT policy FROM view_policies WHERE account = ? AND id = ?`, acct, view).Scan(&s) == nil {
		var p Policy
		if json.Unmarshal([]byte(s), &p) == nil {
			return cleanPolicy(&p)
		}
	}
	return cleanPolicy(nil)
}

func (a *App) putViewPolicy(acct, view string, p Policy) {
	b, _ := json.Marshal(p)
	a.st.exec(`INSERT OR REPLACE INTO view_policies (account, id, policy) VALUES (?, ?, ?)`, acct, view, string(b))
}

// policyOf is the policy in force for a connection: its own, else its view's.
func (a *App) policyOf(c *Conn) Policy {
	if c.Policy != nil {
		return cleanPolicy(c.Policy)
	}
	return a.viewPolicy(c.Account, c.View)
}

func policyMembers(o *Obj, p Policy) {
	o.Put("may-send", p.MaySend)
	o.Put("kinds", IDs(p.Kinds))
	o.Put("urgency", p.Urgency)
}

// readPolicy reads the fields of a policy action. useView is true when use-view was sent true.
func readPolicy(f *Fields, withUseView bool) (got map[string]any, useView bool) {
	got = map[string]any{}
	if withUseView {
		useView, _ = f.Bool("use-view")
	}
	if v, ok := f.Bool("may-send"); ok {
		got["may-send"] = v
	}
	if v, ok := f.List("kinds"); ok {
		got["kinds"] = v
	}
	if v, ok := f.Text("urgency", 0, false); ok && v != "" {
		got["urgency"] = v
	}
	return got, useView
}

// readPolicyAction reads a policy action's body against the policy in force. It answers the
// request itself and gives ok false when the body is wrong.
func readPolicyAction(q *Q, cur Policy, withUseView bool) (p Policy, useView, ok bool) {
	f, ok := q.body(maxBody, false)
	if !ok {
		return p, false, false
	}
	got, useView := readPolicy(f, withUseView)
	if errs := f.Errs(); len(errs) > 0 {
		q.invalid(errs)
		return p, false, false
	}
	if useView {
		return p, true, true
	}
	p, bad := policyChange(cur, got)
	if bad != "" {
		q.invalidField(bad, "Not among the options.")
		return p, false, false
	}
	return p, false, true
}

// keyed is 30 §2: the owner has a key set and the host holds one from the peer.
func (a *App) keyed(c *Conn) bool {
	return a.st.ownerKeys(c.Account) != nil && c.heldKeys() != nil
}

func (a *App) inboxShown(c *Conn) bool {
	return c.State == "active" && !c.OneSided && c.Forward == "" && a.policyOf(c).MaySend
}

func devicesOf(ks *KeySet) map[string]bool {
	out := map[string]bool{}
	if ks == nil {
		return out
	}
	list, _ := ks.Payload["devices"].([]any)
	for _, d := range list {
		if m, ok := d.(map[string]any); ok {
			if kid, ok := m["kid"].(string); ok {
				out[kid] = true
			}
		}
	}
	return out
}

// ---------------------------------------------------------------------------------------------
// Fields declared by another host, and reading a body against declared fields

// fieldsFromRaw gives the fields of a held inbox's send, in the order they came. Each keeps its
// declaration as it came for the JSON form.
func fieldsFromRaw(raw json.RawMessage) []*Field {
	dec := json.NewDecoder(bytes.NewReader(raw))
	if t, err := dec.Token(); err != nil || t != json.Delim('{') {
		return nil
	}
	var out []*Field
	for dec.More() {
		t, err := dec.Token()
		if err != nil {
			return out
		}
		name, _ := t.(string)
		var r json.RawMessage
		if dec.Decode(&r) != nil {
			return out
		}
		var d struct {
			Type     string `json:"type"`
			Required bool   `json:"required"`
			Max      int    `json:"max"`
			Options  *[]Opt `json:"options"`
		}
		json.Unmarshal(r, &d)
		label := sendLabels[name]
		if label == "" {
			label = name
		}
		f := &Field{Name: name, Type: d.Type, Required: d.Required, Max: d.Max, Label: label, Raw: r}
		if d.Options != nil {
			f.Options, f.HasOpts = *d.Options, true
			if f.Options == nil {
				f.Options = []Opt{}
			}
		}
		if name == "text" && d.Type == "text" {
			f.Long = true
		}
		out = append(out, f)
	}
	return out
}

// readDeclared reads a body against declared fields (00 §5). Values left out or empty are not
// in the result; lists are []any of strings, as a JSON body gives them.
func readDeclared(f *Fields, fields []*Field) map[string]any {
	got := map[string]any{}
	inOpts := func(d *Field, v string) bool {
		for _, o := range d.Options {
			if o.Value == v {
				return true
			}
		}
		return false
	}
	for _, d := range fields {
		switch d.Type {
		case "list":
			v, ok := f.List(d.Name)
			if !ok || len(v) == 0 {
				continue
			}
			list := make([]any, 0, len(v))
			bad := false
			for _, s := range v {
				if d.HasOpts && !inOpts(d, s) {
					bad = true
				}
				list = append(list, s)
			}
			if bad {
				f.fail(d.Name, "Not among the options.")
				continue
			}
			got[d.Name] = list
		case "boolean":
			if v, ok := f.Bool(d.Name); ok {
				got[d.Name] = v
			}
		case "integer":
			if v, ok := f.Int(d.Name); ok {
				got[d.Name] = float64(v)
			}
		case "json":
			v, ok := f.JSON(d.Name, d.Max)
			if ok {
				got[d.Name] = v
			} else if d.Required && !f.has(d.Name) {
				f.fail(d.Name, "Required.")
			}
		default:
			max := d.Max
			if d.HasOpts {
				max = 0
			}
			s, ok := f.Text(d.Name, max, d.Required)
			if !ok || s == "" || f.has(d.Name) {
				continue
			}
			if d.HasOpts && !inOpts(d, s) {
				f.fail(d.Name, "Not among the options.")
				continue
			}
			got[d.Name] = s
		}
	}
	return got
}

// postOf is the post a body carries: the members of a JSON body as sent, or a form read by the
// fields of the send it answers.
func postOf(f *Fields, fields []*Field) map[string]any {
	if !f.b.form {
		post := map[string]any{}
		for _, k := range postMembers {
			if v, ok := f.b.vals[k]; ok {
				post[k] = v
			}
		}
		return post
	}
	return readDeclared(f, fields)
}

// refuse answers a refusal of checkPost.
func (q *Q) refuse(r *Refusal) {
	if r.Status == 422 {
		q.invalidField(r.Field, r.Why)
		return
	}
	q.problem(r.Status, r.Why)
}

// ---------------------------------------------------------------------------------------------
// Messages as stored

type Message struct {
	Account, Conn                       string
	Seq                                 int64
	ID, Direction, Kind, Urgency        string
	At                                  int64
	Body                                map[string]any
	File                                any
	Delivery, Reason                    string
}

const messageCols = `account, conn, seq, id, direction, kind, urgency, at, body, file, delivery, reason`

func scanMessage(sc interface{ Scan(...any) error }) *Message {
	m := &Message{}
	var body string
	var file, delivery, reason sql.NullString
	if sc.Scan(&m.Account, &m.Conn, &m.Seq, &m.ID, &m.Direction, &m.Kind, &m.Urgency, &m.At, &body, &file,
		&delivery, &reason) != nil {
		return nil
	}
	json.Unmarshal([]byte(body), &m.Body)
	if m.Body == nil {
		m.Body = map[string]any{}
	}
	if file.Valid {
		json.Unmarshal([]byte(file.String), &m.File)
	}
	m.Delivery, m.Reason = delivery.String, reason.String
	return m
}

func (a *App) messagesWhere(where string, args ...any) []*Message {
	rows, err := a.st.db.Query(`SELECT `+messageCols+` FROM messages WHERE `+where, args...)
	if err != nil {
		panic(err)
	}
	defer rows.Close()
	var out []*Message
	for rows.Next() {
		if m := scanMessage(rows); m != nil {
			out = append(out, m)
		}
	}
	return out
}

func (a *App) message(c *Conn, id string) *Message {
	return scanMessage(a.st.db.QueryRow(`SELECT `+messageCols+` FROM messages WHERE account = ? AND conn = ? AND id = ?`,
		c.Account, c.ID, id))
}

func (a *App) hasMessage(c *Conn, cmp string, seq int64) bool {
	var n int
	a.st.db.QueryRow(`SELECT count(*) FROM messages WHERE account = ? AND conn = ? AND seq `+cmp+` ?`, c.Account, c.ID, seq).Scan(&n)
	return n > 0
}

func (a *App) storeMessage(c *Conn, post map[string]any, direction string) *Message {
	var seq int64
	a.st.db.QueryRow(`SELECT COALESCE(MAX(seq), 0) + 1 FROM messages WHERE account = ? AND conn = ?`, c.Account, c.ID).Scan(&seq)
	body := map[string]any{}
	for k, v := range post {
		if k != "file" {
			body[k] = v
		}
	}
	m := &Message{Account: c.Account, Conn: c.ID, Seq: seq, Direction: direction, Body: body, At: now()}
	m.ID, _ = post["id"].(string)
	m.Kind, _ = post["kind"].(string)
	m.Urgency, _ = post["urgency"].(string)
	var file, delivery any
	if f, ok := post["file"]; ok {
		m.File = f
		b, _ := json.Marshal(f)
		file = string(b)
	}
	if direction == "out" {
		m.Delivery = "sent"
		delivery = "sent"
	}
	b, _ := json.Marshal(body)
	a.st.exec(`INSERT INTO messages (`+messageCols+`) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)`,
		m.Account, m.Conn, m.Seq, m.ID, m.Direction, m.Kind, m.Urgency, m.At, string(b), file, delivery)
	return m
}

func fullBody(m *Message) map[string]any {
	out := map[string]any{}
	for k, v := range m.Body {
		out[k] = v
	}
	if m.File != nil {
		out["file"] = m.File
	}
	return out
}

// ---------------------------------------------------------------------------------------------
// The inbox of my side (30 §3, §5)

func (a *App) inboxRes(c *Conn) *Res {
	url := a.sideURL(c.Secret) + "/inbox"
	r := &Res{Type: "inbox", Title: "Send a message"}
	r.Links = []Link{{"self", url, ""}, {"connection", a.sideURL(c.Secret), "Their side"}}
	r.Actions = []*Action{{Name: "send", Href: url, Fields: sendFields(a.policyOf(c), a.keyed(c))}}
	return r
}

// inboxPath is the inbox, in the order of 20 §9.3. Locked; 404 and 410 came before.
func (a *App) inboxPath(q *Q, c *Conn) {
	sec := c.Secret
	self := a.sideURL(sec)
	url := self + "/inbox"
	if !a.inboxShown(c) {
		q.problem(404, "No such resource.")
		return
	}
	if q.r.Method == http.MethodGet || q.r.Method == http.MethodHead {
		q.w.Header().Set("Cache-Control", "private, max-age=3600")
		q.salt = a.level2(c.Account).marker(c.View)
		q.sign = a.responseSigner(c.Account, url)
		q.show(a.inboxRes(c))
		return
	}
	if !q.methods("GET", "HEAD", "POST") {
		return
	}
	raw, ok := q.readRaw(inboxCap)
	if !ok {
		return
	}
	if a.keyed(c) {
		if why := a.checkSigned(c, http.MethodPost, url, q.r.Header, raw, ""); why != "" {
			q.problemWith(401, "Sign this request with your host key ("+why+").", problemOpts{signature: true})
			return
		}
		if c = a.st.connBySecret(sec); c == nil || c.ended() || c.Forward != "" {
			q.problem(410, "This connection has ended.")
			return
		}
		if !a.inboxShown(c) {
			q.problem(404, "No such resource.")
			return
		}
	}
	f, ok := q.parse(raw)
	if !ok {
		return
	}
	post := postOf(f, sendFields(a.policyOf(c), a.keyed(c)))
	if errs := f.Errs(); len(errs) > 0 {
		q.invalid(errs)
		return
	}
	p := a.policyOf(c)
	if r := checkPost(InboxPolicy{Kinds: p.Kinds, Urgency: p.Urgency, Keyed: a.keyed(c)}, post, devicesOf(a.st.ownerKeys(c.Account))); r != nil {
		q.refuse(r)
		return
	}
	if held := a.message(c, post["id"].(string)); held != nil {
		if held.Direction != "in" || !sameBody(fullBody(held), post) {
			q.problem(409, "A message with this id is already held, with another body.")
			return
		}
	} else {
		a.messageCame(c, a.storeMessage(c, post, "in"))
	}
	if q.form != JSON {
		q.see(self)
		return
	}
	q.w.WriteHeader(202)
}

// ---------------------------------------------------------------------------------------------
// The peer's inbox, as held (30 §3)

// fetchInbox reads their inbox after a 200 of their side; href is its link there, or "". Unlocked.
func (a *App) fetchInbox(acct, id, href string) {
	a.mu.Lock()
	c := a.st.connAny(acct, id)
	if c == nil {
		a.mu.Unlock()
		return
	}
	if href == "" {
		if c.Inbox != nil {
			c.Inbox = nil
			a.st.putConn(c)
		}
		a.mu.Unlock()
		return
	}
	etag := ""
	if c.Inbox != nil && c.Inbox.URL == href {
		etag = c.Inbox.ETag
	}
	sign := a.signer(acct)
	a.mu.Unlock()
	ans, err := a.f.Signed(a.ctx, sign, http.MethodGet, href, nil, etag)
	if err != nil || ans.Status == 304 {
		return // keep what was held
	}
	a.mu.Lock()
	defer a.mu.Unlock()
	if c = a.st.connAny(acct, id); c == nil {
		return
	}
	if ans.Status == 404 || ans.Status == 410 {
		if c.Inbox != nil {
			c.Inbox = nil
			a.st.putConn(c)
		}
		return
	}
	if ans.Status != 200 {
		return
	}
	var m struct {
		Type    string `json:"type"`
		Actions struct {
			Send *struct {
				Href   string          `json:"href"`
				Fields json.RawMessage `json:"fields"`
			} `json:"send"`
		} `json:"actions"`
	}
	if json.Unmarshal(ans.Body, &m) != nil || m.Type != "inbox" || m.Actions.Send == nil || m.Actions.Send.Href == "" {
		return
	}
	var fields map[string]any
	if json.Unmarshal(m.Actions.Send.Fields, &fields) != nil || fields == nil {
		return
	}
	held := c.heldKeys()
	if held != nil && held.Lists(mayCard, now()) && !checkResponse(ans.Header, 200, ans.Body, ans.FinalURL, held, now()) {
		return // 30 §3: an unsigned inbox is a failed fetch
	}
	if checkURL(m.Actions.Send.Href, a.dev, false) != nil {
		return
	}
	c.Inbox = &PeerInbox{URL: href, Href: m.Actions.Send.Href, ETag: ans.Header.Get("ETag"), Fields: m.Actions.Send.Fields}
	a.st.putConn(c)
}

// inboxAgain reads their inbox after a 304 of their side: its fields follow whether their host
// holds my key set, which their side does not show (30 §3). Unlocked.
func (a *App) inboxAgain(acct, id string) {
	a.mu.Lock()
	c := a.st.connAny(acct, id)
	href := ""
	if c != nil && c.Inbox != nil {
		href = c.Inbox.URL
	}
	a.mu.Unlock()
	if href != "" {
		a.fetchInbox(acct, id, href)
	}
}

// refetchPeer reads their side again, and with it their keys and inbox. Unlocked.
func (a *App) refetchPeer(acct, id string) {
	a.mu.Lock()
	c := a.st.connAny(acct, id)
	if c == nil || c.Peer == "" {
		a.mu.Unlock()
		return
	}
	sign, peer := a.signer(acct), c.Peer
	a.mu.Unlock()
	a.learnHref(sign, acct, id, peer, "changed")
}

// ---------------------------------------------------------------------------------------------
// The conversation (12 §12)

func (a *App) messagesURL(c *Conn) string {
	return a.ownerURL(c.Account) + "/connections/" + c.ID + "/messages"
}

func (a *App) messageRes(c *Conn, m *Message) *Res {
	self := a.messagesURL(c) + "/" + m.ID
	r := &Res{Type: "owner-message", Title: "Message " + strconv.FormatInt(m.Seq, 10)}
	r.Members.Put("id", m.ID)
	r.Members.Put("seq", int(m.Seq))
	r.Members.Put("direction", m.Direction)
	r.Members.Put("kind", m.Kind)
	r.Members.Put("urgency", m.Urgency)
	r.Members.Put("at", rfc(m.At))
	if m.Direction == "out" {
		r.Members.Put("delivery", m.Delivery)
		if m.Delivery == "failed" {
			r.Members.Put("reason", m.Reason)
		}
	}
	for _, name := range []string{"sealed", "text", "fields", "retracts"} {
		v, ok := m.Body[name]
		if !ok {
			continue
		}
		if list, isList := v.([]any); isList && name == "fields" {
			ids := IDs{}
			for _, x := range list {
				s, _ := x.(string)
				ids = append(ids, s)
			}
			r.Members.Put(name, ids)
			continue
		}
		r.Members.Put(name, v)
	}
	r.Links = []Link{{"self", self, ""}, {"connection", a.ownerURL(c.Account) + "/connections/" + c.ID, "Contact"}}
	if m.File != nil {
		r.Links = append(r.Links, Link{"file", self + "/file", "File"})
	}
	return r
}

// sendFieldsOf are the fields of `send`, the held inbox's, or nil when send is not shown.
func (a *App) sendFieldsOf(c *Conn) []*Field {
	if c.Inbox == nil || c.State != "active" || c.OneSided || c.Forward != "" || c.Peer == "" {
		return nil
	}
	return fieldsFromRaw(c.Inbox.Fields)
}

func (a *App) messagesRes(c *Conn, before, after int64, hasBefore, hasAfter bool) *Res {
	url := a.messagesURL(c)
	var rows []*Message
	query := ""
	if hasAfter {
		rows = a.messagesWhere(`account = ? AND conn = ? AND seq > ? ORDER BY seq LIMIT ?`, c.Account, c.ID, after, pageSize)
		query = "?after=" + strconv.FormatInt(after, 10)
	} else {
		if hasBefore {
			rows = a.messagesWhere(`account = ? AND conn = ? AND seq < ? ORDER BY seq DESC LIMIT ?`, c.Account, c.ID, before, pageSize)
			query = "?before=" + strconv.FormatInt(before, 10)
		} else {
			rows = a.messagesWhere(`account = ? AND conn = ? ORDER BY seq DESC LIMIT ?`, c.Account, c.ID, pageSize)
		}
		slices.Reverse(rows)
	}
	r := &Res{Type: "owner-messages", Title: "Messages"}
	items := []*Res{}
	for _, m := range rows {
		items = append(items, a.messageRes(c, m))
	}
	r.Members.Put("messages", items)
	r.Links = []Link{{"self", url + query, ""}, {"connection", a.ownerURL(c.Account) + "/connections/" + c.ID, "Contact"}}
	newest := true
	if len(rows) > 0 {
		first, last := rows[0].Seq, rows[len(rows)-1].Seq
		if a.hasMessage(c, "<", first) {
			r.Links = append(r.Links, Link{"earlier", url + "?before=" + strconv.FormatInt(first, 10), "Earlier"})
		}
		if a.hasMessage(c, ">", last) {
			r.Links = append(r.Links, Link{"later", url + "?after=" + strconv.FormatInt(last, 10), "Later"})
			newest = false
		}
	} else if hasBefore || hasAfter {
		newest = hasAfter && !a.hasMessage(c, ">", after)
	}
	if fields := a.sendFieldsOf(c); newest && fields != nil {
		r.Actions = []*Action{{Name: "send", Href: url + "/send", Fields: fields}}
	}
	return r
}

// messagesPath is under /o/<account>/connections/<id>/messages. Locked.
func (a *App) messagesPath(q *Q, c *Conn, rest []string) {
	if c.OneSided {
		q.problem(404, "A one-sided connection has no conversation.")
		return
	}
	url := a.messagesURL(c)
	if len(rest) == 0 {
		if !q.get() {
			return
		}
		qs := q.r.URL.Query()
		var before, after int64
		var err error
		_, hasBefore := qs["before"]
		_, hasAfter := qs["after"]
		if hasBefore {
			if before, err = strconv.ParseInt(qs.Get("before"), 10, 64); err != nil {
				q.problem(404, "No such page.")
				return
			}
		}
		if hasAfter {
			if after, err = strconv.ParseInt(qs.Get("after"), 10, 64); err != nil {
				q.problem(404, "No such page.")
				return
			}
		}
		q.show(a.messagesRes(c, before, after, hasBefore, hasAfter))
		return
	}
	if len(rest) == 1 && rest[0] == "send" {
		if !q.post() {
			return
		}
		f, ok := q.body(inboxCap, false)
		if !ok {
			return
		}
		fields := a.sendFieldsOf(c)
		if fields == nil {
			q.problem(409, "Their host takes no messages from you now.")
			return
		}
		post := postOf(f, fields)
		if errs := f.Errs(); len(errs) > 0 {
			q.invalid(errs)
			return
		}
		var held map[string]any
		json.Unmarshal(c.Inbox.Fields, &held)
		if r := checkPost(policyOfFields(held), post, devicesOf(c.heldKeys())); r != nil {
			q.refuse(r)
			return
		}
		if m := a.message(c, post["id"].(string)); m != nil {
			if m.Direction == "out" && sameBody(fullBody(m), post) {
				q.changed(a.messageRes(c, m), url)
				return
			}
			q.problem(409, "A message with this id is already held, with another body.")
			return
		}
		m := a.storeMessage(c, post, "out")
		a.notice(c.Account, a.messageNotice(c, m, "hold"))
		lane := laneOf(m.Kind)
		if !a.st.hasJob(lane, c.Account, c.ID) {
			a.addJob(&Job{Kind: lane, Account: c.Account, Conn: c.ID, Due: now()})
		}
		q.created(a.messageRes(c, m), url)
		return
	}
	m := a.message(c, rest[0])
	if m == nil || len(rest) > 2 || (len(rest) == 2 && (rest[1] != "file" || m.File == nil)) {
		q.problem(404, "No such message.")
		return
	}
	if !q.get() {
		return
	}
	if len(rest) == 1 {
		q.show(a.messageRes(c, m))
		return
	}
	b, _ := json.Marshal(m.File)
	q.raw(200, b, "application/json")
}

func (a *App) setDelivery(c *Conn, m *Message, delivery, reason string) {
	var r any
	if reason != "" {
		r = reason
	}
	a.st.exec(`UPDATE messages SET delivery = ?, reason = ? WHERE account = ? AND conn = ? AND seq = ?`,
		delivery, r, m.Account, m.Conn, m.Seq)
	m.Delivery, m.Reason = delivery, reason
	a.notice(c.Account, a.messageNotice(c, m, "hold"))
}

// endMessages is 30 §8: when the connection ends, every message still sent is failed, 410.
func (a *App) endMessages(c *Conn) {
	for _, m := range a.messagesWhere(`account = ? AND conn = ? AND direction = 'out' AND delivery = 'sent' ORDER BY seq`, c.Account, c.ID) {
		a.setDelivery(c, m, "failed", "410")
	}
	a.st.deleteJobs("deliver", c.Account, c.ID)
	a.st.deleteJobs("deliver-signal", c.Account, c.ID)
}

func (a *App) forgetMessages(c *Conn) {
	a.st.exec(`DELETE FROM messages WHERE account = ? AND conn = ?`, c.Account, c.ID)
}

// laneOf is the delivery lane of a kind, and the kind of its job (decision 221): signals go in
// their own lane, so that a call never waits behind a text in backoff, nor a text behind a call.
func laneOf(kind string) string {
	if kind == "signal" {
		return "deliver-signal"
	}
	return "deliver"
}

// jobDeliver is 30 §8 and 40 §6: it posts each message of its lane still sent, in seq order,
// one at a time. One job per lane per connection; it is rescheduled after a failure that may
// pass, never past the give-up time of the message it waits on, and dropped when none is left.
// The job's tries are those of the first message of the lane: a later one is not tried before it.
func (a *App) jobDeliver(j *Job) {
	which, giveUp := `kind != 'signal'`, int64(deliveryGiveUp)
	if j.Kind == "deliver-signal" {
		which, giveUp = `kind = 'signal'`, signalGiveUp
	}
	attempt := j.Tries
	for {
		a.mu.Lock()
		c := a.st.connAny(j.Account, j.Conn)
		if c == nil {
			a.st.deleteJob(j.ID)
			a.mu.Unlock()
			return
		}
		if c.ended() {
			a.endMessages(c)
			a.mu.Unlock()
			return
		}
		ms := a.messagesWhere(`account = ? AND conn = ? AND direction = 'out' AND delivery = 'sent' AND `+which+` ORDER BY seq LIMIT 1`, c.Account, c.ID)
		if len(ms) == 0 {
			a.st.deleteJob(j.ID)
			a.mu.Unlock()
			return
		}
		m := ms[0]
		if now()-m.At >= giveUp {
			a.setDelivery(c, m, "failed", "timeout")
			attempt = 0
			a.mu.Unlock()
			continue
		}
		a.mu.Unlock()
		status, wait := a.postMessage(j.Account, j.Conn, m)
		a.mu.Lock()
		if c = a.st.connAny(j.Account, j.Conn); c == nil {
			a.st.deleteJob(j.ID)
			a.mu.Unlock()
			return
		}
		if status >= 200 && status < 300 {
			a.setDelivery(c, m, "delivered", "")
			attempt = 0
			a.mu.Unlock()
			continue
		}
		if status == 0 || status == 401 || status == 429 || status >= 500 {
			gap := wait
			if gap < 0 {
				gap = backoff(attempt, firstGap, mostGap)
			}
			a.st.rescheduleJob(j.ID, nextTry(now(), gap, m.At, giveUp), attempt+1)
			a.mu.Unlock()
			return
		}
		a.setDelivery(c, m, "failed", strconv.Itoa(status))
		attempt = 0
		a.mu.Unlock()
		a.refetchPeer(j.Account, j.Conn)
	}
}

// nextTry is when a message is tried again: after the gap, but never past its give-up time, so
// that a signal is failed at 60 seconds and not later (40 §6).
func nextTry(t, gap, at, giveUp int64) int64 { return min(t+gap, at+giveUp) }

// postMessage is one try: the peer's status, 0 for no answer, and the wait it asked for or -1.
// Unlocked.
func (a *App) postMessage(acct, id string, m *Message) (int, int64) {
	for again := 0; again < 2; again++ {
		a.mu.Lock()
		c := a.st.connAny(acct, id)
		href := ""
		if c != nil && c.Inbox != nil {
			href = c.Inbox.Href
		}
		sign := a.signer(acct)
		a.mu.Unlock()
		if href == "" {
			return 404, -1
		}
		ans, err := a.f.Signed(a.ctx, sign, http.MethodPost, href, fullBody(m), "")
		if err != nil {
			return 0, -1
		}
		if ans.Status == 401 && again == 0 {
			a.refetchPeer(acct, id) // 20 §9.3: their keys, or ours reached them late
			continue
		}
		if ans.Status == 429 {
			ra := strings.TrimSpace(ans.Header.Get("Retry-After"))
			if n, err := strconv.ParseInt(ra, 10, 64); err == nil && n >= 0 && !strings.HasPrefix(ra, "+") {
				return 429, min(n, mostGap)
			}
			return 429, -1
		}
		return ans.Status, -1
	}
	return 401, -1
}

// ---------------------------------------------------------------------------------------------
// Notices (32 §2) and the event stream (32 §4)

func (a *App) messageNotice(c *Conn, m *Message, urgency string) Obj {
	// 32 §2: kind, so that a device woken by a push knows a call is coming (40 §5).
	return Obj{{"type", "notice"}, {"connection", c.ID}, {"urgency", urgency}, {"seq", m.Seq}, {"kind", m.Kind},
		{"at", rfc(now())}}
}

// messageCame is what a message taken into my inbox does: a notice, and a push or a count
// toward the digest by its urgency. Locked.
func (a *App) messageCame(c *Conn, m *Message) {
	n := a.messageNotice(c, m, m.Urgency)
	a.notice(c.Account, n)
	switch m.Urgency {
	case "interrupt":
		b, _ := json.Marshal(n)
		a.queuePush(c.Account, b, "", 0, now())
	case "digest":
		d := a.digestOf(c.Account)
		d.Count++
		if !d.HasNext {
			d.Next, d.HasNext = nextDigest(d.Times, d.Zone, now())
		}
		a.putDigest(c.Account, d)
	}
}

// notice sends a notice to every open stream of the account. Locked.
func (a *App) notice(acct string, n Obj) {
	b, _ := json.Marshal(n)
	for ch := range a.streams[acct] {
		select {
		case ch <- b:
		default:
		}
	}
}

// eventsPath is 32 §4: a stream of notices, held open up to eventsWait (a long poll). Unlocked.
func (a *App) eventsPath(q *Q) {
	if !q.get() {
		return
	}
	h := q.w.Header()
	if !strings.Contains(q.r.Header.Get("Accept"), "text/event-stream") {
		body := []byte("This URL is the event stream of your notices. Ask for text/event-stream.\n")
		h.Set("Content-Type", "text/plain; charset=utf-8")
		h.Set("Content-Length", strconv.Itoa(len(body)))
		q.w.WriteHeader(200)
		if q.r.Method != http.MethodHead {
			q.w.Write(body)
		}
		return
	}
	h.Set("Cache-Control", "no-store")
	h.Set("X-Accel-Buffering", "no")
	h.Set("Content-Type", "text/event-stream")
	if q.r.Method == http.MethodHead {
		q.w.WriteHeader(200)
		return
	}
	acct := q.acct.Name
	ch := make(chan []byte, 256)
	a.mu.Lock()
	if a.streams[acct] == nil {
		a.streams[acct] = map[chan []byte]bool{}
	}
	a.streams[acct][ch] = true
	a.mu.Unlock()
	defer func() {
		a.mu.Lock()
		delete(a.streams[acct], ch)
		if len(a.streams[acct]) == 0 {
			delete(a.streams, acct)
		}
		a.mu.Unlock()
	}()
	fl, _ := q.w.(http.Flusher)
	write := func(s string) bool {
		if _, err := q.w.Write([]byte(s)); err != nil {
			return false
		}
		if fl != nil {
			fl.Flush()
		}
		return true
	}
	q.w.WriteHeader(200)
	if !write("retry: 1000\n: open\n\n") {
		return
	}
	end := time.NewTimer(a.eventsWait)
	defer end.Stop()
	for {
		idle := time.NewTimer(15 * time.Second)
		select {
		case <-end.C:
			idle.Stop()
			return
		case <-q.r.Context().Done():
			idle.Stop()
			return
		case <-a.ctx.Done():
			idle.Stop()
			return
		case b := <-ch:
			idle.Stop()
			if !write("event: notice\ndata: " + string(b) + "\n\n") {
				return
			}
		case <-idle.C:
			if !write(": still here\n\n") {
				return
			}
		}
	}
}

// ---------------------------------------------------------------------------------------------
// Push (32 §1, §2.1)

// vapidKey is the host's VAPID key, made the first time it is needed. Locked.
func (a *App) vapidKey() *ecdh.PrivateKey {
	read := func() []byte {
		var s string
		if a.st.db.QueryRow(`SELECT value FROM host_values WHERE name = 'vapid'`).Scan(&s) != nil {
			return nil
		}
		b, err := hex.DecodeString(s)
		if err != nil {
			return nil
		}
		return b
	}
	raw := read()
	if raw == nil {
		a.st.exec(`INSERT OR IGNORE INTO host_values (name, value) VALUES ('vapid', ?)`, hex.EncodeToString(newPushPrivate().Bytes()))
		raw = read()
	}
	k, err := ecdh.P256().NewPrivateKey(raw)
	if err != nil {
		panic(err)
	}
	return k
}

type Push struct {
	Account, ID, Name, Endpoint, P256dh, Auth string
	Added                                     int64
}

func (a *App) pushesOf(acct string) []*Push {
	rows, err := a.st.db.Query(`SELECT account, id, name, endpoint, p256dh, auth, added FROM pushes WHERE account = ? ORDER BY added, rowid`, acct)
	if err != nil {
		panic(err)
	}
	defer rows.Close()
	var out []*Push
	for rows.Next() {
		p := &Push{}
		var name sql.NullString
		rows.Scan(&p.Account, &p.ID, &name, &p.Endpoint, &p.P256dh, &p.Auth, &p.Added)
		p.Name = name.String
		out = append(out, p)
	}
	return out
}

func (a *App) pushRes(p *Push) *Res {
	self := a.ownerURL(p.Account) + "/pushes/" + p.ID
	title := p.Name
	if title == "" {
		title = p.ID
	}
	r := &Res{Type: "owner-push", Title: title}
	r.Members.Put("id", p.ID)
	r.Members.Add("name", p.Name)
	r.Members.Put("endpoint", p.Endpoint)
	r.Members.Put("added", rfc(p.Added))
	r.Links = []Link{{"self", self, ""}}
	r.Actions = []*Action{{Name: "remove", Href: self + "/remove"}}
	return r
}

func (a *App) pushesRes(acct string) *Res {
	o := a.ownerURL(acct)
	r := &Res{Type: "owner-pushes", Title: "Devices for notifications"}
	r.Members.Put("vapid", b64u(a.vapidKey().PublicKey().Bytes()))
	items := []*Res{}
	for _, p := range a.pushesOf(acct) {
		items = append(items, a.pushRes(p))
	}
	r.Members.Put("pushes", items)
	r.Links = []Link{{"self", o + "/pushes", ""}, {"owner", o, ""}}
	r.Actions = []*Action{{Name: "add", Href: o + "/pushes/add", Fields: []*Field{
		req(urlField("endpoint", "Endpoint")), req(text("p256dh", "Public key", 87)), req(text("auth", "Auth secret", 22)),
		text("name", "Name", 40)}}}
	return r
}

// pushesPath is under /o/<account>/pushes. Locked.
func (a *App) pushesPath(q *Q, rest []string) {
	acct := q.acct.Name
	list := a.ownerURL(acct) + "/pushes"
	if len(rest) == 0 {
		if q.get() {
			q.show(a.pushesRes(acct))
		}
		return
	}
	if len(rest) == 1 && rest[0] == "add" {
		if !q.post() {
			return
		}
		f, ok := q.body(maxBody, false)
		if !ok {
			return
		}
		endpoint, _ := f.Text("endpoint", 2048, true)
		p256dh, _ := f.Text("p256dh", 87, true)
		auth, _ := f.Text("auth", 22, true)
		name, _ := f.Text("name", 40, false)
		if endpoint != "" && !f.has("endpoint") {
			if !(strings.HasPrefix(endpoint, "https://") || a.dev) || checkURL(endpoint, a.dev, false) != nil {
				f.fail("endpoint", "An https URL this host may fetch.")
			}
		}
		if p256dh != "" && !f.has("p256dh") {
			if raw, ok := unb64u(p256dh); !ok || !pointOk(raw) {
				f.fail("p256dh", "Not a point on P-256.")
			}
		}
		if auth != "" && !f.has("auth") {
			if raw, ok := unb64u(auth); !ok || len(raw) != 16 {
				f.fail("auth", "Not 16 bytes.")
			}
		}
		if errs := f.Errs(); len(errs) > 0 {
			q.invalid(errs)
			return
		}
		var held string
		if a.st.db.QueryRow(`SELECT id FROM pushes WHERE account = ? AND endpoint = ?`, acct, endpoint).Scan(&held) == nil {
			a.st.exec(`DELETE FROM pushes WHERE account = ? AND id = ?`, acct, held)
		} else {
			var n int
			a.st.db.QueryRow(`SELECT count(*) FROM pushes WHERE account = ?`, acct).Scan(&n)
			if n >= mostPushes {
				q.problem(409, "At most "+strconv.Itoa(mostPushes)+" push subscriptions. Remove one first.")
				return
			}
		}
		p := &Push{Account: acct, ID: a.st.newID(acct), Name: name, Endpoint: endpoint, P256dh: p256dh, Auth: auth, Added: now()}
		var nm any
		if name != "" {
			nm = name
		}
		a.st.exec(`INSERT INTO pushes (account, id, name, endpoint, p256dh, auth, added) VALUES (?, ?, ?, ?, ?, ?, ?)`,
			p.Account, p.ID, nm, p.Endpoint, p.P256dh, p.Auth, p.Added)
		q.created(a.pushRes(p), list)
		return
	}
	var p *Push
	for _, x := range a.pushesOf(acct) {
		if x.ID == rest[0] {
			p = x
		}
	}
	if p == nil || len(rest) > 2 || (len(rest) == 2 && rest[1] != "remove") {
		q.problem(404, "No such subscription.")
		return
	}
	if len(rest) == 1 {
		if q.get() {
			q.show(a.pushRes(p))
		}
		return
	}
	if !q.post() {
		return
	}
	if _, ok := q.body(maxBody, true); !ok {
		return
	}
	a.st.exec(`DELETE FROM pushes WHERE account = ? AND id = ?`, acct, p.ID)
	q.none(list)
}

type pushJob struct {
	Notice json.RawMessage `json:"notice"`
	Push   string          `json:"push,omitempty"`
}

// queuePush adds a push of a notice to every subscription, or to the one named. Locked.
func (a *App) queuePush(acct string, notice []byte, pushID string, attempt int, due int64) {
	if pushID == "" {
		var n int
		a.st.db.QueryRow(`SELECT count(*) FROM pushes WHERE account = ?`, acct).Scan(&n)
		if n == 0 {
			return
		}
	}
	b, _ := json.Marshal(pushJob{notice, pushID})
	a.addJob(&Job{Kind: "push", Account: acct, Body: string(b), Due: due, Tries: attempt})
}

// jobPush is 32 §2.1: each push once, and once more 10 seconds later after a failure that may
// pass. A subscription the push service no longer knows is dropped.
func (a *App) jobPush(j *Job) {
	var pj pushJob
	json.Unmarshal([]byte(j.Body), &pj)
	var n struct {
		Urgency string `json:"urgency"`
		Kind    string `json:"kind"`
	}
	json.Unmarshal(pj.Notice, &n)
	ttl := pushTTL
	if n.Kind == "signal" {
		ttl = signalTTL
	}
	a.mu.Lock()
	a.st.deleteJob(j.ID)
	var subs []*Push
	for _, p := range a.pushesOf(j.Account) {
		if pj.Push == "" || p.ID == pj.Push {
			subs = append(subs, p)
		}
	}
	vapid, sub := a.vapidKey(), a.vapidSub
	a.mu.Unlock()
	for _, p := range subs {
		ua, ok1 := unb64u(p.P256dh)
		auth, ok2 := unb64u(p.Auth)
		if !ok1 || !ok2 {
			continue
		}
		salt := make([]byte, 16)
		rand.Read(salt)
		sealed, err := pushEncrypt(pj.Notice, ua, auth, newPushPrivate(), salt)
		if err != nil {
			continue
		}
		headers, err := pushHeaders(vapid, p.Endpoint, n.Urgency, sub, now(), ttl)
		if err != nil {
			continue
		}
		status, err := a.f.Push(a.ctx, p.Endpoint, sealed, headers)
		if err != nil {
			status = 0
		}
		a.mu.Lock()
		if status == 404 || status == 410 {
			a.st.exec(`DELETE FROM pushes WHERE account = ? AND id = ?`, p.Account, p.ID)
		} else if (status == 0 || status == 429 || status >= 500) && j.Tries == 0 {
			a.queuePush(j.Account, pj.Notice, p.ID, 1, now()+10)
		}
		a.mu.Unlock()
	}
}

// ---------------------------------------------------------------------------------------------
// Digest times (32 §3)

type Digest struct {
	Times   []string
	Zone    string
	Next    int64
	HasNext bool
	Count   int
}

func (a *App) digestOf(acct string) *Digest {
	d := &Digest{}
	var times, zone sql.NullString
	var next, count sql.NullInt64
	a.st.db.QueryRow(`SELECT times, zone, next, count FROM digests WHERE account = ?`, acct).Scan(&times, &zone, &next, &count)
	if times.Valid {
		json.Unmarshal([]byte(times.String), &d.Times)
	}
	if len(d.Times) == 0 {
		d.Times = defaultDigest
	}
	d.Zone = zone.String
	if d.Zone == "" {
		d.Zone = "UTC"
	}
	d.Next, d.HasNext = next.Int64, next.Valid
	d.Count = int(count.Int64)
	return d
}

func (a *App) putDigest(acct string, d *Digest) {
	t, _ := json.Marshal(d.Times)
	var next any
	if d.HasNext {
		next = d.Next
	}
	a.st.exec(`INSERT OR REPLACE INTO digests (account, times, zone, next, count) VALUES (?, ?, ?, ?, ?)`,
		acct, string(t), d.Zone, next, d.Count)
}

// digestAction is POST /o/<account>/digest. Locked.
func (a *App) digestAction(q *Q) {
	if !q.post() {
		return
	}
	f, ok := q.body(maxBody, false)
	if !ok {
		return
	}
	acct := q.acct.Name
	d := a.digestOf(acct)
	times, hasTimes := f.List("digest-times")
	if hasTimes {
		for _, t := range times {
			if !slices.Contains(digestHours, t) {
				f.fail("digest-times", "Not among the options.")
				hasTimes = false
				break
			}
		}
	}
	if hasTimes {
		switch {
		case len(times) == 0:
			f.fail("digest-times", "At least one time.")
		case len(times) > 4:
			f.fail("digest-times", "At most 4 times.")
		default:
			slices.Sort(times)
			d.Times = times
		}
	}
	if zone, _ := f.Text("zone", 64, false); zone != "" && !f.has("zone") {
		if zoneOf(zone) == nil {
			f.fail("zone", "Not a time zone this host knows.")
		} else {
			d.Zone = zone
		}
	}
	if errs := f.Errs(); len(errs) > 0 {
		q.invalid(errs)
		return
	}
	d.Next, d.HasNext = nextDigest(d.Times, d.Zone, now())
	a.putDigest(acct, d)
	q.changed(a.ownerRes(a.fresh(q)), a.ownerURL(acct))
}

// runDigests sends each digest that is due. Locked.
func (a *App) runDigests() {
	t := now()
	rows, err := a.st.db.Query(`SELECT account FROM digests WHERE next IS NOT NULL AND next <= ?`, t)
	if err != nil {
		return
	}
	var due []string
	for rows.Next() {
		var acct string
		rows.Scan(&acct)
		due = append(due, acct)
	}
	rows.Close()
	for _, acct := range due {
		d := a.digestOf(acct)
		count := d.Count
		d.Count = 0
		if count > 0 {
			d.Next, d.HasNext = nextDigest(d.Times, d.Zone, t)
		} else {
			d.HasNext = false
		}
		a.putDigest(acct, d)
		if count > 0 {
			n := Obj{{"type", "notice"}, {"urgency", "digest"}, {"count", count}, {"at", rfc(t)}}
			a.notice(acct, n)
			b, _ := json.Marshal(n)
			a.queuePush(acct, b, "", 0, t)
		}
	}
}

// ---------------------------------------------------------------------------------------------
// The contact form (31)

func (a *App) formURL(sec string) string { return a.base + "/f/" + sec }

func (a *App) formRow(acct string) (sec string, on bool) {
	var s sql.NullString
	var isOn sql.NullInt64
	a.st.db.QueryRow(`SELECT secret, is_on FROM contact_forms WHERE account = ?`, acct).Scan(&s, &isOn)
	return s.String, isOn.Int64 != 0
}

func (a *App) ownerFormRes(acct string) *Res {
	o := a.ownerURL(acct)
	sec, on := a.formRow(acct)
	r := &Res{Type: "owner-contact-form", Title: "Contact form"}
	r.Members.Put("on", on)
	if on {
		r.Members.Put("url", a.formURL(sec))
	}
	r.Links = []Link{{"self", o + "/contact-form", ""}, {"owner", o, ""}, {"requests", o + "/requests", "Requests"}}
	r.Actions = []*Action{{Name: "update", Href: o + "/contact-form/update", Prefill: true, Fields: []*Field{
		{Name: "on", Type: "boolean", Label: "On"}, {Name: "renew", Type: "boolean", Label: "New address"}}}}
	return r
}

// ownerFormPath is under /o/<account>/contact-form. Locked.
func (a *App) ownerFormPath(q *Q, rest []string) {
	acct := q.acct.Name
	if len(rest) == 0 {
		if q.get() {
			q.show(a.ownerFormRes(acct))
		}
		return
	}
	if len(rest) != 1 || rest[0] != "update" {
		q.problem(404, "No such resource.")
		return
	}
	if !q.post() {
		return
	}
	f, ok := q.body(maxBody, false)
	if !ok {
		return
	}
	on, hasOn := f.Bool("on")
	renew, _ := f.Bool("renew")
	if errs := f.Errs(); len(errs) > 0 {
		q.invalid(errs)
		return
	}
	sec, isOn := a.formRow(acct)
	if hasOn {
		isOn = on
	}
	if renew && sec != "" {
		a.st.bury(sec)
		a.st.exec(`DELETE FROM form_hits WHERE form = ?`, sec)
		sec = ""
	}
	if sec == "" && (isOn || renew) {
		sec = secret()
	}
	var s any
	if sec != "" {
		s = sec
	}
	n := 0
	if isOn {
		n = 1
	}
	a.st.exec(`INSERT OR REPLACE INTO contact_forms (account, secret, is_on) VALUES (?, ?, ?)`, acct, s, n)
	q.changed(a.ownerFormRes(acct), a.ownerURL(acct)+"/contact-form")
}

func (a *App) formRes(acct, sec string) *Res {
	url := a.formURL(sec)
	name := a.st.account(acct).OwnerName
	r := &Res{Type: "contact-form", Title: name}
	r.Members.Put("name", name)
	r.Links = []Link{{"self", url, ""}}
	r.Actions = []*Action{{Name: "send", Href: url + "/send", Fields: []*Field{
		req(text("name", "Your name", 80)), {Name: "tel", Type: "text", Max: 32, Label: "Phone", Input: "tel"},
		{Name: "email", Type: "text", Max: 254, Label: "Email", Input: "email"}, req(long(text("message", "Message", 2000)))}}}
	return r
}

func (a *App) formSentRes(acct, sec string) *Res {
	url := a.formURL(sec)
	r := &Res{Type: "contact-sent", Title: "Sent"}
	r.Members.Put("name", a.st.account(acct).OwnerName)
	r.Links = []Link{{"self", url + "/sent", ""}, {"form", url, "The form"}}
	return r
}

// formPath is the contact form, for people with no host (31 §3, §4).
func (a *App) formPath(q *Q, sec string, rest []string) {
	a.mu.Lock()
	defer a.mu.Unlock()
	sub := ""
	if len(rest) == 1 {
		sub = rest[0]
	}
	if len(rest) > 1 || (sub != "" && sub != "send" && sub != "sent") {
		q.problem(404, "No such resource.")
		return
	}
	var acct string
	var isOn int
	if a.st.db.QueryRow(`SELECT account, is_on FROM contact_forms WHERE secret = ?`, sec).Scan(&acct, &isOn) != nil {
		if a.st.buried(sec) {
			q.problem(410, "This form has a new address now.")
		} else {
			q.problem(404, "No such resource.")
		}
		return
	}
	if isOn == 0 {
		q.problem(404, "No such resource.")
		return
	}
	switch sub {
	case "":
		if q.get() {
			q.show(a.formRes(acct, sec))
		}
		return
	case "sent":
		if q.get() {
			q.show(a.formSentRes(acct, sec))
		}
		return
	}
	if !q.post() {
		return
	}
	client, _, err := net.SplitHostPort(q.r.RemoteAddr)
	if err != nil {
		client = q.r.RemoteAddr
	}
	sum := sha256.Sum256([]byte(client + " " + sec))
	who := hex.EncodeToString(sum[:])
	t := now()
	// 31 §6: 429 past 3 notes an hour from one address or 50 a day for the form, or while 500
	// requests are held.
	a.st.exec(`DELETE FROM form_hits WHERE at <= ?`, t-86400)
	var n int
	var first sql.NullInt64
	a.st.db.QueryRow(`SELECT count(*), MIN(at) FROM form_hits WHERE form = ? AND who = ? AND at > ?`, sec, who, t-3600).Scan(&n, &first)
	if n >= notesPerHour {
		q.w.Header().Set("Retry-After", strconv.FormatInt(first.Int64+3600-t+1, 10))
		q.problem(429, "Too many notes from here. Try later.")
		return
	}
	a.st.db.QueryRow(`SELECT count(*), MIN(at) FROM form_hits WHERE form = ?`, sec).Scan(&n, &first)
	if n >= notesPerDay {
		q.w.Header().Set("Retry-After", strconv.FormatInt(first.Int64+86400-t+1, 10))
		q.problem(429, "This form has taken all it takes today.")
		return
	}
	a.st.db.QueryRow(`SELECT count(*) FROM requests WHERE account = ?`, acct).Scan(&n)
	if n >= mostRequests {
		q.w.Header().Set("Retry-After", "3600")
		q.problem(429, "This form is full.")
		return
	}
	f, ok := q.body(maxBody, false)
	if !ok {
		return
	}
	name, _ := f.Text("name", 80, true)
	tel, _ := f.Text("tel", 32, false)
	email, _ := f.Text("email", 254, false)
	msg, _ := f.Text("message", 2000, true)
	if errs := f.Errs(); len(errs) > 0 {
		q.invalid(errs)
		return
	}
	if tel == "" && email == "" {
		q.invalidField("tel", "A phone number or an email address.")
		return
	}
	if email != "" && !strings.Contains(email, "@") {
		q.invalidField("email", "Must contain @.")
		return
	}
	a.st.exec(`INSERT INTO form_hits (form, who, at) VALUES (?, ?, ?)`, sec, who, t)
	nullable := func(s string) any {
		if s == "" {
			return nil
		}
		return s
	}
	a.st.exec(`INSERT INTO requests (account, id, name, tel, email, message, received) VALUES (?, ?, ?, ?, ?, ?, ?)`,
		acct, a.st.newID(acct), name, nullable(tel), nullable(email), msg, t)
	a.st.db.QueryRow(`SELECT count(*) FROM requests WHERE account = ?`, acct).Scan(&n)
	a.notice(acct, Obj{{"type", "notice"}, {"urgency", "hold"}, {"requests", n}, {"at", rfc(t)}})
	q.none(a.formURL(sec) + "/sent")
}

// ---------------------------------------------------------------------------------------------
// Requests (12 §15)

type Request struct {
	Account, ID, Name, Tel, Email, Message string
	Received                               int64
}

func (a *App) requestsOf(acct string) []*Request {
	rows, err := a.st.db.Query(`SELECT account, id, name, tel, email, message, received FROM requests WHERE account = ? ORDER BY received DESC, rowid DESC`, acct)
	if err != nil {
		panic(err)
	}
	defer rows.Close()
	var out []*Request
	for rows.Next() {
		r := &Request{}
		var tel, email sql.NullString
		rows.Scan(&r.Account, &r.ID, &r.Name, &tel, &email, &r.Message, &r.Received)
		r.Tel, r.Email = tel.String, email.String
		out = append(out, r)
	}
	return out
}

func (a *App) requestRes(r *Request) *Res {
	o := a.ownerURL(r.Account)
	self := o + "/requests/" + r.ID
	res := &Res{Type: "owner-request", Title: r.Name}
	res.Members.Put("id", r.ID)
	res.Members.Put("name", r.Name)
	res.Members.Add("tel", r.Tel)
	res.Members.Add("email", r.Email)
	res.Members.Put("message", r.Message)
	res.Members.Put("received", rfc(r.Received))
	res.Links = []Link{{"self", self, ""}, {"requests", o + "/requests", "Requests"}}
	res.Actions = []*Action{
		{Name: "invite", Href: self + "/invite", Fields: []*Field{req(choice("view", "View", a.viewOpts(a.st.views(r.Account))))}},
		{Name: "delete", Href: self + "/delete"},
	}
	return res
}

func (a *App) requestsRes(acct string) *Res {
	o := a.ownerURL(acct)
	res := &Res{Type: "owner-requests", Title: "Requests"}
	items := []*Res{}
	for _, r := range a.requestsOf(acct) {
		s := &Res{Type: "owner-request-summary", Title: r.Name}
		s.Members.Put("id", r.ID)
		s.Members.Put("name", r.Name)
		s.Members.Put("received", rfc(r.Received))
		s.Links = []Link{{"self", o + "/requests/" + r.ID, ""}}
		items = append(items, s)
	}
	res.Members.Put("requests", items)
	res.Links = []Link{{"self", o + "/requests", ""}, {"owner", o, ""}, {"contact-form", o + "/contact-form", "Contact form"}}
	return res
}

// requestsPath is under /o/<account>/requests. Locked.
func (a *App) requestsPath(q *Q, rest []string) {
	acct := q.acct.Name
	list := a.ownerURL(acct) + "/requests"
	if len(rest) == 0 {
		if q.get() {
			q.show(a.requestsRes(acct))
		}
		return
	}
	var r *Request
	for _, x := range a.requestsOf(acct) {
		if x.ID == rest[0] {
			r = x
		}
	}
	if r == nil || len(rest) > 2 || (len(rest) == 2 && rest[1] != "invite" && rest[1] != "delete") {
		q.problem(404, "No such request.")
		return
	}
	if len(rest) == 1 {
		if q.get() {
			q.show(a.requestRes(r))
		}
		return
	}
	if !q.post() {
		return
	}
	if rest[1] == "delete" {
		if _, ok := q.body(maxBody, true); !ok {
			return
		}
		a.st.exec(`DELETE FROM requests WHERE account = ? AND id = ?`, acct, r.ID)
		q.none(list)
		return
	}
	f, ok := q.body(maxBody, false)
	if !ok {
		return
	}
	view, _ := f.Text("view", 64, true)
	if view != "" && !f.has("view") && a.st.view(acct, view) == nil {
		f.fail("view", "No such view.")
	}
	if errs := f.Errs(); len(errs) > 0 {
		q.invalid(errs)
		return
	}
	t := now()
	i := &Invite{Account: acct, ID: a.st.newID(acct), Secret: secret(), Name: a.fresh(q).OwnerName, View: view,
		UsesLeft: 1, Expires: t + 604800, Created: t}
	a.st.putInvite(i)
	a.st.exec(`DELETE FROM requests WHERE account = ? AND id = ?`, acct, r.ID)
	q.created(a.inviteOwnerRes(i), "")
}
