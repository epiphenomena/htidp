package main

import "regexp"

// Notes on a connection (12 §7): the owner's alone. Nothing here touches a side, its ETag or a
// peer, so no change is posted and the side's hash is left as it was.

const maxNotes = 100 // on one connection

// messageID is the form of a reply's id (30 §4), which a note's from names.
var messageID = regexp.MustCompile(`^[A-Za-z0-9_-]{22,64}$`)

// entry is the note as an entry, for the value and the checks they share.
func (n *Note) entry() *Entry {
	adr := map[string]string{}
	for k, v := range n.Adr {
		adr[k] = v
	}
	return &Entry{ID: n.ID, Property: n.Property, Value: n.Value, Adr: adr, Label: n.Label}
}

// setEntry takes the value and label of e.
func (n *Note) setEntry(e *Entry) {
	n.Value, n.Adr, n.Label = "", nil, e.Label
	if n.Property == "adr" {
		n.Adr = map[string]string{}
		for _, p := range adrParts {
			if v := e.Adr[p]; v != "" {
				n.Adr[p] = v
			}
		}
	} else {
		n.Value = e.Value
	}
}

func (c *Conn) note(id string) *Note {
	for _, n := range c.Notes {
		if n.ID == id {
			return n
		}
	}
	return nil
}

// addNote is add-note on a connection. The request is already a POST.
func (a *App) addNote(q *Q, c *Conn) {
	f, ok := q.body(maxBody, false)
	if !ok {
		return
	}
	e := readNewEntry(f)
	from, _ := f.Text("from", 64, false)
	if from != "" && !messageID.MatchString(from) {
		f.fail("from", "A message id: 22 to 64 characters of A-Z a-z 0-9 _ -.")
	}
	if errs := f.Errs(); len(errs) > 0 {
		q.invalid(errs)
		return
	}
	if !a.shown(c, "add-note") {
		q.problem(409, "This connection does not offer add-note now.")
		return
	}
	if len(c.Notes) >= maxNotes {
		q.problem(409, "A connection holds at most 100 notes.")
		return
	}
	n := &Note{ID: a.st.newID(c.Account), Property: e.Property, From: from, At: now()}
	n.setEntry(e)
	c.Notes = append(c.Notes, n)
	a.st.putConn(c)
	q.created(a.noteRes(c, n), a.ownerURL(c.Account)+"/connections/"+c.ID)
}

// notePath is under /o/<account>/connections/<id>/notes/<note>.
func (a *App) notePath(q *Q, c *Conn, rest []string) {
	n := c.note(rest[0])
	if n == nil || len(rest) > 2 || (len(rest) == 2 && rest[1] != "update" && rest[1] != "remove") {
		q.problem(404, "No such note.")
		return
	}
	if len(rest) == 1 {
		if q.get() {
			q.show(a.noteRes(c, n))
		}
		return
	}
	if !q.post() {
		return
	}
	connURL := a.ownerURL(c.Account) + "/connections/" + c.ID
	if rest[1] == "remove" {
		if _, ok := q.body(maxBody, true); !ok {
			return
		}
		if c.Forward != "" {
			q.problem(409, "This note does not offer remove now.")
			return
		}
		kept := []*Note{}
		for _, x := range c.Notes {
			if x.ID != n.ID {
				kept = append(kept, x)
			}
		}
		c.Notes = kept
		a.st.putConn(c)
		q.none(connURL)
		return
	}
	f, ok := q.body(maxBody, false)
	if !ok {
		return
	}
	e := n.entry()
	changeEntry(f, e)
	if errs := f.Errs(); len(errs) > 0 {
		q.invalid(errs)
		return
	}
	if c.Forward != "" {
		q.problem(409, "This note does not offer update now.")
		return
	}
	n.setEntry(e)
	a.st.putConn(c)
	q.changed(a.noteRes(c, n), connURL)
}

// parseNotes checks a connection's notes in an export dump (12 §8), each as add-note checks
// it. It gives the notes with the dump's ids, or why they fail.
func parseNotes(raw any, where string) ([]*Note, string) {
	list, ok := raw.([]any)
	if !ok || len(list) > maxNotes {
		return nil, where + ": notes is a list of at most 100"
	}
	out := []*Note{}
	seen := map[string]bool{}
	for _, it := range list {
		o, ok := it.(map[string]any)
		id := ""
		if ok {
			id, ok = o["id"].(string)
		}
		if !ok || seen[id] {
			return nil, where + ": a note without a unique id"
		}
		seen[id] = true
		at := where + ", note " + id
		prop, ok := o["property"].(string)
		if !ok || len([]rune(prop)) > 64 {
			return nil, at + ": no property"
		}
		n := &Note{ID: id, Property: prop}
		if prop == "adr" {
			parts, ok := o["value"].(map[string]any)
			if !ok {
				return nil, at + ": an address is an object of parts of at most 200 characters"
			}
			n.Adr = map[string]string{}
			for k, v := range parts {
				s, ok := v.(string)
				if !ok || !contains(adrParts, k) || len([]rune(s)) > 200 {
					return nil, at + ": an address is an object of parts of at most 200 characters"
				}
				if s != "" {
					n.Adr[k] = s
				}
			}
		} else {
			v, ok := o["value"].(string)
			if !ok || len([]rune(v)) > 1024 {
				return nil, at + ": the value is a string of at most 1024 characters"
			}
			n.Value = v
		}
		if raw, present := o["label"]; present {
			l, ok := raw.(string)
			if !ok || len([]rune(l)) < 1 || len([]rune(l)) > 40 {
				return nil, at + ": a label is 1 to 40 characters"
			}
			n.Label = l
		}
		if why := entryRule(n.entry()); why != "" {
			return nil, at + ": " + why
		}
		if raw, present := o["from"]; present {
			s, ok := raw.(string)
			if !ok || !messageID.MatchString(s) {
				return nil, at + ": from is a message id"
			}
			n.From = s
		}
		s, _ := o["at"].(string)
		t, ok := parseRFC(s)
		if !ok {
			return nil, at + ": at is a time"
		}
		n.At = t
		out = append(out, n)
	}
	return out, ""
}

// entryRule is the 422 rules of add-entry (12 §4) for an entry already read: the field at
// fault and why, or "".
func entryRule(e *Entry) string {
	if !propName.MatchString(e.Property) {
		return "property: lower-case letters, digits and hyphens, starting with a letter"
	}
	if e.Property == "adr" {
		if adrLine(e.Adr) == "" {
			return "street-address: an address needs at least one part"
		}
		return ""
	}
	if e.Value == "" {
		return "value: required"
	}
	if d := valueRule(e.Property, e.Value); d != "" {
		return "value: " + d
	}
	return ""
}
