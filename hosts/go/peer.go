package main

import (
	"encoding/json"
	"log"
	"net/http"
	"net/url"
	"strings"
	"time"
)

// Everything that reaches another host: accept, refresh, moved, and the jobs that run after a
// response (10 §3 to §7). The lock is never held across a request.

// sideDoc is a fetched side, as far as this host reads it.
type sideDoc struct {
	state, name, peer string
	card              any
	hasCard           bool
	hrefs             map[string]string
}

func parseSide(body []byte) *sideDoc {
	var m map[string]any
	if json.Unmarshal(body, &m) != nil || m["type"] != "connection" {
		return nil
	}
	d := &sideDoc{hrefs: hrefsOf(m)}
	if k := keysLink(body); k != "" {
		d.hrefs["keys"] = k // 20 §8.1: a link, kept with the action hrefs
	}
	d.state, _ = m["state"].(string)
	d.name, _ = m["name"].(string)
	d.peer, _ = m["peer"].(string)
	d.card, d.hasCard = m["card"]
	return d
}

func hrefsOf(m map[string]any) map[string]string {
	out := map[string]string{}
	acts, _ := m["actions"].(map[string]any)
	for k, v := range acts {
		if o, ok := v.(map[string]any); ok {
			if h, ok := o["href"].(string); ok {
				out[k] = h
			}
		}
	}
	return out
}

// mine says whether a peer digest names my side, now or before a move (10 §5).
func (a *App) mine(c *Conn, d string) bool {
	if d == "" {
		return false
	}
	if d == digest(a.sideURL(c.Secret)) {
		return true
	}
	for _, w := range c.Was {
		if d == digest(w) {
			return true
		}
	}
	return false
}

// applyDoc stores a good copy of their side (10 §5, first row).
func (a *App) applyDoc(c *Conn, ans *Answer, d *sideDoc) {
	if ans.Permanent && ans.FinalURL != "" && ans.FinalURL != c.Peer {
		c.Peer = ans.FinalURL
	}
	st := d.state
	if st != "active" && st != "pending" {
		st = "pending"
	}
	c.Theirs.State = st
	if d.name != "" {
		c.Theirs.Name = cut(d.name, 80)
	}
	c.Theirs.Card = nil
	if st == "active" && d.hasCard {
		c.Theirs.Card = validCard(d.card)
	}
	c.Theirs.Fetched = now()
	c.ETag = ans.Header.Get("ETag")
	c.MaxAge = maxAge(ans.Header.Get("Cache-Control"))
	c.Hrefs = d.hrefs
	c.Failures = 0
}

// applyFetch applies a fetch of their side by 10 §5: "ok", "gone" or "fail".
func (a *App) applyFetch(c *Conn, ans *Answer, err error) string {
	if err != nil {
		return "fail"
	}
	switch ans.Status {
	case 410:
		return "gone"
	case 304:
		if ans.Permanent && ans.FinalURL != c.Peer {
			c.Peer = ans.FinalURL
		}
		c.Theirs.Fetched = now()
		if m := maxAge(ans.Header.Get("Cache-Control")); m > 0 {
			c.MaxAge = m
		}
		c.Failures = 0
		return "ok"
	case 200:
		d := parseSide(ans.Body)
		if d == nil || !a.mine(c, d.peer) {
			return "fail"
		}
		a.applyDoc(c, ans, d)
		return "ok"
	}
	return "fail"
}

func (a *App) nextFetch(c *Conn) int64 {
	m := c.MaxAge
	if m <= 0 || m > 86400 {
		m = 86400
	}
	return now() + m
}

func (a *App) addJob(j *Job) {
	a.st.addJob(j)
	select {
	case a.kick <- struct{}{}:
	default:
	}
}

func (a *App) scheduleFetch(c *Conn, due int64) {
	a.st.deleteJobs("fetch", c.Account, c.ID)
	a.addJob(&Job{Kind: "fetch", Account: c.Account, Conn: c.ID, Due: due})
}

// fetchSoon is what a received changed does (10 §5.1).
func (a *App) fetchSoon(c *Conn) {
	if !c.Checked {
		a.st.exec(`UPDATE jobs SET due = ? WHERE kind = 'check' AND account = ? AND conn = ?`, now(), c.Account, c.ID)
		select {
		case a.kick <- struct{}{}:
		default:
		}
		return
	}
	a.scheduleFetch(c, now()+1)
}

// touched posts changed to each peer whose view of my side changed (10 §5.1).
func (a *App) touched(acct string) {
	for _, c := range a.st.conns(acct) {
		if c.ended() || c.Forward != "" || c.Peer == "" || c.OneSided {
			continue
		}
		h := a.sideShown(c)
		if h == c.Shown {
			continue
		}
		c.Shown = h
		a.st.putConn(c)
		a.addJob(&Job{Kind: "changed", Account: acct, Conn: c.ID, Target: c.Peer, Body: c.Hrefs["changed"], Due: now()})
	}
}

// ---------------------------------------------------------------------------------------------
// accept (12 §7), the invited side of the handshake (10 §3 steps 2 to 4)

func (a *App) accept(q *Q) {
	if !q.post() {
		return
	}
	f, ok := q.body(maxBody, false)
	if !ok {
		return
	}
	invite, _ := f.Text("invite", 2048, true)
	invite, _, _ = strings.Cut(invite, "#") // 20 §10.3: #k= is for the client, never sent
	if invite != "" && !f.has("invite") {
		if err := checkURL(invite, a.dev, true); err != nil {
			f.fail("invite", "Not a URL that may be fetched: "+err.Error()+".")
		}
	}
	view, _ := f.Text("view", 64, true)
	name, _ := f.Text("name", 80, false)
	note, _ := f.Text("note", 240, false)
	acct := q.acct.Name
	a.mu.Lock()
	if view != "" && a.st.view(acct, view) == nil {
		f.fail("view", "No such view.")
	}
	owner := a.fresh(q)
	sign := a.signer(acct)
	mine := a.st.ownerKeys(acct)
	a.mu.Unlock()
	if errs := f.Errs(); len(errs) > 0 {
		q.invalid(errs)
		return
	}
	if name == "" {
		name = owner.OwnerName
	}
	ctx := a.ctx
	ans, err := a.f.Signed(ctx, sign, http.MethodGet, invite, nil, "")
	if err != nil {
		q.problem(502, "The invite could not be fetched: "+err.Error()+".")
		return
	}
	if ans.Status != 200 {
		q.problemWith(502, "The invite's host answered "+http.StatusText(ans.Status)+".", problemOpts{peerStatus: ans.Status})
		return
	}
	var inv map[string]any
	json.Unmarshal(ans.Body, &inv)
	connectHref := hrefsOf(inv)["connect"]
	if inv["type"] != "invite" || connectHref == "" {
		q.problemWith(502, "That URL is not an invite.", problemOpts{peerStatus: ans.Status})
		return
	}
	invName, _ := inv["name"].(string)
	invNote, _ := inv["note"].(string)

	a.mu.Lock()
	t := now()
	c := &Conn{Account: acct, ID: a.st.newID(acct), Secret: secret(), State: "active", Name: name, View: view,
		Also: []string{}, Except: []string{}, Created: t, Checked: true, Hidden: true,
		Theirs: Theirs{Name: cut(invName, 80), Note: cut(invNote, 240)}}
	a.st.putConn(c)
	a.mu.Unlock()

	side := a.sideURL(c.Secret)
	body := map[string]any{"side": side, "name": name}
	if note != "" {
		body["note"] = note
	}
	if mine != nil {
		body["keys"] = mine.JWS // 20 §8.2
	}
	var res *Answer
	for try := 0; try < 3; try++ {
		if try > 0 {
			time.Sleep(time.Duration(try) * time.Second)
		}
		res, err = a.f.Signed(ctx, sign, http.MethodPost, connectHref, body, "")
		if err == nil && res.Status < 500 {
			break
		}
	}
	peer := ""
	if err == nil && (res.Status == 201 || res.Status == 200) {
		peer = res.Header.Get("Location")
		if peer != "" {
			if base, e := url.Parse(connectHref); e == nil {
				if ref, e := base.Parse(peer); e == nil {
					peer = ref.String()
				}
			}
		} else {
			var m map[string]any
			json.Unmarshal(res.Body, &m)
			if links, ok := m["links"].(map[string]any); ok {
				if s, ok := links["self"].(map[string]any); ok {
					peer, _ = s["href"].(string)
				}
			}
		}
		if peer != "" && checkURL(peer, a.dev, false) != nil {
			peer = ""
		}
	}
	var sideBody []byte
	defer func() {
		if sideBody == nil {
			return
		}
		// After the lock is let go: the inviter's key set (20 §8.2), then the answer.
		a.afterSide200(acct, c.ID, sideBody)
		a.locked(func() {
			if c := a.st.connAny(acct, c.ID); c != nil {
				q.created(a.connRes(c, a.st.entries(acct), a.st.views(acct)), "")
			} else {
				q.problem(502, "The connection ended while it was being made.")
			}
		})
	}()
	a.mu.Lock()
	defer a.mu.Unlock()
	if peer == "" {
		a.st.bury(c.Secret)
		a.st.deleteConn(acct, c.ID)
		o := problemOpts{}
		detail := "The invite's host did not answer connect."
		if err == nil {
			o.peerStatus = res.Status
			detail = "The invite's host answered connect with " + http.StatusText(res.Status) + "."
		}
		q.problemWith(502, detail, o)
		return
	}
	c = a.st.connAny(acct, c.ID)
	if c == nil {
		q.problem(502, "The connection ended while it was being made.")
		return
	}
	c.Peer = peer
	c.Hidden = false
	next := now() + 1
	d := parseSide(res.Body)
	if d != nil {
		a.applyDoc(c, &Answer{Header: res.Header}, d)
		next = a.nextFetch(c)
	}
	c.Shown = a.sideShown(c)
	a.st.putConn(c)
	if !c.ended() {
		a.scheduleFetch(c, next)
	}
	if d != nil {
		sideBody = res.Body // answered by the deferred function, after the keys are read
		return
	}
	q.created(a.connRes(c, a.st.entries(acct), a.st.views(acct)), "")
}

// refresh (12 §7): fetch their side now.
func (a *App) refresh(q *Q, id string) {
	acct := q.acct.Name
	a.mu.Lock()
	c := a.st.conn(acct, id)
	if c == nil {
		a.mu.Unlock()
		q.problem(404, "No such connection.")
		return
	}
	if !q.post() {
		a.mu.Unlock()
		return
	}
	if _, ok := q.body(maxBody, true); !ok {
		a.mu.Unlock()
		return
	}
	if !a.shown(c, "refresh") {
		a.mu.Unlock()
		q.problem(409, "This connection does not offer refresh now.")
		return
	}
	peer, etag := c.Peer, c.ETag
	sign := a.signer(acct)
	a.mu.Unlock()
	ans, err := a.f.Signed(a.ctx, sign, http.MethodGet, peer, nil, etag)
	if err == nil && ans.Status == 200 && !a.answerSigned(acct, id, ans) {
		err = errUnsigned
	}
	var after func()
	defer func() {
		if after == nil {
			return
		}
		after()
		a.locked(func() {
			if c := a.st.conn(acct, id); c != nil {
				q.changed(a.connRes(c, a.st.entries(acct), a.st.views(acct)), "")
			} else {
				q.problem(404, "No such connection.")
			}
		})
	}()
	a.mu.Lock()
	defer a.mu.Unlock()
	c = a.st.conn(acct, id)
	if c == nil {
		q.problem(404, "No such connection.")
		return
	}
	oldPeer := c.Peer
	outcome := a.applyFetch(c, ans, err)
	if outcome == "ok" {
		// 20 §8.1, and 12 refresh: their side may be as it was while their key set is not.
		if ans.Status == 200 {
			after = func() { a.afterSide200(acct, id, ans.Body) }
		} else {
			// Their inbox may have changed while their side did not (30 §3).
			href := c.Hrefs["keys"]
			after = func() {
				if href != "" {
					a.fetchKeys(acct, id, href)
				}
				a.inboxAgain(acct, id)
			}
		}
	}
	switch outcome {
	case "gone":
		c.Theirs.State = "ended"
		a.endMine(c, false)
	case "ok":
		if !c.Checked {
			c.Checked = true
			a.st.deleteJobs("check", acct, c.ID)
		}
		a.st.putConn(c)
		a.scheduleFetch(c, a.nextFetch(c))
		if c.Peer != oldPeer {
			a.touched(acct)
		}
	default:
		o := problemOpts{}
		if err == nil {
			o.peerStatus = ans.Status
		}
		q.problemWith(502, "Their side could not be fetched.", o)
		return
	}
	if after != nil {
		return // answered by the deferred function, after the keys are read
	}
	q.changed(a.connRes(c, a.st.entries(acct), a.st.views(acct)), "")
}

type unsignedError struct{}

func (unsignedError) Error() string { return "their side is not signed by a host key of their key set" }

var errUnsigned error = unsignedError{}

// movedReceive is 10 §7, at the receiver. Called without the lock.
func (a *App) movedReceive(q *Q, c *Conn, f *Fields) {
	side, _ := f.Text("side", 2048, true)
	if side != "" && !f.has("side") {
		if err := checkURL(side, a.dev, true); err != nil {
			f.fail("side", "Not a URL that may be fetched: "+err.Error()+".")
		}
	}
	if errs := f.Errs(); len(errs) > 0 {
		q.invalid(errs)
		return
	}
	self := a.sideURL(c.Secret)
	if side == c.Peer {
		q.none(self)
		return
	}
	a.mu.Lock()
	sign := a.signer(c.Account)
	a.mu.Unlock()
	acct, id := c.Account, c.ID
	ans, err := a.f.Signed(a.ctx, sign, http.MethodGet, side, nil, "")
	var d *sideDoc
	if err == nil && ans.Status == 200 {
		d = parseSide(ans.Body)
	}
	a.mu.Lock()
	c = a.st.connBySecret(c.Secret)
	if c == nil || c.ended() || c.Forward != "" || d == nil || !a.mine(c, d.peer) {
		a.mu.Unlock()
		q.problem(409, "The new side does not name this side as its peer.")
		return
	}
	a.mu.Unlock()
	if !a.answerSigned(acct, id, ans) {
		q.problem(409, "The new side is not signed by a host key of their key set.")
		return
	}
	a.mu.Lock()
	if c = a.st.connBySecret(c.Secret); c == nil || c.ended() || c.Forward != "" {
		a.mu.Unlock()
		q.problem(410, "This connection has ended.")
		return
	}
	c.Peer = side
	a.applyDoc(c, &Answer{Header: ans.Header}, d)
	c.Checked = true
	a.st.deleteJobs("check", c.Account, c.ID)
	a.st.putConn(c)
	a.scheduleFetch(c, a.nextFetch(c))
	a.mu.Unlock()
	a.afterSide200(acct, id, ans.Body)
	a.locked(func() { a.touched(acct) })
	q.none(self)
}

// ---------------------------------------------------------------------------------------------
// Jobs

func (a *App) runJobs() {
	tick := time.NewTicker(time.Second)
	defer tick.Stop()
	for {
		select {
		case <-a.ctx.Done():
			return
		case <-tick.C:
		case <-a.kick:
		}
		a.mu.Lock()
		if a.ctx.Err() != nil {
			a.mu.Unlock()
			return
		}
		for _, j := range a.st.dueJobs(now()) {
			if a.inflight[j.ID] {
				continue
			}
			if j.Kind == "noop" {
				a.st.deleteJob(j.ID)
				continue
			}
			a.inflight[j.ID] = true
			go a.runJob(j)
		}
		a.runDigests()
		a.mu.Unlock()
	}
}

func (a *App) runJob(j *Job) {
	defer func() {
		if p := recover(); p != nil {
			log.Printf("job %s %d: %v", j.Kind, j.ID, p)
		}
		a.mu.Lock()
		delete(a.inflight, j.ID)
		a.mu.Unlock()
	}()
	switch j.Kind {
	case "check":
		a.jobCheck(j)
	case "fetch":
		a.jobFetch(j)
	case "changed":
		a.jobChanged(j)
	case "end":
		a.jobEnd(j)
	case "moved":
		a.jobMoved(j)
	case "deliver", "deliver-signal":
		a.jobDeliver(j)
	case "push":
		a.jobPush(j)
	default:
		a.locked(func() { a.st.deleteJob(j.ID) })
	}
}

// live loads the connection of a job, or drops the job when there is nothing left to do.
func (a *App) live(j *Job) *Conn {
	c := a.st.conn(j.Account, j.Conn)
	if c == nil || c.ended() || c.Forward != "" || c.Peer == "" || c.OneSided {
		a.st.deleteJob(j.ID)
		return nil
	}
	return c
}

// backoff gives the gap after a failed try: base doubling, at most max.
func backoff(tries int, base, max int64) int64 {
	d := base
	for i := 0; i < tries && d < max; i++ {
		d *= 2
	}
	if d > max {
		d = max
	}
	return d
}

var checkGaps = []int64{5, 30, 120, 600, 3600}
var checkGapsDev = []int64{1, 1, 2, 3, 5, 10, 20, 30, 60}

// jobCheck is 10 §3 step 5.
func (a *App) jobCheck(j *Job) {
	a.mu.Lock()
	c := a.live(j)
	var sign Signer
	if c != nil {
		sign = a.signer(c.Account)
	}
	a.mu.Unlock()
	if c == nil {
		return
	}
	ans, err := a.f.Signed(a.ctx, sign, http.MethodGet, c.Peer, nil, "")
	if err == nil && ans.Status == 200 && !a.answerSigned(j.Account, j.Conn, ans) {
		err = errUnsigned // 20 §9.4: a failed fetch
	}
	var after []byte
	defer func() {
		if after != nil {
			a.afterSide200(j.Account, j.Conn, after)
		}
	}()
	a.mu.Lock()
	defer a.mu.Unlock()
	if c = a.live(j); c == nil {
		return
	}
	if err == nil && ans.Status == 410 {
		c.Theirs.State = "ended"
		a.endMine(c, false)
		return
	}
	if err == nil && ans.Status == 200 {
		if d := parseSide(ans.Body); d != nil && d.peer != "" {
			if !a.mine(c, d.peer) {
				a.endMine(c, false)
				return
			}
			oldPeer := c.Peer
			a.applyDoc(c, ans, d)
			c.Checked = true
			a.st.deleteJob(j.ID)
			a.st.putConn(c)
			a.scheduleFetch(c, a.nextFetch(c))
			after = ans.Body
			if c.Peer != oldPeer {
				a.touched(c.Account)
			}
			return
		}
	}
	if now() >= j.Until {
		a.endMine(c, false)
		return
	}
	gaps := checkGaps
	if a.dev {
		gaps = checkGapsDev
	}
	gap := gaps[len(gaps)-1]
	if j.Tries < len(gaps) {
		gap = gaps[j.Tries]
	}
	a.st.rescheduleJob(j.ID, now()+gap, j.Tries+1)
}

// jobFetch is 10 §5.
func (a *App) jobFetch(j *Job) {
	a.mu.Lock()
	c := a.live(j)
	var sign Signer
	if c != nil {
		sign = a.signer(c.Account)
	}
	a.mu.Unlock()
	if c == nil {
		return
	}
	ans, err := a.f.Signed(a.ctx, sign, http.MethodGet, c.Peer, nil, c.ETag)
	if err == nil && ans.Status == 200 && !a.answerSigned(j.Account, j.Conn, ans) {
		err = errUnsigned // 20 §9.4: a failed fetch
	}
	var after []byte
	again := false
	defer func() {
		if after != nil {
			a.afterSide200(j.Account, j.Conn, after)
		} else if again {
			a.inboxAgain(j.Account, j.Conn)
		}
	}()
	a.mu.Lock()
	defer a.mu.Unlock()
	if c = a.live(j); c == nil {
		return
	}
	oldPeer := c.Peer
	switch a.applyFetch(c, ans, err) {
	case "gone":
		c.Theirs.State = "ended"
		a.endMine(c, false)
	case "ok":
		if ans.Status == 200 {
			after = ans.Body
		} else {
			again = true
		}
		a.st.putConn(c)
		a.scheduleFetch(c, a.nextFetch(c))
		if c.Peer != oldPeer {
			a.touched(c.Account)
		}
	default:
		c.Failures++
		a.st.putConn(c)
		var gap int64
		if a.dev {
			gap = backoff(c.Failures-1, 2, 60)
		} else {
			gap = backoff(c.Failures-1, 60, 86400)
		}
		a.st.rescheduleJob(j.ID, now()+gap, j.Tries+1)
	}
}

// learnHref GETs their side for the href of one of its actions.
func (a *App) learnHref(sign Signer, acct, id, peer, action string) string {
	ans, err := a.f.Signed(a.ctx, sign, http.MethodGet, peer, nil, "")
	if err != nil || ans.Status != 200 {
		return ""
	}
	var m map[string]any
	if json.Unmarshal(ans.Body, &m) != nil || m["type"] != "connection" {
		return ""
	}
	a.afterSide200(acct, id, ans.Body)
	return hrefsOf(m)[action]
}

// post sends an action with no fields, or with body, signed, learning its href when needed. A
// 404 (10 §7), or a 401 that asks for a signature their keys can check (20 §9.3), sends it once
// more to the href a fresh GET shows, after their keys are read again.
func (a *App) postAction(acct, id, peer, href, action string, body any) (*Answer, error) {
	a.mu.Lock()
	sign := a.signer(acct)
	a.mu.Unlock()
	if href == "" {
		href = a.learnHref(sign, acct, id, peer, action)
	}
	if href == "" {
		return nil, errNoHref
	}
	if body == nil {
		body = map[string]any{}
	}
	ans, err := a.f.Signed(a.ctx, sign, http.MethodPost, href, body, "")
	if err == nil && (ans.Status == 401 || ans.Status == 404) {
		if h := a.learnHref(sign, acct, id, peer, action); h != "" && (h != href || ans.Status == 401) {
			return a.f.Signed(a.ctx, sign, http.MethodPost, h, body, "")
		}
	}
	return ans, err
}

type hrefError struct{}

func (hrefError) Error() string { return "their side shows no such action" }

var errNoHref error = hrefError{}

// jobChanged posts changed once; it is never retried (10 §5.1).
func (a *App) jobChanged(j *Job) {
	a.mu.Lock()
	c := a.live(j)
	if c != nil {
		a.st.deleteJob(j.ID)
	}
	a.mu.Unlock()
	if c == nil {
		return
	}
	href := c.Hrefs["changed"]
	if href == "" {
		href = j.Body
	}
	a.postAction(c.Account, c.ID, c.Peer, href, "changed", nil)
}

// jobEnd posts end, trying up to 3 times over an hour (10 §6). It needs no connection: the
// owner may have removed it already.
func (a *App) jobEnd(j *Job) {
	ans, err := a.postAction(j.Account, j.Conn, j.Target, j.Body, "end", nil)
	a.mu.Lock()
	defer a.mu.Unlock()
	if err == nil && (ans.Status < 300 || ans.Status == 404 || ans.Status == 410) {
		a.st.deleteJob(j.ID)
		return
	}
	if err == errNoHref || j.Tries >= 2 {
		a.st.deleteJob(j.ID)
		return
	}
	gap := int64(1200 * (j.Tries + 1))
	if a.dev {
		gap = int64(3 * (j.Tries + 1))
	}
	a.st.rescheduleJob(j.ID, now()+gap, j.Tries+1)
}

// jobMoved posts moved with my new side, repeating for up to 7 days (10 §7).
func (a *App) jobMoved(j *Job) {
	a.mu.Lock()
	c := a.live(j)
	a.mu.Unlock()
	if c == nil {
		return
	}
	ans, err := a.postAction(c.Account, c.ID, c.Peer, c.Hrefs["moved"], "moved", map[string]any{"side": a.sideURL(c.Secret)})
	a.mu.Lock()
	defer a.mu.Unlock()
	if c = a.live(j); c == nil {
		return
	}
	if err == nil && ans.Status < 300 {
		a.st.deleteJob(j.ID)
		a.scheduleFetch(c, now()+1)
		return
	}
	if err == nil && ans.Status == 410 {
		c.Theirs.State = "ended"
		a.endMine(c, false)
		return
	}
	if now() >= j.Until {
		a.st.deleteJob(j.ID)
		return
	}
	var gap int64
	if a.dev {
		gap = backoff(j.Tries, 2, 60)
	} else {
		gap = backoff(j.Tries, 60, 86400)
	}
	a.st.rescheduleJob(j.ID, now()+gap, j.Tries+1)
}
