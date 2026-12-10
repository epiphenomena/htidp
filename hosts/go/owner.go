package main

import (
	"encoding/json"
	"net/url"
	"regexp"
	"strings"
)

// The owner interface (12).

func (a *App) ownerPath(q *Q, name string, rest []string) {
	acct := a.auth(q)
	if acct == nil {
		q.problem(401, "Sign in to see this page.")
		return
	}
	if acct.Name != name {
		q.problem(404, "No such resource.")
		return
	}
	q.acct = acct
	q.nav = a.ownerNav(acct.Name)
	if len(rest) == 0 {
		a.locked(func() { a.ownerGet(q) })
		return
	}
	// The actions that reach another host take and drop the lock themselves.
	switch {
	case len(rest) == 2 && rest[0] == "connections" && rest[1] == "accept":
		a.accept(q)
		return
	case len(rest) == 3 && rest[0] == "connections" && rest[2] == "refresh":
		a.refresh(q, rest[1])
		return
	case len(rest) == 1 && rest[0] == "events":
		a.eventsPath(q)
		return
	case len(rest) == 1 && rest[0] == "ice-servers":
		a.iceServersPath(q) // may ask Cloudflare, so not under the lock
		return
	}
	a.locked(func() {
		switch rest[0] {
		case "update", "export", "import":
			if len(rest) == 1 {
				a.ownerAction(q, rest[0])
				return
			}
		case "card":
			a.cardPath(q, rest[1:])
			return
		case "views":
			a.viewsPath(q, rest[1:])
			return
		case "invites":
			a.invitesPath(q, rest[1:])
			return
		case "connections":
			a.connsPath(q, rest[1:])
			return
		case "keys":
			a.keysPath(q, rest[1:])
			return
		case "vouches":
			a.vouchesPath(q, rest[1:])
			return
		case "digest":
			if len(rest) == 1 {
				a.digestAction(q)
				return
			}
		case "contact-form":
			a.ownerFormPath(q, rest[1:])
			return
		case "requests":
			a.requestsPath(q, rest[1:])
			return
		case "pushes":
			a.pushesPath(q, rest[1:])
			return
		}
		q.problem(404, "No such resource.")
	})
}

func (a *App) locked(f func()) {
	a.mu.Lock()
	defer a.mu.Unlock()
	f()
}

func (q *Q) show(res *Res) { q.resource(res, nil, "") }

// fresh reads the account again: its name may have changed.
func (a *App) fresh(q *Q) *Account {
	if acct := a.st.account(q.acct.Name); acct != nil {
		q.acct = acct
	}
	return q.acct
}

func (a *App) ownerGet(q *Q) {
	if !q.get() {
		return
	}
	q.show(a.ownerRes(a.fresh(q)))
}

func (a *App) ownerAction(q *Q, action string) {
	if !q.post() {
		return
	}
	acct := q.acct.Name
	switch action {
	case "update":
		f, ok := q.body(maxBody, false)
		if !ok {
			return
		}
		name, _ := f.Text("name", 80, true)
		if errs := f.Errs(); len(errs) > 0 {
			q.invalid(errs)
			return
		}
		a.st.setOwnerName(acct, name)
		q.changed(a.ownerRes(a.fresh(q)), "")
	case "export":
		if _, ok := q.body(maxBody, true); !ok {
			return
		}
		b, _ := json.Marshal(a.exportDump(a.fresh(q)))
		q.w.Header().Set("Content-Disposition", `attachment; filename="htidp-export.json"`)
		q.raw(200, b, "application/json")
	case "import":
		a.importDump(q)
	}
}

// ---------------------------------------------------------------------------------------------
// Card

var bdayRe = regexp.MustCompile(`^(\d{4}-\d{2}-\d{2}|--\d{2}-\d{2})$`)
var schemeRe = regexp.MustCompile(`^[A-Za-z][A-Za-z0-9+.-]*:\S+$`)

// valueRule is 12 §4: the 422 rules for an entry's value. It gives the problem, or "".
func valueRule(prop, v string) string {
	switch prop {
	case "photo":
		if u, err := url.Parse(v); err != nil || u.Scheme != "https" || u.Host == "" {
			return "Must be an https URL."
		}
	case "url":
		if u, err := url.Parse(v); err != nil || (u.Scheme != "https" && u.Scheme != "http") || u.Host == "" {
			return "Must be an http or https URL."
		}
	case "impp":
		if !schemeRe.MatchString(v) {
			return "Must be a URI."
		}
	case "email":
		if !strings.Contains(v, "@") {
			return "Must contain @."
		}
	case "bday":
		if !bdayRe.MatchString(v) {
			return "Must be YYYY-MM-DD or --MM-DD."
		}
	}
	return ""
}

// readNewEntry reads the fields of add-entry (12 §4), as add-note reads them too (12 §7). A bad
// field is recorded in f.
func readNewEntry(f *Fields) *Entry {
	prop, _ := f.Text("property", 64, true)
	if prop != "" && !propName.MatchString(prop) {
		f.fail("property", "Lower-case letters, digits and hyphens, starting with a letter.")
	}
	e := &Entry{Property: prop, Adr: map[string]string{}}
	e.Label, _ = f.Text("label", 40, false)
	if prop == "adr" {
		for _, p := range adrParts {
			if v, _ := f.Text(p, 200, false); v != "" {
				e.Adr[p] = v
			}
		}
		if adrLine(e.Adr) == "" && len(f.Errs()) == 0 {
			f.fail("street-address", "An address needs at least one part.")
		}
	} else {
		e.Value, _ = f.Text("value", 1024, false)
		if prop != "" && e.Value == "" && !f.has("value") {
			f.fail("value", "Required.")
		} else if d := valueRule(prop, e.Value); prop != "" && e.Value != "" && d != "" {
			f.fail("value", d)
		}
	}
	return e
}

// changeEntry applies the fields of update on an entry or a note (12 §4, §7) to e: a field left
// out stays, an empty address part goes, an empty label goes. A bad field is recorded in f.
func changeEntry(f *Fields, e *Entry) {
	if l, present := f.Text("label", 40, false); present && !f.has("label") {
		e.Label = l
	}
	if e.Property == "adr" {
		for _, p := range adrParts {
			if v, present := f.Text(p, 200, false); present && !f.has(p) {
				if v == "" {
					delete(e.Adr, p)
				} else {
					e.Adr[p] = v
				}
			}
		}
		if adrLine(e.Adr) == "" && len(f.Errs()) == 0 {
			f.fail("street-address", "An address needs at least one part.")
		}
	} else if v, present := f.Text("value", 1024, false); present && !f.has("value") {
		if v == "" {
			f.fail("value", "Required. To drop an entry, remove it.")
		} else if d := valueRule(e.Property, v); d != "" {
			f.fail("value", d)
		} else {
			e.Value = v
		}
	}
}

func (a *App) cardPath(q *Q, rest []string) {
	acct := q.acct.Name
	if len(rest) == 0 {
		if q.get() {
			q.show(a.cardRes(acct, a.st.entries(acct)))
		}
		return
	}
	if len(rest) == 1 && rest[0] == "add-entry" {
		if !q.post() {
			return
		}
		f, ok := q.body(maxBody, false)
		if !ok {
			return
		}
		e := readNewEntry(f)
		if errs := f.Errs(); len(errs) > 0 {
			q.invalid(errs)
			return
		}
		e.ID = a.st.newID(acct)
		a.st.putEntry(acct, e)
		q.created(a.entryRes(acct, e), a.ownerURL(acct)+"/card")
		return
	}
	e := a.st.entry(acct, rest[0])
	if e == nil || len(rest) > 2 {
		q.problem(404, "No such entry.")
		return
	}
	if len(rest) == 1 {
		if q.get() {
			q.show(a.entryRes(acct, e))
		}
		return
	}
	switch rest[1] {
	case "update":
		if !q.post() {
			return
		}
		f, ok := q.body(maxBody, false)
		if !ok {
			return
		}
		changeEntry(f, e)
		if errs := f.Errs(); len(errs) > 0 {
			q.invalid(errs)
			return
		}
		a.st.putEntry(acct, e)
		a.touched(acct)
		q.changed(a.entryRes(acct, e), a.ownerURL(acct)+"/card")
	case "remove":
		if !q.post() {
			return
		}
		if _, ok := q.body(maxBody, true); !ok {
			return
		}
		a.st.deleteEntry(acct, e.ID)
		for _, v := range a.st.views(acct) {
			if n := without(v.Entries, e.ID); len(n) != len(v.Entries) {
				v.Entries = n
				a.st.putView(acct, v)
			}
		}
		for _, c := range a.st.allConns(acct) {
			also, except := without(c.Also, e.ID), without(c.Except, e.ID)
			if len(also) != len(c.Also) || len(except) != len(c.Except) {
				c.Also, c.Except = also, except
				a.st.putConn(c)
			}
		}
		a.touched(acct)
		q.none(a.ownerURL(acct) + "/card")
	default:
		q.problem(404, "No such resource.")
	}
}

func without(list []string, id string) []string {
	out := []string{}
	for _, s := range list {
		if s != id {
			out = append(out, s)
		}
	}
	return out
}

// knownIDs adds a 422 for each id that is not an entry.
func knownIDs(f *Fields, field string, ids []string, entries []*Entry) {
	have := map[string]bool{}
	for _, e := range entries {
		have[e.ID] = true
	}
	for _, id := range ids {
		if !have[id] {
			f.fail(field, "No entry "+id+".")
			return
		}
	}
}

// ---------------------------------------------------------------------------------------------
// Views

func (a *App) viewsPath(q *Q, rest []string) {
	acct := q.acct.Name
	entries := a.st.entries(acct)
	list := a.ownerURL(acct) + "/views"
	if len(rest) == 0 {
		if q.get() {
			q.show(a.viewsRes(acct, a.st.views(acct), entries))
		}
		return
	}
	if len(rest) == 1 && rest[0] == "create" {
		if !q.post() {
			return
		}
		f, ok := q.body(maxBody, false)
		if !ok {
			return
		}
		name, _ := f.Text("name", 40, true)
		ids, _ := f.List("entries")
		knownIDs(f, "entries", ids, entries)
		if errs := f.Errs(); len(errs) > 0 {
			q.invalid(errs)
			return
		}
		if ids == nil {
			ids = []string{}
		}
		v := &View{ID: a.st.newID(acct), Name: name, Entries: ids}
		a.st.putView(acct, v)
		q.created(a.viewRes(acct, v, entries), list)
		return
	}
	v := a.st.view(acct, rest[0])
	if v == nil || len(rest) > 2 {
		q.problem(404, "No such view.")
		return
	}
	if len(rest) == 1 {
		if q.get() {
			q.show(a.viewRes(acct, v, entries))
		}
		return
	}
	switch rest[1] {
	case "update":
		if !q.post() {
			return
		}
		f, ok := q.body(maxBody, false)
		if !ok {
			return
		}
		if name, present := f.Text("name", 40, false); present && !f.has("name") {
			if name == "" {
				f.fail("name", "Required.")
			}
			v.Name = name
		}
		if ids, present := f.List("entries"); present {
			knownIDs(f, "entries", ids, entries)
			v.Entries = ids
		}
		if errs := f.Errs(); len(errs) > 0 {
			q.invalid(errs)
			return
		}
		a.st.putView(acct, v)
		a.touched(acct)
		q.changed(a.viewRes(acct, v, entries), list)
	case "policy":
		if !q.post() {
			return
		}
		p, _, ok := readPolicyAction(q, a.viewPolicy(acct, v.ID), false)
		if !ok {
			return
		}
		a.putViewPolicy(acct, v.ID, p)
		a.touched(acct)
		q.changed(a.viewRes(acct, v, entries), list)
	case "remove":
		if !q.post() {
			return
		}
		if _, ok := q.body(maxBody, true); !ok {
			return
		}
		t := now()
		for _, i := range a.st.invites(acct) {
			if i.View == v.ID && i.live(t) {
				q.problem(409, "A live invite uses this view.")
				return
			}
		}
		for _, c := range a.st.allConns(acct) {
			if c.View == v.ID && !c.ended() {
				q.problem(409, "A connection uses this view.")
				return
			}
		}
		a.st.deleteView(acct, v.ID)
		for _, vo := range a.st.vouches(acct) {
			if contains(vo.Views, v.ID) {
				vo.Views = without(vo.Views, v.ID)
				a.st.putVouch(acct, vo)
			}
		}
		q.none(list)
	default:
		q.problem(404, "No such resource.")
	}
}

// ---------------------------------------------------------------------------------------------
// Invites

func (a *App) invitesPath(q *Q, rest []string) {
	acct := q.acct.Name
	list := a.ownerURL(acct) + "/invites"
	if len(rest) == 0 {
		if q.get() {
			q.show(a.invitesRes(acct, a.st.invites(acct), a.st.views(acct)))
		}
		return
	}
	if len(rest) == 1 && rest[0] == "create" {
		if !q.post() {
			return
		}
		f, ok := q.body(maxBody, false)
		if !ok {
			return
		}
		view, _ := f.Text("view", 64, true)
		if view != "" && a.st.view(acct, view) == nil {
			f.fail("view", "No such view.")
		}
		name, _ := f.Text("name", 80, false)
		uses, present := f.Int("uses")
		if !present {
			uses = 1
		} else if uses < 1 || uses > 1000 {
			f.fail("uses", "From 1 to 1000.")
		}
		expires, present := f.Int("expires")
		if !present {
			expires = 604800
		} else if expires < 60 || expires > 2592000 {
			f.fail("expires", "From 60 to 2592000 seconds.")
		}
		note, _ := f.Text("note", 240, false)
		review, _ := f.Bool("review")
		if errs := f.Errs(); len(errs) > 0 {
			q.invalid(errs)
			return
		}
		if name == "" {
			name = a.fresh(q).OwnerName
		}
		t := now()
		i := &Invite{Account: acct, ID: a.st.newID(acct), Secret: secret(), Name: name, Note: note, View: view,
			Review: review, UsesLeft: uses, Expires: t + int64(expires), Created: t}
		a.st.putInvite(i)
		q.created(a.inviteOwnerRes(i), "")
		return
	}
	i := a.st.invite(acct, rest[0])
	if i == nil || !i.live(now()) || len(rest) > 2 {
		q.problem(404, "No such invite.")
		return
	}
	if len(rest) == 1 {
		if q.get() {
			q.show(a.inviteOwnerRes(i))
		}
		return
	}
	if rest[1] != "revoke" {
		q.problem(404, "No such resource.")
		return
	}
	if !q.post() {
		return
	}
	if _, ok := q.body(maxBody, true); !ok {
		return
	}
	i.Revoked = true
	a.st.putInvite(i)
	q.none(list)
}

// ---------------------------------------------------------------------------------------------
// Connections

func (a *App) connsPath(q *Q, rest []string) {
	acct := q.acct.Name
	list := a.ownerURL(acct) + "/connections"
	if len(rest) == 0 {
		if q.get() {
			q.show(a.connsRes(acct, a.st.conns(acct), a.st.views(acct)))
		}
		return
	}
	c := a.st.conn(acct, rest[0])
	if c != nil && len(rest) >= 2 && rest[1] == "messages" {
		a.messagesPath(q, c, rest[2:])
		return
	}
	if c != nil && len(rest) >= 3 && rest[1] == "notes" {
		a.notePath(q, c, rest[2:])
		return
	}
	if c == nil || len(rest) > 2 {
		q.problem(404, "No such connection.")
		return
	}
	if len(rest) == 1 {
		if q.get() {
			q.show(a.connRes(c, a.st.entries(acct), a.st.views(acct)))
		}
		return
	}
	action := rest[1]
	switch action {
	case "approve", "share", "rename", "add-note", "end", "remove", "forward", "verify", "policy":
	default:
		q.problem(404, "No such resource.")
		return
	}
	if !q.post() {
		return
	}
	if action == "verify" {
		a.verifyConn(q, c)
		return
	}
	if action == "add-note" {
		a.addNote(q, c)
		return
	}
	noFields := action == "approve" || action == "end" || action == "remove"
	f, ok := q.body(maxBody, noFields)
	if !ok {
		return
	}
	entries := a.st.entries(acct)
	// Read the fields first: a bad field is 422 even where the action is not shown (00 §7).
	var view, petname, side string
	var also, except []string
	var hasView, hasAlso, hasExcept bool
	var policy Policy
	var useView bool
	switch action {
	case "policy":
		var got map[string]any
		got, useView = readPolicy(f, true)
		if !useView && len(f.Errs()) == 0 {
			var bad string
			if policy, bad = policyChange(a.policyOf(c), got); bad != "" {
				f.fail(bad, "Not among the options.")
			}
		}
	case "share":
		view, hasView = f.Text("view", 64, false)
		if view == "" {
			hasView = false
		} else if a.st.view(acct, view) == nil {
			f.fail("view", "No such view.")
		}
		also, hasAlso = f.List("also")
		knownIDs(f, "also", also, entries)
		except, hasExcept = f.List("except")
		knownIDs(f, "except", except, entries)
	case "rename":
		petname, _ = f.Text("petname", 80, false)
	case "forward":
		side, _ = f.Text("side", 2048, true)
		if side != "" && !f.has("side") {
			if err := checkURL(side, a.dev, false); err != nil {
				f.fail("side", "Not a URL that may be used: "+err.Error()+".")
			}
		}
	}
	if errs := f.Errs(); len(errs) > 0 {
		q.invalid(errs)
		return
	}
	if !a.shown(c, action) {
		q.problem(409, "This connection does not offer "+action+" now.")
		return
	}
	views := a.st.views(acct)
	switch action {
	case "approve":
		c.State = "active"
		a.st.putConn(c)
		a.touched(acct)
	case "share":
		if hasView {
			c.View = view
		}
		if hasAlso {
			c.Also = also
		}
		if hasExcept {
			c.Except = except
		}
		a.st.putConn(c)
		a.touched(acct)
	case "rename":
		c.Petname = petname
		a.st.putConn(c)
	case "policy":
		if useView {
			c.Policy = nil
		} else {
			c.Policy = &policy
		}
		a.st.putConn(c)
		a.touched(acct)
	case "end":
		a.endMine(c, true)
	case "remove":
		if c.ended() && c.Forward == "" {
			a.st.bury(c.Secret)
		}
		a.dropJobs(c)
		a.forgetMessages(c)
		a.st.deleteConn(acct, c.ID)
		q.none(list)
		return
	case "forward":
		c.Forward = side
		a.dropJobs(c)
		a.st.putConn(c)
	}
	q.changed(a.connRes(c, entries, views), "")
}

func (a *App) dropJobs(c *Conn) {
	for _, k := range []string{"check", "fetch", "changed", "end", "moved", "deliver", "deliver-signal"} {
		a.st.deleteJobs(k, c.Account, c.ID)
	}
}

// endMine ends my side of a connection (10 §6). With tell, the peer is posted end.
func (a *App) endMine(c *Conn, tell bool) {
	c.State = "ended"
	c.Inbox = nil
	a.dropJobs(c)
	a.st.putConn(c)
	a.endMessages(c)
	if tell && c.Peer != "" && !c.OneSided {
		a.addJob(&Job{Kind: "end", Account: c.Account, Conn: c.ID, Target: c.Peer, Due: now()})
	}
}

// ---------------------------------------------------------------------------------------------
// Export and import (12 §8)

func (a *App) exportDump(acct *Account) Obj {
	d := Obj{{"type", "export"}, {"exported", rfc(now())}, {"name", acct.OwnerName}}
	if ks := a.st.ownerKeys(acct.Name); ks != nil {
		d.Put("keys", ks.JWS)
	}
	ents := []Obj{}
	for _, e := range a.st.entries(acct.Name) {
		o := Obj{{"id", e.ID}, {"property", e.Property}, {"value", e.jsonValue()}}
		o.Add("label", e.Label)
		ents = append(ents, o)
	}
	d.Put("entries", ents)
	views := []Obj{}
	for _, v := range a.st.views(acct.Name) {
		views = append(views, Obj{{"id", v.ID}, {"name", v.Name}, {"entries", IDs(v.Entries)}})
	}
	d.Put("views", views)
	conns := []Obj{}
	all := a.st.conns(acct.Name)
	for i := len(all) - 1; i >= 0; i-- { // oldest first
		c := all[i]
		if c.ended() || c.Forward != "" {
			continue
		}
		o := Obj{{"id", c.ID}, {"state", c.State}, {"name", c.Name}}
		o.Add("petname", c.Petname)
		o.Put("view", c.View)
		o.Put("also", IDs(c.Also))
		o.Put("except", IDs(c.Except))
		o.Put("one-sided", c.OneSided)
		o.Put("side", a.sideURL(c.Secret))
		if !c.OneSided {
			o.Add("peer", c.Peer)
		}
		o.Put("created", rfc(c.Created))
		if len(c.Was) > 0 {
			o.Put("was", IDs(c.Was))
		}
		t := Obj{{"name", c.Theirs.Name}}
		t.Add("note", c.Theirs.Note)
		t.Add("card", c.Theirs.Card)
		t.Add("fetched", rfc(c.Theirs.Fetched))
		keys := theirsKeys(c)
		if keys != nil {
			t.Put("keys", keys)
		}
		o.Put("theirs", t)
		if keys != nil {
			o.Put("verified", verifiedOf(c))
		}
		if len(c.Notes) > 0 {
			notes := []Obj{}
			for _, n := range c.Notes {
				no := Obj{{"id", n.ID}, {"property", n.Property}, {"value", n.entry().jsonValue()}}
				no.Add("label", n.Label)
				no.Add("from", n.From)
				no.Put("at", rfc(n.At))
				notes = append(notes, no)
			}
			o.Put("notes", notes)
		}
		conns = append(conns, o)
	}
	d.Put("connections", conns)
	if vs := a.st.vouches(acct.Name); len(vs) > 0 {
		out := []Obj{}
		for _, v := range vs {
			out = append(out, Obj{{"id", v.ID}, {"chain", IDs(v.Chain)}, {"views", IDs(v.Views)}})
		}
		d.Put("vouches", out)
	}
	return d
}

var idRe = regexp.MustCompile(`^[A-Za-z0-9_-]{1,64}$`)

type dumpEntry struct {
	ID, Property, Label string
	Value               any
}

func (a *App) importDump(q *Q) {
	acct := q.acct.Name
	f, ok := q.body(4194304+65536, false)
	if !ok {
		return
	}
	data, present := f.JSON("data", 4194304)
	if !present && !f.has("data") {
		f.fail("data", "Required.")
	}
	if errs := f.Errs(); len(errs) > 0 {
		q.invalid(errs)
		return
	}
	if len(a.st.entries(acct)) > 0 || len(a.st.allConns(acct)) > 0 {
		q.problem(409, "Import is for an owner with no entries and no connections.")
		return
	}
	d, detail := parseDump(data, a.dev)
	if d == nil {
		q.invalidField("data", detail)
		return
	}
	t := now()
	for _, i := range a.st.invites(acct) {
		if i.live(t) {
			i.Revoked = true
			a.st.putInvite(i)
		}
	}
	for _, v := range a.st.views(acct) {
		a.st.deleteView(acct, v.ID)
	}
	ids := map[string]string{}
	claim := func(old string) string {
		if n, ok := ids[old]; ok {
			return n
		}
		n := old
		if !a.st.claimID(acct, old) {
			n = a.st.newID(acct)
		}
		ids[old] = n
		return n
	}
	mapList := func(list []string) []string {
		out := []string{}
		for _, s := range list {
			out = append(out, ids[s])
		}
		return out
	}
	a.st.setOwnerName(acct, d.name)
	for _, e := range d.entries {
		e.ID = claim(e.ID)
		a.st.putEntry(acct, e)
	}
	for _, v := range d.views {
		v.ID = claim(v.ID)
		v.Entries = mapList(v.Entries)
		a.st.putView(acct, v)
	}
	if d.keys != nil {
		// 12 §8: a key set already published here stays when it is the dump's root with a
		// higher seq; otherwise the dump's is served at once.
		held := a.st.ownerKeys(acct)
		if !(held != nil && held.RootText == d.keys.RootText && held.Seq > d.keys.Seq) {
			a.st.setOwnerJWS(acct, d.keys.JWS)
		}
	}
	for _, v := range a.st.vouches(acct) {
		a.st.deleteVouch(acct, v.ID)
	}
	for i, v := range d.vouches {
		if a.st.claimID(acct, v.ID) {
			ids[v.ID] = v.ID
		} else {
			ids[v.ID] = a.st.newVouchID(acct)
		}
		v.ID = ids[v.ID]
		v.Pos = i + 1
		v.Views = mapList(v.Views)
		a.st.putVouch(acct, v)
	}
	for _, c := range d.conns {
		c.Account = acct
		c.ID = claim(c.ID)
		c.View = ids[c.View]
		c.Also = mapList(c.Also)
		c.Except = mapList(c.Except)
		c.Secret = secret()
		c.Checked = true
		for _, n := range c.Notes {
			if !a.st.claimID(acct, n.ID) {
				n.ID = a.st.newID(acct)
			}
		}
		a.st.putConn(c)
		c.Shown = a.sideShown(c)
		a.st.putConn(c)
		if c.Peer != "" && !c.OneSided {
			a.addJob(&Job{Kind: "moved", Account: acct, Conn: c.ID, Due: now(), Until: now() + 7*86400})
			a.addJob(&Job{Kind: "fetch", Account: acct, Conn: c.ID, Due: now() + 1})
		}
	}
	q.changed(a.ownerRes(a.fresh(q)), "")
}

type dump struct {
	name    string
	entries []*Entry
	views   []*View
	conns   []*Conn
	keys    *KeySet
	vouches []*Vouch
}

// parseDump checks an export dump (schemas/export.json). It gives the dump, or nil and why.
func parseDump(v any, dev bool) (*dump, string) {
	m, ok := v.(map[string]any)
	if !ok || m["type"] != "export" {
		return nil, "Not an export dump."
	}
	d := &dump{}
	d.name, _ = m["name"].(string)
	d.name = strings.TrimSpace(d.name)
	if d.name == "" || len([]rune(d.name)) > 80 {
		return nil, "The dump's name is missing or too long."
	}
	str := func(o map[string]any, k string) string { s, _ := o[k].(string); return s }
	strs := func(o map[string]any, k string) ([]string, bool) {
		raw, present := o[k]
		if !present {
			return []string{}, true
		}
		arr, ok := raw.([]any)
		if !ok {
			return nil, false
		}
		out := []string{}
		for _, it := range arr {
			s, ok := it.(string)
			if !ok {
				return nil, false
			}
			out = append(out, s)
		}
		return out, true
	}
	entries := map[string]bool{}
	ents, ok := m["entries"].([]any)
	if !ok {
		return nil, "The dump has no entries list."
	}
	for _, it := range ents {
		o, ok := it.(map[string]any)
		if !ok {
			return nil, "An entry is not an object."
		}
		e := &Entry{ID: str(o, "id"), Property: str(o, "property"), Label: str(o, "label"), Adr: map[string]string{}}
		if !idRe.MatchString(e.ID) || entries[e.ID] || !propName.MatchString(e.Property) || len([]rune(e.Label)) > 40 {
			return nil, "An entry has a bad id, property or label."
		}
		if e.Property == "adr" {
			parts, ok := o["value"].(map[string]any)
			if !ok {
				return nil, "An address entry's value is not an object."
			}
			for _, p := range adrParts {
				if s, ok := parts[p].(string); ok && s != "" {
					e.Adr[p] = s
				}
			}
			if adrLine(e.Adr) == "" {
				return nil, "An address entry has no parts."
			}
		} else {
			e.Value = str(o, "value")
			if e.Value == "" || len([]rune(e.Value)) > 1024 {
				return nil, "An entry has no value."
			}
		}
		entries[e.ID] = true
		d.entries = append(d.entries, e)
	}
	views := map[string]bool{}
	vs, ok := m["views"].([]any)
	if !ok {
		return nil, "The dump has no views list."
	}
	for _, it := range vs {
		o, ok := it.(map[string]any)
		if !ok {
			return nil, "A view is not an object."
		}
		v := &View{ID: str(o, "id"), Name: str(o, "name")}
		ids, ok := strs(o, "entries")
		if !idRe.MatchString(v.ID) || views[v.ID] || entries[v.ID] || v.Name == "" || !ok {
			return nil, "A view has a bad id, name or entries."
		}
		for _, id := range ids {
			if !entries[id] {
				return nil, "A view refers to an entry the dump does not hold."
			}
		}
		v.Entries = ids
		views[v.ID] = true
		d.views = append(d.views, v)
	}
	cs, ok := m["connections"].([]any)
	if !ok {
		return nil, "The dump has no connections list."
	}
	seen := map[string]bool{}
	for _, it := range cs {
		o, ok := it.(map[string]any)
		if !ok {
			return nil, "A connection is not an object."
		}
		c := &Conn{ID: str(o, "id"), State: str(o, "state"), Name: str(o, "name"), Petname: str(o, "petname"),
			View: str(o, "view"), Peer: str(o, "peer")}
		c.OneSided, _ = o["one-sided"].(bool)
		if !idRe.MatchString(c.ID) || seen[c.ID] || entries[c.ID] || views[c.ID] {
			return nil, "A connection has a bad id."
		}
		seen[c.ID] = true
		if c.State != "pending" && c.State != "active" {
			return nil, "A connection's state is not pending or active."
		}
		if c.Name == "" || len([]rune(c.Name)) > 80 || len([]rune(c.Petname)) > 80 {
			return nil, "A connection's name is missing or too long."
		}
		if !views[c.View] {
			return nil, "A connection refers to a view the dump does not hold."
		}
		var ok1, ok2, ok3 bool
		c.Also, ok1 = strs(o, "also")
		c.Except, ok2 = strs(o, "except")
		was, ok3 := strs(o, "was")
		if !ok1 || !ok2 || !ok3 {
			return nil, "A connection has a bad list."
		}
		for _, id := range append(append([]string{}, c.Also...), c.Except...) {
			if !entries[id] {
				return nil, "A connection refers to an entry the dump does not hold."
			}
		}
		side := str(o, "side")
		if side == "" || checkURL(side, dev, false) != nil {
			return nil, "A connection has no side URL."
		}
		if c.OneSided {
			c.Peer = ""
		} else if c.Peer != "" && checkURL(c.Peer, dev, false) != nil {
			return nil, "A connection's peer is not a URL that may be fetched."
		}
		c.Was = append([]string{side}, was...)
		if t, ok := parseRFC(str(o, "created")); ok {
			c.Created = t
		} else {
			c.Created = now()
		}
		if th, ok := o["theirs"].(map[string]any); ok {
			c.Theirs.Name = cut(str(th, "name"), 80)
			c.Theirs.Note = cut(str(th, "note"), 240)
			if card, present := th["card"]; present {
				c.Theirs.Card = validCard(card)
			}
			if t, ok := parseRFC(str(th, "fetched")); ok {
				c.Theirs.Fetched = t
			}
			// Level 2 (12 §8): the key sets held of the peer, each checked as on the wire.
			if raw, present := th["keys"]; present {
				held, ok := raw.(map[string]any)
				if !ok || str(held, "jws") == "" {
					return nil, "connection " + c.ID + ": theirs.keys holds a jws"
				}
				for _, name := range []string{"jws", "conflict", "offered"} {
					if v, present := held[name]; present {
						if _, err := readKeySet(v); err != nil {
							return nil, "connection " + c.ID + ": theirs.keys." + name + ": the key set fails 20, section 7.3: " + refusedReason(err)
						}
					}
				}
				verified := "no"
				if v, present := o["verified"]; present {
					verified, _ = v.(string)
				}
				if !verifiedValue(verified) {
					return nil, "connection " + c.ID + ": verified is no, safety-number or in-person"
				}
				c.PeerKeys = &PeerKeys{JWS: str(held, "jws"), Conflict: str(held, "conflict"), Offered: str(held, "offered")}
				c.Verified = verified
			}
		}
		if raw, present := o["notes"]; present {
			notes, why := parseNotes(raw, "connection "+c.ID)
			if why != "" {
				return nil, why
			}
			c.Notes = notes
		}
		d.conns = append(d.conns, c)
	}
	// The owner's key set, and the vouches, each checked as add does.
	var mine *KeySet
	if raw, present := m["keys"]; present {
		ks, err := readKeySet(raw)
		if err != nil {
			return nil, "keys: the key set fails 20, section 7.3: " + refusedReason(err)
		}
		mine = ks
		d.keys = ks
	}
	if raw, present := m["vouches"]; present {
		list, ok := raw.([]any)
		if !ok || len(list) > mostVouches {
			return nil, "vouches: a list of at most 8"
		}
		seenV := map[string]bool{}
		for _, it := range list {
			o, ok := it.(map[string]any)
			id := ""
			if ok {
				id, ok = o["id"].(string)
			}
			if !ok || seenV[id] {
				return nil, "a vouch without a unique id"
			}
			seenV[id] = true
			if mine == nil {
				return nil, "vouch " + id + ": a vouch needs the dump's keys"
			}
			if _, err := vouchShape(o["chain"], mine.RootKid); err != nil {
				return nil, "vouch " + id + ": the chain fails 21, section 4.3: " + refusedReason(err)
			}
			vids, ok := strs(o, "views")
			if _, present := o["views"]; !present {
				ok = false
			}
			for _, x := range vids {
				ok = ok && views[x]
			}
			if !ok {
				return nil, "vouch " + id + ": refers to a view the dump does not hold"
			}
			v := &Vouch{ID: id, Views: []string{}}
			for _, s := range o["chain"].([]any) {
				v.Chain = append(v.Chain, s.(string))
			}
			for _, x := range vids {
				if !contains(v.Views, x) {
					v.Views = append(v.Views, x)
				}
			}
			d.vouches = append(d.vouches, v)
		}
	}
	return d, ""
}

func (a *App) sideJSON(c *Conn) []byte {
	b, _ := json.Marshal(a.sideRes(c))
	return b
}
