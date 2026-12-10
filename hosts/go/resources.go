package main

import "strings"

// Builders for every resource type. Each takes what it shows and gives one Res, which both
// forms read.

func (a *App) entryOpts(entries []*Entry) []Opt {
	opts := []Opt{}
	for _, e := range entries {
		opts = append(opts, Opt{e.ID, e.optionLabel()})
	}
	return opts
}

func (a *App) viewOpts(views []*View) []Opt {
	opts := []Opt{}
	for _, v := range views {
		opts = append(opts, Opt{v.ID, v.Name})
	}
	return opts
}

func (a *App) ownerRes(acct *Account) *Res {
	o := a.ownerURL(acct.Name)
	r := &Res{Type: "owner", Title: acct.OwnerName}
	r.Members.Put("name", acct.OwnerName)
	d := a.digestOf(acct.Name)
	r.Members.Put("digest-times", IDs(d.Times))
	r.Members.Put("zone", d.Zone)
	r.Links = []Link{{"self", o, ""}, {"card", o + "/card", "Card"}, {"views", o + "/views", "Views"},
		{"invites", o + "/invites", "Invites"}, {"connections", o + "/connections", "Contacts"},
		{"keys", o + "/keys", "Keys"}, {"vouches", o + "/vouches", "Vouches"},
		{"requests", o + "/requests", "Requests"}, {"contact-form", o + "/contact-form", "Contact form"},
		{"pushes", o + "/pushes", "Devices"}, {"events", o + "/events", "Events"},
		{"ice-servers", o + "/ice-servers", "Relay servers"}}
	hours := []Opt{}
	for _, h := range digestHours {
		hours = append(hours, Opt{h, h})
	}
	r.Actions = []*Action{
		{Name: "update", Href: o + "/update", Prefill: true, Fields: []*Field{req(text("name", "Your name", 80))}},
		{Name: "digest", Href: o + "/digest", Prefill: true, Fields: []*Field{listField("digest-times", "Digest times", hours), text("zone", "Time zone", 64)}},
		{Name: "export", Href: o + "/export"},
		{Name: "import", Href: o + "/import", Fields: []*Field{req(&Field{Name: "data", Type: "json", Max: 4194304, Label: "Export file"})}},
	}
	return r
}

func addEntryFields() []*Field {
	fs := []*Field{req(text("property", "Property", 64)), text("value", "Value", 1024), text("label", "Label", 40)}
	for _, p := range adrParts {
		fs = append(fs, text(p, adrLabel[p], 200))
	}
	return fs
}

var adrLabel = map[string]string{"street-address": "Street", "locality": "Town or city", "region": "Region",
	"postal-code": "Postal code", "country-name": "Country"}

func (a *App) entryRes(acct string, e *Entry) *Res {
	self := a.ownerURL(acct) + "/card/" + e.ID
	r := &Res{Type: "owner-entry", Title: e.optionLabel()}
	r.Members.Put("id", e.ID)
	r.Members.Put("property", e.Property)
	r.Members.Put("value", e.jsonValue())
	r.Members.Add("label", e.Label)
	r.Links = []Link{{"self", self, ""}}
	r.Actions = []*Action{{Name: "update", Href: self + "/update", Prefill: true, Fields: entryUpdateFields(e.Property)},
		{Name: "remove", Href: self + "/remove"}}
	return r
}

// entryUpdateFields are the fields of update on an entry or a note with this property.
func entryUpdateFields(prop string) []*Field {
	if prop != "adr" {
		return []*Field{text("value", "Value", 1024), text("label", "Label", 40)}
	}
	fs := []*Field{text("label", "Label", 40)}
	for _, p := range adrParts {
		fs = append(fs, text(p, adrLabel[p], 200))
	}
	return fs
}

// adrGroup puts the address parts of add-entry and add-note in a fieldset on the page, as the
// Python host's page does.
var adrGroup = []Group{{Legend: "Address (for adr only)", Names: adrParts}}

// addNoteFields are add-entry's, and the id of the reply a note came from (12 §7).
func addNoteFields() []*Field {
	return append(addEntryFields(), text("from", "From reply", 64))
}

// noteRes is a note on a connection (12 §7). A forwarded connection's notes show no actions.
func (a *App) noteRes(c *Conn, n *Note) *Res {
	self := a.ownerURL(c.Account) + "/connections/" + c.ID + "/notes/" + n.ID
	e := n.entry()
	r := &Res{Type: "owner-note", Title: e.optionLabel()}
	r.Members.Put("id", n.ID)
	r.Members.Put("property", n.Property)
	r.Members.Put("value", e.jsonValue())
	r.Members.Add("label", n.Label)
	r.Members.Add("from", n.From)
	r.Members.Put("at", rfc(n.At))
	r.Links = []Link{{"self", self, ""}}
	if c.Forward == "" {
		r.Actions = []*Action{{Name: "update", Href: self + "/update", Prefill: true, Fields: entryUpdateFields(n.Property),
			Disclose: "Edit"}, {Name: "remove", Href: self + "/remove"}}
	}
	return r
}

func (a *App) cardRes(acct string, entries []*Entry) *Res {
	o := a.ownerURL(acct)
	r := &Res{Type: "owner-card", Title: "Card"}
	items := []*Res{}
	for _, e := range entries {
		items = append(items, a.entryRes(acct, e))
	}
	r.Members.Put("entries", items)
	r.Links = []Link{{"self", o + "/card", ""}, {"owner", o, ""}}
	r.Actions = []*Action{{Name: "add-entry", Href: o + "/card/add-entry", Fields: addEntryFields(), Groups: adrGroup}}
	return r
}

func (a *App) viewRes(acct string, v *View, entries []*Entry) *Res {
	self := a.ownerURL(acct) + "/views/" + v.ID
	r := &Res{Type: "owner-view", Title: v.Name}
	r.Members.Put("id", v.ID)
	r.Members.Put("name", v.Name)
	r.Members.Put("entries", IDs(v.Entries))
	policyMembers(&r.Members, a.viewPolicy(acct, v.ID))
	r.Links = []Link{{"self", self, ""}}
	r.Actions = []*Action{
		{Name: "update", Href: self + "/update", Prefill: true, Fields: []*Field{text("name", "Name", 40), listField("entries", "Entries", a.entryOpts(entries))}},
		{Name: "policy", Href: self + "/policy", Prefill: true, Fields: policyFields(false)},
		{Name: "remove", Href: self + "/remove"},
	}
	return r
}

func (a *App) viewsRes(acct string, views []*View, entries []*Entry) *Res {
	o := a.ownerURL(acct)
	r := &Res{Type: "owner-views", Title: "Views"}
	items := []*Res{}
	for _, v := range views {
		s := &Res{Type: "owner-view-summary", Title: v.Name}
		s.Members.Put("id", v.ID)
		s.Members.Put("name", v.Name)
		s.Members.Put("entries", IDs(v.Entries))
		s.Links = []Link{{"self", o + "/views/" + v.ID, ""}}
		items = append(items, s)
	}
	r.Members.Put("views", items)
	r.Links = []Link{{"self", o + "/views", ""}, {"owner", o, ""}}
	r.Actions = []*Action{{Name: "create", Href: o + "/views/create",
		Fields: []*Field{req(text("name", "Name", 40)), listField("entries", "Entries", a.entryOpts(entries))}}}
	return r
}

func (a *App) inviteOwnerRes(i *Invite) *Res {
	self := a.ownerURL(i.Account) + "/invites/" + i.ID
	r := &Res{Type: "owner-invite", Title: "Invite " + i.ID}
	r.Members.Put("id", i.ID)
	r.Members.Put("url", a.inviteURL(i.Secret))
	r.Members.Put("name", i.Name)
	r.Members.Add("note", i.Note)
	r.Members.Put("view", i.View)
	r.Members.Put("review", i.Review)
	r.Members.Put("uses-left", i.UsesLeft)
	r.Members.Put("expires", rfc(i.Expires))
	r.Members.Put("created", rfc(i.Created))
	r.Links = []Link{{"self", self, ""}}
	r.Actions = []*Action{{Name: "revoke", Href: self + "/revoke"}}
	return r
}

func (a *App) invitesRes(acct string, invites []*Invite, views []*View) *Res {
	o := a.ownerURL(acct)
	r := &Res{Type: "owner-invites", Title: "Invites"}
	items := []*Res{}
	t := now()
	for _, i := range invites {
		if i.live(t) {
			items = append(items, a.inviteOwnerRes(i))
		}
	}
	r.Members.Put("invites", items)
	r.Links = []Link{{"self", o + "/invites", ""}, {"owner", o, ""}}
	r.Actions = []*Action{{Name: "create", Href: o + "/invites/create", Fields: []*Field{
		req(choice("view", "View", a.viewOpts(views))),
		text("name", "Name on the invite", 80),
		{Name: "uses", Type: "integer", Max: 1000, Label: "Uses"},
		{Name: "expires", Type: "integer", Max: 2592000, Label: "Open for (seconds)"},
		long(text("note", "Note", 240)),
		{Name: "review", Type: "boolean", Label: "Approve each connection"},
	}}}
	return r
}

func (c *Conn) ended() bool { return c.State == "ended" }

// connLinks are the links of a connection and of its summary (12 §7).
func (a *App) connLinks(c *Conn) []Link {
	links := []Link{{"self", a.ownerURL(c.Account) + "/connections/" + c.ID, ""}}
	if !c.ended() {
		links = append(links, Link{"side", a.sideURL(c.Secret), ""})
		if c.Peer != "" {
			links = append(links, Link{"peer", c.Peer, ""})
		}
	}
	return links
}

func connTitle(c *Conn) string {
	if c.Petname != "" {
		return c.Petname
	}
	if c.Theirs.Name != "" {
		return c.Theirs.Name
	}
	return "Connection " + c.ID
}

func (a *App) connSummary(c *Conn) *Res {
	r := &Res{Type: "owner-connection-summary", Title: connTitle(c)}
	r.Members.Put("id", c.ID)
	r.Members.Put("state", c.State)
	r.Members.Put("one-sided", c.OneSided)
	r.Members.Add("petname", c.Petname)
	t := Obj{}
	if !c.OneSided {
		t.Add("state", c.Theirs.State)
	}
	t.Put("name", c.Theirs.Name)
	t.Add("note", c.Theirs.Note)
	if c.Theirs.Card != nil {
		t.Add("summary", summaryLine(c.Theirs.Card, ""))
		t.Add("photo", firstPhoto(c.Theirs.Card))
	}
	if _, ok := t.Get("summary"); !ok && c.Theirs.Note != "" {
		t.Add("summary", summaryLine(nil, c.Theirs.Note))
	}
	t.Add("fetched", rfc(c.Theirs.Fetched))
	r.Members.Put("theirs", t)
	if c.heldKeys() != nil {
		r.Members.Put("verified", verifiedOf(c))
	}
	if len(c.Was) > 0 {
		r.Members.Put("was", IDs(c.Was))
	}
	r.Links = a.connLinks(c)
	return r
}

func (a *App) connRes(c *Conn, entries []*Entry, views []*View) *Res {
	self := a.ownerURL(c.Account) + "/connections/" + c.ID
	r := &Res{Type: "owner-connection", Title: connTitle(c),
		Sections: []Section{{Heading: "Notes", Member: "notes", Action: "add-note"}}}
	r.Members.Put("id", c.ID)
	r.Members.Put("state", c.State)
	r.Members.Put("name", c.Name)
	t := Obj{}
	if !c.OneSided {
		t.Add("state", c.Theirs.State)
	}
	t.Put("name", c.Theirs.Name)
	t.Add("note", c.Theirs.Note)
	t.Add("card", c.Theirs.Card)
	t.Add("fetched", rfc(c.Theirs.Fetched))
	keyed := c.heldKeys() != nil
	if keyed {
		t.Put("keys", theirsKeys(c))
		if len(c.PeerKeys.Vouches) > 0 {
			t.Put("vouches", c.PeerKeys.Vouches)
		}
	}
	r.Members.Put("theirs", t)
	if keyed {
		r.Members.Put("verified", verifiedOf(c))
		r.Members.Add("safety-number", a.safetyNumberOf(c))
	}
	r.Members.Add("petname", c.Petname)
	r.Members.Put("view", c.View)
	r.Members.Put("also", IDs(c.Also))
	r.Members.Put("except", IDs(c.Except))
	r.Members.Put("one-sided", c.OneSided)
	r.Members.Put("created", rfc(c.Created))
	if len(c.Was) > 0 {
		r.Members.Put("was", IDs(c.Was))
	}
	if !c.OneSided {
		if c.Policy != nil {
			r.Members.Put("policy", "own")
		} else {
			r.Members.Put("policy", "view")
		}
		policyMembers(&r.Members, a.policyOf(c))
	}
	if len(c.Notes) > 0 {
		notes := []*Res{}
		for _, n := range c.Notes {
			notes = append(notes, a.noteRes(c, n))
		}
		r.Members.Put("notes", notes)
	}
	r.Links = a.connLinks(c)
	if !c.OneSided {
		r.Links = append(r.Links, Link{"messages", self + "/messages", "Messages"})
	}
	rename := &Action{Name: "rename", Href: self + "/rename", Prefill: true, Fields: []*Field{text("petname", "Your name for them", 80)}}
	if c.Forward != "" {
		r.Actions = []*Action{rename, {Name: "remove", Href: self + "/remove"}}
		return r
	}
	live := c.State == "pending" || c.State == "active"
	if c.State == "pending" {
		r.Actions = append(r.Actions, &Action{Name: "approve", Href: self + "/approve"})
	}
	if live {
		eo := a.entryOpts(entries)
		r.Actions = append(r.Actions, &Action{Name: "share", Href: self + "/share", Fields: []*Field{
			choice("view", "View", a.viewOpts(views)), listField("also", "Also shown", eo), listField("except", "Never shown", eo)}})
	}
	if !c.ended() && !c.OneSided {
		r.Actions = append(r.Actions, &Action{Name: "policy", Href: self + "/policy", Prefill: true, Fields: policyFields(true)})
	}
	r.Actions = append(r.Actions, rename, &Action{Name: "add-note", Href: self + "/add-note", Fields: addNoteFields(),
		Groups: adrGroup})
	if !c.ended() && !c.OneSided {
		r.Actions = append(r.Actions, &Action{Name: "refresh", Href: self + "/refresh"})
	}
	if !c.ended() && keyed {
		r.Actions = append(r.Actions, &Action{Name: "verify", Href: self + "/verify", Fields: verifyFields(c)})
	}
	if live {
		r.Actions = append(r.Actions, &Action{Name: "end", Href: self + "/end"})
	}
	if c.ended() {
		r.Actions = append(r.Actions, &Action{Name: "remove", Href: self + "/remove"})
	}
	if live {
		r.Actions = append(r.Actions, &Action{Name: "forward", Href: self + "/forward", Fields: []*Field{req(urlField("side", "New URL of your side"))}})
	}
	return r
}

// shown says whether a connection shows an action now.
func (a *App) shown(c *Conn, action string) bool {
	for _, act := range a.connRes(c, nil, nil).Actions {
		if act.Name == action {
			return true
		}
	}
	return false
}

func (a *App) connsRes(acct string, conns []*Conn, views []*View) *Res {
	o := a.ownerURL(acct)
	r := &Res{Type: "owner-connections", Title: "Contacts"}
	items := []*Res{}
	last := map[string]*Message{}
	for _, m := range a.messagesWhere(`account = ? AND seq = (SELECT max(seq) FROM messages AS n
		WHERE n.account = messages.account AND n.conn = messages.conn)`, acct) {
		last[m.Conn] = m
	}
	for _, c := range conns {
		s := a.connSummary(c)
		if m := last[c.ID]; m != nil {
			s.Members.Put("last-message", Obj{{"seq", m.Seq}, {"at", rfc(m.At)}, {"direction", m.Direction}})
		}
		if !c.OneSided {
			s.Links = append(s.Links, Link{"messages", a.ownerURL(c.Account) + "/connections/" + c.ID + "/messages", ""})
		}
		items = append(items, s)
	}
	r.Members.Put("connections", items)
	r.Links = []Link{{"self", o + "/connections", ""}, {"owner", o, ""}}
	r.Actions = []*Action{{Name: "accept", Href: o + "/connections/accept", Fields: []*Field{
		req(urlField("invite", "Invite URL")), req(choice("view", "What they see", a.viewOpts(views))),
		text("name", "Your name to them", 80), long(text("note", "Note", 240))}}}
	return r
}

// ---------------------------------------------------------------------------------------------
// What other hosts and visitors see.

// sideCard is the card a side shows (11 §6), or nil when the side shows none.
func (a *App) sideCard(c *Conn) Card {
	if c.State != "active" {
		return nil
	}
	var viewEntries []string
	if v := a.st.view(c.Account, c.View); v != nil {
		viewEntries = v.Entries
	}
	return buildCard(a.st.entries(c.Account), chosenIDs(viewEntries, c.Also, c.Except), c.Name)
}

func (a *App) sideRes(c *Conn) *Res {
	self := a.sideURL(c.Secret)
	r := &Res{Type: "connection", Title: c.Name}
	r.Members.Put("state", c.State)
	r.Members.Put("name", c.Name)
	card := a.sideCard(c)
	r.Members.Add("card", card)
	hasPeer := c.Peer != "" && !c.OneSided
	if hasPeer {
		r.Members.Put("peer", digest(c.Peer))
	}
	r.Links = []Link{{"self", self, ""}}
	if card != nil {
		r.Links = append(r.Links, Link{"vcard", self + "/card.vcf", ""})
	}
	r.Links = append(r.Links, a.level2(c.Account).sideLinks(c.View, self)...)
	if a.inboxShown(c) {
		r.Links = append(r.Links, Link{"inbox", self + "/inbox", "Inbox"})
	}
	if hasPeer {
		r.Actions = append(r.Actions, &Action{Name: "changed", Href: self + "/changed"},
			&Action{Name: "moved", Href: self + "/moved", Fields: []*Field{req(urlField("side", "New URL of the other side"))}})
	}
	r.Actions = append(r.Actions, &Action{Name: "end", Href: self + "/end"})
	return r
}

func (a *App) inviteCard(i *Invite) Card {
	if i.Review {
		return Card{"type": []any{"h-card"}, "properties": map[string]any{"name": []any{i.Name}}}
	}
	var viewEntries []string
	if v := a.st.view(i.Account, i.View); v != nil {
		viewEntries = v.Entries
	}
	return buildCard(a.st.entries(i.Account), chosenIDs(viewEntries, nil, nil), i.Name)
}

func (a *App) invitePublicRes(i *Invite) *Res {
	self := a.inviteURL(i.Secret)
	r := &Res{Type: "invite", Title: i.Name}
	r.Members.Put("name", i.Name)
	r.Members.Add("note", i.Note)
	r.Members.Put("expires", rfc(i.Expires))
	r.Members.Put("card", a.inviteCard(i))
	r.Links = []Link{{"self", self, ""}, {"vcard", self + "/card.vcf", ""}}
	r.Actions = []*Action{
		{Name: "connect", Href: self + "/connect", Fields: []*Field{req(urlField("side", "Your side's URL")),
			req(text("name", "Your name", 80)), text("note", "Note", 240),
			{Name: "keys", Type: "json", Max: 16384, NoHTML: true}}},
		{Name: "leave-card", Href: self + "/leave-card", Fields: []*Field{req(text("name", "Your name", 80)),
			{Name: "tel", Type: "text", Max: 32, Label: "Phone", Input: "tel"},
			{Name: "email", Type: "text", Max: 254, Label: "Email", Input: "email"},
			long(text("note", "Note", 240)),
			{Name: "card", Type: "json", Max: 16384, NoHTML: true}}},
	}
	return r
}

// vcardName is the file name of a vCard download: the name, with only safe characters.
func vcardName(name string) string {
	var b strings.Builder
	for _, r := range name {
		switch {
		case r == '"' || r == '\\' || r == '/' || r < ' ' || r == 0x7f:
		case r > 0x7e:
			b.WriteRune('_')
		default:
			b.WriteRune(r)
		}
	}
	s := strings.TrimSpace(b.String())
	if s == "" {
		s = "card"
	}
	return s + ".vcf"
}
