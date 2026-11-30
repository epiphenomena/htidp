package main

import (
	"net/http"
	"strings"
)

// Invites and sides: the secret URLs other hosts and visitors use (10).

func (a *App) invitePath(q *Q, sec string, rest []string) {
	a.mu.Lock()
	defer a.mu.Unlock()
	i := a.st.inviteBySecret(sec)
	if i == nil || len(rest) > 1 {
		q.problem(404, "No such invite.")
		return
	}
	dead := !i.live(now())
	sub := ""
	if len(rest) == 1 {
		sub = rest[0]
	}
	switch sub {
	case "":
		if dead {
			q.problem(410, "This invite is spent, expired or revoked.")
			return
		}
		if !q.get() {
			return
		}
		h := q.w.Header()
		h.Set("Cache-Control", "private, no-cache")
		h.Set("Access-Control-Allow-Origin", "*")
		res := a.invitePublicRes(i)
		q.resource(res, vcard(res.Members.getCard(), i.Name), vcardName(i.Name))
	case "card.vcf":
		if dead {
			q.problem(410, "This invite is spent, expired or revoked.")
			return
		}
		if !q.get() {
			return
		}
		q.w.Header().Set("Cache-Control", "private, no-cache")
		q.w.Header().Set("Content-Disposition", `attachment; filename="`+vcardName(i.Name)+`"`)
		q.raw(200, vcard(a.inviteCard(i), i.Name), "text/vcard; charset=utf-8")
	case "connect":
		a.connect(q, i, dead)
	case "leave-card":
		a.leaveCard(q, i, dead)
	default:
		q.problem(404, "No such resource.")
	}
}

func (o Obj) getCard() Card {
	v, _ := o.Get("card")
	c, _ := v.(Card)
	return c
}

// sideCreated answers 201 with a side, or 303 to it (10 §3 step 3).
func (a *App) sideCreated(q *Q, c *Conn) {
	q.w.Header().Set("Cache-Control", "private, max-age=3600")
	q.created(a.sideRes(c), "")
}

// connect is 10 §3 step 3, in its own order.
func (a *App) connect(q *Q, i *Invite, dead bool) {
	if q.r.Method != http.MethodPost {
		if dead {
			q.problem(410, "This invite is spent, expired or revoked.")
			return
		}
		q.post()
		return
	}
	raw, ok := q.readRaw(maxBody)
	if !ok {
		return
	}
	f, ok := q.parse(raw)
	if !ok {
		return
	}
	side, _ := f.Text("side", 2048, true)
	if side != "" {
		if c := a.st.connByInvitePeer(i.Account, i.ID, side); c != nil {
			if c.ended() {
				q.problem(410, "This connection has ended.")
				return
			}
			a.sideCreated(q, c)
			return
		}
	}
	if dead {
		q.problem(410, "This invite is spent, expired or revoked.")
		return
	}
	// 20 §8.2: 422 for a keys field that fails, then 401 for a connect it does not sign.
	theirKeys, ok := a.connectKeys(q, f, raw, a.inviteURL(i.Secret)+"/connect")
	if !ok {
		return
	}
	if side != "" && !f.has("side") {
		if err := checkURL(side, a.dev, false); err != nil {
			f.fail("side", "Not a URL that may be fetched: "+err.Error()+".")
		}
	}
	name, _ := f.Text("name", 80, true)
	note, _ := f.Text("note", 240, false)
	f.JSON("keys", 16384)
	if errs := f.Errs(); len(errs) > 0 {
		q.invalid(errs)
		return
	}
	i.UsesLeft--
	a.st.putInvite(i)
	state := "active"
	if i.Review {
		state = "pending"
	}
	c := &Conn{Account: i.Account, ID: a.st.newID(i.Account), Secret: secret(), State: state, Name: i.Name,
		View: i.View, Also: []string{}, Except: []string{}, Created: now(), Invite: i.ID, Peer: side,
		Theirs: Theirs{Name: name, Note: note}}
	if theirKeys != nil {
		hold(c, theirKeys)
	}
	c.Shown = a.sideShown(c)
	a.st.putConn(c)
	// The first check waits 2 s: Bob's host cannot show the peer before it has read this answer,
	// and a check made at once would only find no peer and wait for the next try.
	t := now()
	a.addJob(&Job{Kind: "check", Account: c.Account, Conn: c.ID, Due: t + 2, Until: t + 86400})
	a.sideCreated(q, c)
}

// leaveCard is 10 §8.
func (a *App) leaveCard(q *Q, i *Invite, dead bool) {
	if dead {
		q.problem(410, "This invite is spent, expired or revoked.")
		return
	}
	if !q.post() {
		return
	}
	f, ok := q.body(maxBody, false)
	if !ok {
		return
	}
	name, _ := f.Text("name", 80, true)
	tel, _ := f.Text("tel", 32, false)
	email, _ := f.Text("email", 254, false)
	note, _ := f.Text("note", 240, false)
	raw, hasCard := f.JSON("card", 16384)
	var card Card
	if hasCard {
		if m, ok := raw.(map[string]any); ok && name != "" {
			if props, ok := m["properties"].(map[string]any); ok {
				if names, _ := props["name"].([]any); len(names) == 0 {
					props["name"] = []any{name}
				}
			}
		}
		card = validCard(raw)
		if card == nil && !f.has("card") {
			f.fail("card", "Not a card (11, section 1).")
		}
	} else if email != "" && !strings.Contains(email, "@") {
		f.fail("email", "Must contain @.")
	}
	if errs := f.Errs(); len(errs) > 0 {
		q.invalid(errs)
		return
	}
	if !hasCard {
		props := map[string]any{"name": []any{name}}
		if tel != "" {
			props["tel"] = []any{tel}
		}
		if email != "" {
			props["email"] = []any{email}
		}
		card = Card{"type": []any{"h-card"}, "properties": props}
	}
	i.UsesLeft--
	a.st.putInvite(i)
	state := "active"
	if i.Review {
		state = "pending"
	}
	t := now()
	c := &Conn{Account: i.Account, ID: a.st.newID(i.Account), Secret: secret(), State: state, Name: i.Name,
		View: i.View, Also: []string{}, Except: []string{}, Created: t, Invite: i.ID, OneSided: true,
		Theirs: Theirs{Name: name, Note: note, Card: card, Fetched: t}}
	a.st.putConn(c)
	a.sideCreated(q, c)
}

// sidePath answers my side and its actions (10 §4 to §7).
func (a *App) sidePath(q *Q, sec string, rest []string) {
	a.mu.Lock()
	locked := true
	defer func() {
		if locked {
			a.mu.Unlock()
		}
	}()
	c := a.st.connBySecret(sec)
	if c == nil {
		if a.st.buried(sec) {
			q.problem(410, "This connection has ended.")
		} else {
			q.problem(404, "No such resource.")
		}
		return
	}
	sub := ""
	if len(rest) == 1 {
		sub = rest[0]
	}
	if len(rest) > 1 {
		q.problem(404, "No such resource.")
		return
	}
	level2 := sub == "keys" || sub == "vouches"
	if c.Forward != "" {
		// 20 §8.1: keys and vouches answer as the side does; the new side's links lead on.
		if sub != "" && !level2 {
			q.problem(404, "This side has moved.")
			return
		}
		if !q.get() {
			return
		}
		q.w.Header().Del("Vary")
		q.w.Header().Set("Location", c.Forward)
		q.w.WriteHeader(308)
		return
	}
	if c.ended() {
		q.problem(410, "This connection has ended.")
		return
	}
	self := a.sideURL(c.Secret)
	hasPeer := c.Peer != "" && !c.OneSided
	switch sub {
	case "":
		if !q.get() {
			return
		}
		q.w.Header().Set("Cache-Control", "private, max-age=3600")
		res := a.sideRes(c)
		q.salt = a.level2(c.Account).marker(c.View) + a.policyOf(c).marker()
		q.sign = a.responseSigner(c.Account, self)
		var vc []byte
		if card := res.Members.getCard(); card != nil {
			vc = vcard(card, c.Name)
		}
		q.resource(res, vc, vcardName(c.Name))
	case "inbox":
		a.inboxPath(q, c)
	case "card.vcf":
		if c.State != "active" {
			q.problem(404, "A pending side has no vCard.")
			return
		}
		if !q.get() {
			return
		}
		q.w.Header().Set("Cache-Control", "private, max-age=3600")
		q.w.Header().Set("Content-Disposition", `attachment; filename="`+vcardName(c.Name)+`"`)
		q.raw(200, vcard(a.sideCard(c), c.Name), "text/vcard; charset=utf-8")
	case "keys", "vouches":
		l2 := a.level2(c.Account)
		href := ""
		for _, l := range l2.sideLinks(c.View, self) {
			if l.Rel == sub {
				href = l.Href
			}
		}
		if href == "" {
			q.problem(404, "No such resource.")
			return
		}
		if !q.get() {
			return
		}
		q.w.Header().Set("Cache-Control", "private, max-age=3600")
		q.salt = l2.marker(c.View)
		q.sign = a.responseSigner(c.Account, href)
		if sub == "keys" {
			q.show(l2.keysRes(self))
		} else {
			q.show(l2.vouchesRes(c.View, self))
		}
	case "changed", "end", "moved":
		if sub != "end" && !hasPeer {
			q.problem(404, "No such resource.")
			return
		}
		if !q.post() {
			return
		}
		// 413 before 401: the digest needs the body (20 §9.3).
		raw, ok := q.readRaw(maxBody)
		if !ok {
			return
		}
		movedTo := ""
		if sub == "moved" {
			if b, err := parseBody(q.r, raw); err == nil {
				if s, ok := b.fields().raw("side"); ok {
					movedTo, _ = s.(string)
					movedTo = strings.TrimSpace(movedTo)
				}
			}
		}
		if why := a.checkSigned(c, http.MethodPost, self+"/"+sub, q.r.Header, raw, movedTo); why != "" {
			q.problemWith(401, "Sign this request with your host key ("+why+").", problemOpts{signature: true})
			return
		}
		if c = a.st.connBySecret(sec); c == nil || c.ended() || c.Forward != "" {
			q.problem(410, "This connection has ended.")
			return
		}
		switch sub {
		case "changed":
			a.fetchSoon(c)
			q.none(self)
		case "end":
			c.Theirs.State = "ended"
			a.endMine(c, false)
			q.none(self)
		case "moved":
			f, ok := q.parse(raw)
			if !ok {
				return
			}
			locked = false
			a.mu.Unlock()
			a.movedReceive(q, c, f)
		}
	default:
		q.problem(404, "No such resource.")
	}
}
