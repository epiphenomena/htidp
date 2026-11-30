package main

import (
	"crypto/rand"
	"database/sql"
	"encoding/hex"
	"encoding/json"
	"errors"
	"net/http"
	"regexp"
	"strconv"
)

// Level 2 on the host: the owner's key set and host key, the peer's key set as held, signed
// requests and responses, verify, and vouches (20 and 21; 12, sections 7, 9 and 10). The crypto
// is in keys.go.
//
// Locking: the functions that reach another host (fetchKeys, keysAgain, answerSigned,
// afterSide200) are called without a.mu. Each takes the lock only to read or write, and reloads
// the connection before it writes, so a copy read earlier never overwrites newer keys.

const (
	mostVouches = 8
	refetchGap  = 60 // 20 section 9.2: at most once a minute for one connection
)

var verifiedOpts = []Opt{{"no", "Not verified"}, {"safety-number", "Safety numbers match"}, {"in-person", "Met in person"}}

func verifiedValue(s string) bool {
	for _, o := range verifiedOpts {
		if o.Value == s {
			return true
		}
	}
	return false
}

func refusedReason(err error) string {
	var r *Refused
	if errors.As(err, &r) {
		return r.Reason
	}
	return err.Error()
}

// ---------------------------------------------------------------------------------------------
// Storage

type hostKey struct {
	seed     []byte
	key, kid string
	jws      string
}

// hostRow is the account's host key, made on first need (20 section 6).
func (s *Store) hostRow(acct string) *hostKey {
	var seedHex, key string
	var jws sql.NullString
	err := s.db.QueryRow(`SELECT seed, key, jws FROM account_keys WHERE account = ?`, acct).Scan(&seedHex, &key, &jws)
	if err != nil {
		seed := make([]byte, 32)
		rand.Read(seed)
		s.exec(`INSERT OR IGNORE INTO account_keys (account, seed, key, jws) VALUES (?, ?, ?, NULL)`,
			acct, hex.EncodeToString(seed), b64u(publicOf(seed)))
		return s.hostRow(acct)
	}
	seed, _ := hex.DecodeString(seedHex)
	raw, _ := unb64u(key)
	return &hostKey{seed: seed, key: key, kid: kidOf(raw), jws: jws.String}
}

func (s *Store) setOwnerJWS(acct, jws string) {
	s.hostRow(acct)
	s.exec(`UPDATE account_keys SET jws = ? WHERE account = ?`, jws, acct)
}

// ownerKeys is the owner's published key set, or nil.
func (s *Store) ownerKeys(acct string) *KeySet {
	var jws sql.NullString
	if s.db.QueryRow(`SELECT jws FROM account_keys WHERE account = ?`, acct).Scan(&jws) != nil {
		return nil
	}
	return readSetText(jws.String)
}

// Vouch is one chain the owner holds (12 section 10).
type Vouch struct {
	ID    string
	Pos   int
	Chain []string
	Views []string
}

func (v *Vouch) chainAny() []any {
	out := make([]any, len(v.Chain))
	for i, s := range v.Chain {
		out[i] = s
	}
	return out
}

func (s *Store) vouches(acct string) []*Vouch {
	rows, err := s.db.Query(`SELECT id, pos, chain, views FROM vouches WHERE account = ? ORDER BY pos, id`, acct)
	if err != nil {
		panic(err)
	}
	defer rows.Close()
	var out []*Vouch
	for rows.Next() {
		v := &Vouch{}
		var chain, views string
		if rows.Scan(&v.ID, &v.Pos, &chain, &views) != nil {
			continue
		}
		json.Unmarshal([]byte(chain), &v.Chain)
		json.Unmarshal([]byte(views), &v.Views)
		if v.Views == nil {
			v.Views = []string{}
		}
		out = append(out, v)
	}
	return out
}

func (s *Store) vouch(acct, id string) *Vouch {
	for _, v := range s.vouches(acct) {
		if v.ID == id {
			return v
		}
	}
	return nil
}

func (s *Store) putVouch(acct string, v *Vouch) {
	chain, _ := json.Marshal(v.Chain)
	views, _ := json.Marshal(v.Views)
	s.exec(`INSERT OR REPLACE INTO vouches (account, id, pos, chain, views) VALUES (?, ?, ?, ?, ?)`,
		acct, v.ID, v.Pos, string(chain), string(views))
}

func (s *Store) deleteVouch(acct, id string) {
	s.exec(`DELETE FROM vouches WHERE account = ? AND id = ?`, acct, id)
}

func (s *Store) newVouchID(acct string) string {
	for {
		b := make([]byte, 9)
		rand.Read(b)
		id := "vo" + b64u(b)
		if s.claimID(acct, id) {
			return id
		}
	}
}

// ---------------------------------------------------------------------------------------------
// Signing (20 section 9)

// signer signs this account's requests to peers, or is nil when the owner's key set does not
// list the host key with peer-requests (20 section 9.1). Called under the lock; the Signer it
// gives reads nothing from the store.
func (a *App) signer(acct string) Signer {
	ks := a.st.ownerKeys(acct)
	if ks == nil {
		return nil
	}
	hk := a.st.hostRow(acct)
	if ks.HostKey(hk.kid, peerRequests, now()) == nil {
		return nil
	}
	return func(method, uri string, body []byte) http.Header {
		return signRequest(hk.seed, hk.kid, method, uri, body, now())
	}
}

// responseSigner signs a 200 JSON answer at uri (20 section 9.4), or is nil.
func (a *App) responseSigner(acct, uri string) func([]byte) http.Header {
	ks := a.st.ownerKeys(acct)
	if ks == nil {
		return nil
	}
	hk := a.st.hostRow(acct)
	if ks.HostKey(hk.kid, mayCard, now()) == nil {
		return nil
	}
	return func(body []byte) http.Header {
		return signResponse(hk.seed, hk.kid, 200, body, uri, now())
	}
}

// ---------------------------------------------------------------------------------------------
// The owner's keys (12 section 9)

func (a *App) ownerKeysRes(acct string) *Res {
	o := a.ownerURL(acct)
	self := o + "/keys"
	r := &Res{Type: "owner-keys", Title: "Keys"}
	if ks := a.st.ownerKeys(acct); ks != nil {
		r.Members.Put("jws", ks.JWS)
		r.Members.Put("seq", int(ks.Seq))
		r.Members.Put("root-kid", ks.RootKid)
	}
	hk := a.st.hostRow(acct)
	r.Members.Put("host-key", hk.key)
	r.Members.Put("host-kid", hk.kid)
	r.Links = []Link{{"self", self, ""}, {"owner", o, ""}}
	r.Actions = []*Action{{Name: "publish", Href: self + "/publish", Fields: []*Field{
		req(long(text("jws", "Key set", maxJWS))),
		{Name: "new-root", Type: "boolean", Label: "Replace the root"},
	}}}
	return r
}

func (a *App) keysPath(q *Q, rest []string) {
	acct := q.acct.Name
	switch {
	case len(rest) == 0:
		if q.get() {
			q.show(a.ownerKeysRes(acct))
		}
	case len(rest) == 1 && rest[0] == "publish":
		if q.post() {
			a.publish(q)
		}
	default:
		q.problem(404, "No such resource.")
	}
}

func (a *App) publish(q *Q) {
	acct := q.acct.Name
	f, ok := q.body(maxBody, false)
	if !ok {
		return
	}
	text, _ := f.Text("jws", maxJWS, true)
	newRoot, _ := f.Bool("new-root")
	if errs := f.Errs(); len(errs) > 0 {
		q.invalid(errs)
		return
	}
	ks, err := readKeySet(text)
	if err != nil {
		q.invalidField("jws", "the key set fails 20, section 7.3: "+refusedReason(err))
		return
	}
	if held := a.st.ownerKeys(acct); held != nil {
		if held.RootText != ks.RootText {
			if !newRoot {
				q.invalidField("jws", "another root; send new-root true to replace the root")
				return
			}
		} else if ks.Seq <= held.Seq {
			q.invalidField("jws", "seq must be higher than "+strconv.FormatInt(held.Seq, 10))
			return
		}
	}
	if ks.HostKey(a.st.hostRow(acct).kid, peerRequests, now()) == nil {
		q.invalidField("jws", "hosts must list host-key with peer-requests and an until still to come")
		return
	}
	a.st.setOwnerJWS(acct, ks.JWS)
	a.touched(acct)
	q.changed(a.ownerKeysRes(acct), "")
}

// ---------------------------------------------------------------------------------------------
// What a side shows of keys and vouches (20 section 8.1; 21 section 5.1)

type lvl2 struct {
	keys    *KeySet
	vouches []*Vouch
}

func (a *App) level2(acct string) *lvl2 {
	l := &lvl2{keys: a.st.ownerKeys(acct)}
	if l.keys != nil {
		l.vouches = a.st.vouches(acct)
	}
	return l
}

// shown gives the chains a view shows: in the view, for the current root, not yet run out.
func (l *lvl2) shown(view string) [][]string {
	out := [][]string{}
	if l.keys == nil {
		return out
	}
	t := now()
	for _, v := range l.vouches {
		if !contains(v.Views, view) {
			continue
		}
		f, err := vouchShape(v.chainAny(), l.keys.RootKid)
		if err != nil {
			continue // it names a root the owner has since replaced
		}
		if seconds(f.Until) > t {
			out = append(out, v.Chain)
		}
	}
	return out
}

// marker is what a side's body does not show but its ETag must follow: the key set and vouches.
func (l *lvl2) marker(view string) string {
	if l.keys == nil {
		return ""
	}
	b, _ := json.Marshal(struct {
		Keys    string     `json:"keys"`
		Vouches [][]string `json:"vouches"`
	}{l.keys.JWS, l.shown(view)})
	return hex.EncodeToString(sha(b))[:20]
}

// sideLinks are the level 2 links of a side.
func (l *lvl2) sideLinks(view, self string) []Link {
	var out []Link
	if l.keys != nil {
		out = append(out, Link{"keys", self + "/keys", "Key set"})
	}
	if len(l.shown(view)) > 0 {
		out = append(out, Link{"vouches", self + "/vouches", "Vouches"})
	}
	return out
}

func (l *lvl2) keysRes(self string) *Res {
	r := &Res{Type: "keys", Title: "Key set"}
	r.Members.Put("jws", l.keys.JWS)
	r.Links = []Link{{"self", self + "/keys", ""}}
	return r
}

func (l *lvl2) vouchesRes(view, self string) *Res {
	flat := IDs{}
	for _, chain := range l.shown(view) {
		flat = append(flat, chain...)
	}
	if len(flat) > 24 {
		flat = flat[:24]
	}
	r := &Res{Type: "vouches", Title: "Vouches"}
	r.Members.Put("vouches", flat)
	r.Links = []Link{{"self", self + "/vouches", ""}}
	return r
}

// sideShown is the hash a peer was last told about: the side and its marker (10 section 5.1).
// The keyed mark is there because the inbox's send offer follows it (30 §3, decision 224).
func (a *App) sideShown(c *Conn) string {
	mark := a.level2(c.Account).marker(c.View) + a.policyOf(c).marker()
	if a.keyed(c) {
		mark += "keyed"
	}
	return hashOf(append(a.sideJSON(c), mark...))
}

// ---------------------------------------------------------------------------------------------
// The peer's key set, as held (20 section 8.3)

func (c *Conn) pk() *PeerKeys {
	if c.PeerKeys == nil {
		c.PeerKeys = &PeerKeys{}
	}
	return c.PeerKeys
}

func (c *Conn) heldKeys() *KeySet {
	if c.PeerKeys == nil {
		return nil
	}
	return readSetText(c.PeerKeys.JWS)
}

// hold takes a key set the peer served by 20 section 8.3 and gives the outcome. The caller saves c.
func hold(c *Conn, ks *KeySet) string {
	pk := c.pk()
	held := readSetText(pk.JWS)
	outcome := seqOutcome(held, ks)
	switch outcome {
	case "accept":
		pk.JWS = ks.JWS
		pk.Conflict = ""
		if held == nil {
			c.Verified = "no"
		}
	case "conflict":
		pk.Conflict = ks.JWS
	case "new-root":
		offered := readSetText(pk.Offered)
		if offered == nil || offered.RootText != ks.RootText || ks.Seq > offered.Seq {
			pk.Offered = ks.JWS
		}
	}
	return outcome
}

// theirsKeys is theirs.keys of the owner's connection (12 section 7), or nil.
func theirsKeys(c *Conn) Obj {
	held := c.heldKeys()
	if held == nil {
		return nil
	}
	o := Obj{{"jws", held.JWS}, {"seq", int(held.Seq)}, {"root-kid", held.RootKid}}
	o.Add("conflict", c.PeerKeys.Conflict)
	o.Add("offered", c.PeerKeys.Offered)
	return o
}

func verifiedOf(c *Conn) string {
	if c.Verified == "" {
		return "no"
	}
	return c.Verified
}

// keysLink is links.keys of a fetched side, or "".
func keysLink(body []byte) string {
	var m map[string]any
	if json.Unmarshal(body, &m) != nil {
		return ""
	}
	links, _ := m["links"].(map[string]any)
	l, _ := links["keys"].(map[string]any)
	h, _ := l["href"].(string)
	return h
}

func (a *App) heldOf(acct, id string) *KeySet {
	a.mu.Lock()
	defer a.mu.Unlock()
	c := a.st.connAny(acct, id)
	if c == nil {
		return nil
	}
	return c.heldKeys()
}

func (a *App) saveFetched(acct, id string) {
	a.mu.Lock()
	defer a.mu.Unlock()
	if c := a.st.connAny(acct, id); c != nil {
		c.KeysFetched = now()
		a.st.putConn(c)
	}
}

// fetchKeys GETs a peer's keys resource and holds what it serves (20 sections 8.1 and 9.4). It
// gives the outcome of 8.3, "same" for a 304, or "" when nothing could be read. Unlocked.
func (a *App) fetchKeys(acct, id, href string) string {
	if href == "" {
		return ""
	}
	a.mu.Lock()
	c := a.st.connAny(acct, id)
	if c == nil {
		a.mu.Unlock()
		return ""
	}
	sign := a.signer(acct)
	etag := ""
	if pk := c.PeerKeys; pk != nil && pk.Href == href && pk.JWS != "" {
		etag = pk.ETag
	}
	a.mu.Unlock()
	ans, err := a.f.Signed(a.ctx, sign, http.MethodGet, href, nil, etag)
	if err != nil {
		return ""
	}
	a.mu.Lock()
	defer a.mu.Unlock()
	if c = a.st.connAny(acct, id); c == nil {
		return ""
	}
	c.KeysFetched = now()
	if ans.Status == 304 {
		a.st.putConn(c)
		return "same"
	}
	var m map[string]any
	var ks *KeySet
	if ans.Status == 200 && json.Unmarshal(ans.Body, &m) == nil && m["type"] == "keys" {
		if s, ok := m["jws"].(string); ok {
			ks = readSetText(s)
		}
	}
	// Adopted only when signed by a card host key that this very key set lists.
	if ks == nil || !checkResponse(ans.Header, 200, ans.Body, ans.FinalURL, ks, now()) {
		a.st.putConn(c)
		return ""
	}
	first := c.heldKeys() == nil
	outcome := hold(c, ks)
	c.pk().Href = href
	c.pk().ETag = ans.Header.Get("ETag")
	a.st.putConn(c)
	if first && outcome == "accept" {
		a.touched(acct) // the inbox's send offer may turn sealed (30 §3, decision 224)
	}
	return outcome
}

// answerSigned is 20 section 9.4: once the held key set lists a card host key, an unsigned 200
// of their side is a failed fetch. A signature by a key the held set does not know may mean a
// new host key, so their keys are read once more and the check repeated. Unlocked.
func (a *App) answerSigned(acct, id string, ans *Answer) bool {
	held := a.heldOf(acct, id)
	if held == nil || !held.Lists(mayCard, now()) {
		return true
	}
	if checkResponse(ans.Header, 200, ans.Body, ans.FinalURL, held, now()) {
		return true
	}
	if a.fetchKeys(acct, id, keysLink(ans.Body)) == "accept" {
		held = a.heldOf(acct, id)
		return held != nil && checkResponse(ans.Header, 200, ans.Body, ans.FinalURL, held, now())
	}
	return false
}

// afterSide200 reads keys after any 200 of their side (20 section 8.1), then vouches (decision
// 123). Unlocked.
func (a *App) afterSide200(acct, id string, body []byte) {
	if href := keysLink(body); href != "" {
		a.fetchKeys(acct, id, href)
	}
	a.fetchVouches(acct, id, linkOf(body, "vouches"))
	a.fetchInbox(acct, id, linkOf(body, "inbox"))
}

var vouchForm = regexp.MustCompile(`^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]{86}$`)

// fetchVouches is decision 123: it holds their side's flat list of vouches for the owner's
// client, which checks every chain itself (21 section 5.2). Only once a key set is held; cleared
// when the side has no vouches link. The host checks the shape of the list, not the chains.
// Unlocked.
func (a *App) fetchVouches(acct, id, href string) {
	a.mu.Lock()
	c := a.st.connAny(acct, id)
	if c == nil || c.heldKeys() == nil {
		a.mu.Unlock()
		return
	}
	pk := c.pk()
	if href == "" {
		if len(pk.Vouches) > 0 || pk.VouchesHref != "" || pk.VouchesETag != "" {
			pk.Vouches, pk.VouchesHref, pk.VouchesETag = nil, "", ""
			a.st.putConn(c)
		}
		a.mu.Unlock()
		return
	}
	etag := ""
	if pk.VouchesHref == href {
		etag = pk.VouchesETag
	}
	sign := a.signer(acct)
	a.mu.Unlock()
	ans, err := a.f.Signed(a.ctx, sign, http.MethodGet, href, nil, etag)
	if err != nil || ans.Status != 200 {
		return
	}
	var m struct {
		Type    string `json:"type"`
		Vouches []any  `json:"vouches"`
	}
	if json.Unmarshal(ans.Body, &m) != nil || m.Type != "vouches" || m.Vouches == nil || len(m.Vouches) > 24 {
		return
	}
	flat := make([]string, 0, len(m.Vouches))
	for _, v := range m.Vouches {
		s, ok := v.(string)
		if !ok || len(s) > 2048 || !vouchForm.MatchString(s) {
			return
		}
		flat = append(flat, s)
	}
	a.mu.Lock()
	defer a.mu.Unlock()
	if c = a.st.connAny(acct, id); c == nil {
		return
	}
	held := c.heldKeys()
	if held == nil || (held.Lists(mayCard, now()) && !checkResponse(ans.Header, 200, ans.Body, ans.FinalURL, held, now())) {
		return
	}
	pk = c.pk()
	pk.Vouches, pk.VouchesHref, pk.VouchesETag = flat, href, ans.Header.Get("ETag")
	if len(flat) == 0 {
		pk.Vouches = nil
	}
	a.st.putConn(c)
}

// linkOf is the href of a link in a JSON body, or "".
func linkOf(body []byte, name string) string {
	var m map[string]any
	if json.Unmarshal(body, &m) != nil {
		return ""
	}
	links, _ := m["links"].(map[string]any)
	l, _ := links[name].(map[string]any)
	h, _ := l["href"].(string)
	return h
}

// ---------------------------------------------------------------------------------------------
// Checking signed requests (20 sections 8.2, 9.2 and 9.3)

// connectKeys is 20 section 8.2, steps 1 to 3: the key set a connect carries, checked against
// its signature. ok is false when it has answered.
func (a *App) connectKeys(q *Q, f *Fields, raw []byte, uri string) (ks *KeySet, ok bool) {
	var v any
	if got, present := f.b.vals["keys"]; present {
		if f.b.form {
			if items, _ := got.([]any); len(items) == 1 {
				s, _ := items[0].(string)
				json.Unmarshal([]byte(s), &v) // not JSON: the field check says so, in its turn
			}
		} else {
			v = got
		}
	}
	s, isStr := v.(string)
	if !isStr {
		return nil, true
	}
	ks, err := readKeySet(s)
	if err != nil {
		q.invalidField("keys", "the key set fails 20, section 7.3: "+refusedReason(err))
		return nil, false
	}
	if why := checkRequest(q.r.Header, http.MethodPost, uri, raw, now(), ks); why != "" {
		q.problemWith(401, "Sign connect with a host key of this key set ("+why+").", problemOpts{signature: true})
		return nil, false
	}
	return ks, true
}

// checkSigned is 20 section 9.3: why a changed, end or moved must be refused, or "". Called
// with the lock held, and returns with it held; it lets go while it reads their keys again, so
// the caller loads the connection again.
func (a *App) checkSigned(c *Conn, method, uri string, h http.Header, raw []byte, movedTo string) string {
	if a.st.ownerKeys(c.Account) == nil {
		return ""
	}
	held := c.heldKeys()
	if held == nil {
		return ""
	}
	why := checkRequest(h, method, uri, raw, now(), held)
	if why == "keyid" {
		a.mu.Unlock()
		fresh := a.keysAgain(c.Account, c.ID, movedTo)
		a.mu.Lock()
		if fresh != nil {
			why = checkRequest(h, method, uri, raw, now(), fresh)
		}
	}
	return why
}

// keysAgain reads the peer's keys again for an unknown keyid (20 section 9.2). For moved it reads
// from the new side, and only a key set with outcome accept or same counts. Unlocked.
func (a *App) keysAgain(acct, id, movedTo string) *KeySet {
	a.mu.Lock()
	c := a.st.connAny(acct, id)
	sign := a.signer(acct)
	a.mu.Unlock()
	if c == nil {
		return nil
	}
	if movedTo != "" {
		href := ""
		if ans, err := a.f.Signed(a.ctx, sign, http.MethodGet, movedTo, nil, ""); err == nil && ans.Status == 200 {
			href = keysLink(ans.Body)
		}
		if out := a.fetchKeys(acct, id, href); out == "accept" || out == "same" {
			return a.heldOf(acct, id)
		}
		return nil
	}
	if c.KeysFetched != 0 && now()-c.KeysFetched < refetchGap {
		return nil
	}
	href := c.Hrefs["keys"]
	if href == "" {
		if c.Peer == "" {
			return nil
		}
		ans, err := a.f.Signed(a.ctx, sign, http.MethodGet, c.Peer, nil, "")
		if err != nil {
			a.saveFetched(acct, id)
			return nil
		}
		if ans.Status == 200 {
			href = keysLink(ans.Body)
		}
	}
	if a.fetchKeys(acct, id, href) == "" {
		a.saveFetched(acct, id)
		return nil
	}
	return a.heldOf(acct, id)
}

// ---------------------------------------------------------------------------------------------
// verify and the safety number (12 section 7; 20 section 10)

func verifyFields(c *Conn) []*Field {
	var kids []Opt
	if held := c.heldKeys(); held != nil {
		kids = append(kids, Opt{held.RootKid, held.RootKid})
	}
	if c.PeerKeys != nil {
		if offered := readSetText(c.PeerKeys.Offered); offered != nil && (len(kids) == 0 || kids[0].Value != offered.RootKid) {
			kids = append(kids, Opt{offered.RootKid, offered.RootKid})
		}
	}
	return []*Field{req(choice("verified", "Verified", verifiedOpts)), req(choice("root-kid", "Root key", kids))}
}

// verify applies a checked verify; it gives the field error, or "".
func verify(c *Conn, verified, rootKid string) string {
	held := c.heldKeys()
	var offered *KeySet
	if c.PeerKeys != nil {
		offered = readSetText(c.PeerKeys.Offered)
	}
	switch {
	case held != nil && rootKid == held.RootKid:
		c.Verified = verified
	case offered != nil && rootKid == offered.RootKid:
		pk := c.pk()
		pk.JWS = offered.JWS
		pk.Offered = ""
		pk.Conflict = ""
		c.Verified = verified
	default:
		return "not the root held or offered"
	}
	return ""
}

// verifyConn answers verify on the owner's connection. Called under the lock.
func (a *App) verifyConn(q *Q, c *Conn) {
	if c.heldKeys() == nil {
		q.problem(409, "This connection does not offer verify now.")
		return
	}
	f, ok := q.body(maxBody, false)
	if !ok {
		return
	}
	verified, _ := f.Text("verified", 32, true)
	if verified != "" && !f.has("verified") && !verifiedValue(verified) {
		f.fail("verified", "Not one of the options.")
	}
	rootKid, _ := f.Text("root-kid", 128, true)
	if errs := f.Errs(); len(errs) > 0 {
		q.invalid(errs)
		return
	}
	if !a.shown(c, "verify") {
		q.problem(409, "This connection does not offer verify now.")
		return
	}
	if why := verify(c, verified, rootKid); why != "" {
		q.invalidField("root-kid", why)
		return
	}
	a.st.putConn(c)
	q.changed(a.connRes(c, a.st.entries(c.Account), a.st.views(c.Account)), "")
}

func (a *App) safetyNumberOf(c *Conn) string {
	mine := a.st.ownerKeys(c.Account)
	theirs := c.heldKeys()
	if mine == nil || theirs == nil {
		return ""
	}
	return safetyNumber(mine.Root, theirs.Root)
}

// ---------------------------------------------------------------------------------------------
// Vouches (12 section 10)

func vouchFactsOf(v *Vouch) *vouchFacts {
	f, err := vouchShape(v.chainAny(), "")
	if err != nil {
		return &vouchFacts{}
	}
	return f
}

func (a *App) vouchURL(acct, id string) string { return a.ownerURL(acct) + "/vouches/" + id }

func (a *App) vouchSummary(acct string, v *Vouch) *Res {
	f := vouchFactsOf(v)
	r := &Res{Type: "owner-vouch-summary", Title: f.Org + ": " + f.Role}
	r.Members.Put("id", v.ID)
	r.Members.Put("org", f.Org)
	r.Members.Put("role", f.Role)
	r.Members.Put("until", Time(f.Until))
	r.Links = []Link{{"self", a.vouchURL(acct, v.ID), ""}}
	return r
}

func (a *App) vouchRes(acct string, v *Vouch, views []*View) *Res {
	self := a.vouchURL(acct, v.ID)
	f := vouchFactsOf(v)
	r := &Res{Type: "owner-vouch", Title: f.Org + ": " + f.Role}
	r.Members.Put("id", v.ID)
	r.Members.Put("org", f.Org)
	r.Members.Put("role", f.Role)
	r.Members.Put("until", Time(f.Until))
	r.Members.Put("chain", IDs(v.Chain))
	shown := IDs{}
	for _, w := range views {
		if contains(v.Views, w.ID) {
			shown = append(shown, w.ID)
		}
	}
	r.Members.Put("views", shown)
	r.Links = []Link{{"self", self, ""}}
	r.Actions = []*Action{
		{Name: "update", Href: self + "/update", Fields: []*Field{listField("views", "Shown in", a.viewOpts(views))}},
		{Name: "remove", Href: self + "/remove"},
	}
	return r
}

func (a *App) vouchesRes(acct string) *Res {
	o := a.ownerURL(acct)
	r := &Res{Type: "owner-vouches", Title: "Vouches"}
	items := []*Res{}
	for _, v := range a.st.vouches(acct) {
		items = append(items, a.vouchSummary(acct, v))
	}
	r.Members.Put("vouches", items)
	r.Links = []Link{{"self", o + "/vouches", ""}, {"owner", o, ""}}
	r.Actions = []*Action{{Name: "add", Href: o + "/vouches/add", Fields: []*Field{
		req(&Field{Name: "chain", Type: "json", Max: 8192, Label: "Chain"}),
		listField("views", "Shown in", a.viewOpts(a.st.views(acct))),
	}}}
	return r
}

// knownViews adds a 422 for each id that is not a view.
func knownViews(f *Fields, ids []string, views []*View) {
	for _, id := range ids {
		found := false
		for _, v := range views {
			found = found || v.ID == id
		}
		if !found {
			f.fail("views", "No view "+id+".")
			return
		}
	}
}

func (a *App) vouchesPath(q *Q, rest []string) {
	acct := q.acct.Name
	list := a.ownerURL(acct) + "/vouches"
	views := a.st.views(acct)
	if len(rest) == 0 {
		if q.get() {
			q.show(a.vouchesRes(acct))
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
		chain, present := f.JSON("chain", 8192)
		if !present && !f.has("chain") {
			f.fail("chain", "Required.")
		}
		chosen, _ := f.List("views")
		knownViews(f, chosen, views)
		if errs := f.Errs(); len(errs) > 0 {
			q.invalid(errs)
			return
		}
		ks := a.st.ownerKeys(acct)
		if ks == nil {
			q.problem(409, "Publish a key set first: a vouch names your root.")
			return
		}
		held := a.st.vouches(acct)
		if len(held) >= mostVouches {
			q.problem(409, "You hold "+strconv.Itoa(mostVouches)+" vouches, the most there may be. Remove one first.")
			return
		}
		if _, err := vouchShape(chain, ks.RootKid); err != nil {
			q.invalidField("chain", "the chain fails 21, section 4.3: "+refusedReason(err))
			return
		}
		v := &Vouch{ID: a.st.newVouchID(acct), Pos: 1, Views: chosen}
		for _, h := range held {
			if h.Pos >= v.Pos {
				v.Pos = h.Pos + 1
			}
		}
		for _, s := range chain.([]any) {
			v.Chain = append(v.Chain, s.(string))
		}
		if v.Views == nil {
			v.Views = []string{}
		}
		a.st.putVouch(acct, v)
		a.touched(acct)
		q.created(a.vouchRes(acct, v, views), list)
		return
	}
	v := a.st.vouch(acct, rest[0])
	if v == nil || len(rest) > 2 {
		q.problem(404, "No such vouch.")
		return
	}
	if len(rest) == 1 {
		if q.get() {
			q.show(a.vouchRes(acct, v, views))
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
		chosen, present := f.List("views")
		knownViews(f, chosen, views)
		if errs := f.Errs(); len(errs) > 0 {
			q.invalid(errs)
			return
		}
		if present {
			v.Views = chosen
			a.st.putVouch(acct, v)
			a.touched(acct)
		}
		q.changed(a.vouchRes(acct, v, views), list)
	case "remove":
		if !q.post() {
			return
		}
		if _, ok := q.body(maxBody, true); !ok {
			return
		}
		a.st.deleteVouch(acct, v.ID)
		a.touched(acct)
		q.none(list)
	default:
		q.problem(404, "No such resource.")
	}
}
