package main

// Level 2 keys: key sets, signed requests and responses, safety numbers, vouch shapes.
//
// Pure: bytes and strings in, bytes and strings out, no store and no clock of its own.
// Ed25519 and SHA-256 come from the standard library and nothing else. The RFC 9421 signature
// base is written by hand, since only the few components of 20 section 9 are used. The same
// rules as hosts/python/src/htidp_host/keys.py and hosts/ts/src/keys.ts, in the same order.

import (
	"bytes"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"io"
	"math/big"
	"net/http"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
	"unicode/utf8"
)

const (
	maxJWS       = 16382 // 20 section 7.4
	maxSeq       = 1<<53 - 1
	maxVouch     = 2048 // 21 section 4.2
	mostLinks    = 3
	yearSecs     = 366 * 86400
	skew         = 300 // 20 section 9.2, rule 3
	sigLabel     = "htidp"
	peerRequests = "peer-requests"
	mayCard      = "card"
)

var (
	b64uRE   = regexp.MustCompile(`^[A-Za-z0-9_-]*$`)
	b64RE    = regexp.MustCompile(`^[A-Za-z0-9+/]*={0,2}$`)
	timeRE   = regexp.MustCompile(`^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$`)
	idRE     = regexp.MustCompile(`^[A-Za-z0-9_-]{1,64}$`)
	dnsLabel = `[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?`
	domainRE = regexp.MustCompile(`^` + dnsLabel + `(?:\.` + dnsLabel + `)+$`)
	inputRE  = regexp.MustCompile(`^\(((?:"[^"]*"(?:;req)?\s*)*)\)((?:;[a-z0-9_.*-]+(?:=(?:"[^"]*"|[^;]*))?)*)$`)
	compRE   = regexp.MustCompile(`"[^"]*"(?:;req)?`)
	intRE    = regexp.MustCompile(`^[+-]?[0-9]+$`)
)

// Refused is a key set or vouch refused, with the reason name of 20 section 7.3 or 21 section 4.3.
type Refused struct{ Reason, Why string }

func (r *Refused) Error() string {
	if r.Why != "" {
		return r.Reason + ": " + r.Why
	}
	return r.Reason
}

func refuse(reason, why string) *Refused { return &Refused{reason, why} }

// --- encodings (20 section 3) ----------------------------------------------------------------

func b64u(raw []byte) string { return base64.RawURLEncoding.EncodeToString(raw) }

// b64 is standard base64 with padding, as RFC 9421 and RFC 9530 headers carry it.
func b64(raw []byte) string { return base64.StdEncoding.EncodeToString(raw) }

// unb64u is strict base64url: no padding, and it must encode back to the same text.
func unb64u(text string) ([]byte, bool) {
	if !b64uRE.MatchString(text) || len(text)%4 == 1 {
		return nil, false
	}
	raw, err := base64.RawURLEncoding.DecodeString(text)
	if err != nil || b64u(raw) != text {
		return nil, false
	}
	return raw, true
}

func unb64(text string) ([]byte, bool) {
	if !b64RE.MatchString(text) || len(text)%4 != 0 {
		return nil, false
	}
	raw, err := base64.StdEncoding.DecodeString(text)
	if err != nil || b64(raw) != text {
		return nil, false
	}
	return raw, true
}

func sha(raw []byte) []byte {
	h := sha256.Sum256(raw)
	return h[:]
}

func kidOf(key []byte) string { return "sha256:" + b64u(sha(key)) }

func isKey(v any) bool {
	s, ok := v.(string)
	if !ok {
		return false
	}
	raw, ok := unb64u(s)
	return ok && len(raw) == 32
}

func isKid(v any) bool {
	s, ok := v.(string)
	return ok && len(s) == 50 && strings.HasPrefix(s, "sha256:") && isKey(s[7:])
}

func isTime(v any) bool {
	s, ok := v.(string)
	if !ok || !timeRE.MatchString(s) {
		return false
	}
	_, err := time.Parse("2006-01-02T15:04:05Z", s)
	return err == nil
}

// seconds reads a time of 20 section 3; a bad one reads as 0, long past.
func seconds(s string) int64 {
	t, err := time.Parse("2006-01-02T15:04:05Z", s)
	if err != nil {
		return 0
	}
	return t.Unix()
}

func isoTime(t int64) string { return time.Unix(t, 0).UTC().Format("2006-01-02T15:04:05Z") }

// --- Ed25519 ---------------------------------------------------------------------------------

func signWith(seed, message []byte) []byte {
	return ed25519.Sign(ed25519.NewKeyFromSeed(seed), message)
}

func publicOf(seed []byte) []byte {
	return []byte(ed25519.NewKeyFromSeed(seed).Public().(ed25519.PublicKey))
}

func verifies(key, message, signature []byte) bool {
	if len(key) != ed25519.PublicKeySize || len(signature) != ed25519.SignatureSize {
		return false
	}
	return ed25519.Verify(ed25519.PublicKey(key), message, signature)
}

// --- strict JSON (20 section 7.3, step 2) ------------------------------------------------------
//
// encoding/json keeps the last of two members with one name; the spec refuses both. This reader
// walks the tokens, refuses a name twice (compared after unescaping), and reads a number written
// with a fraction or an exponent as a fraction, so that `"seq":1.0` is not an integer. An integer
// is a json.Number.

type fraction string

type badJSON struct{ why string }

func strictJSON(raw []byte) (v any, err error) {
	if !utf8.Valid(raw) {
		return nil, refuse("form", "not UTF-8")
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	defer func() {
		if p := recover(); p != nil {
			if r, ok := p.(*Refused); ok {
				err = r
				return
			}
			if b, ok := p.(badJSON); ok {
				err = refuse("form", b.why)
				return
			}
			panic(p)
		}
	}()
	next := func() json.Token {
		t, e := dec.Token()
		if e != nil {
			panic(badJSON{"not JSON"})
		}
		return t
	}
	var value func(t json.Token) any
	value = func(t json.Token) any {
		switch x := t.(type) {
		case json.Delim:
			switch x {
			case '{':
				obj := map[string]any{}
				for dec.More() {
					k, ok := next().(string)
					if !ok {
						panic(badJSON{"a name is not a string"})
					}
					if _, dup := obj[k]; dup {
						panic(refuse("form", "names "+k+" twice"))
					}
					obj[k] = value(next())
				}
				next() // }
				return obj
			case '[':
				arr := []any{}
				for dec.More() {
					arr = append(arr, value(next()))
				}
				next() // ]
				return arr
			}
			panic(badJSON{"not JSON"})
		case json.Number:
			if strings.ContainsAny(string(x), ".eE") {
				return fraction(x)
			}
			return x
		}
		return t // string, bool, nil
	}
	v = value(next())
	if _, e := dec.Token(); e != io.EOF {
		return nil, refuse("form", "text after the value")
	}
	return v, nil
}

func strictObject(raw []byte, part string) map[string]any {
	v, err := strictJSON(raw)
	if err != nil {
		panic(refuse("form", part+": "+err.Error()))
	}
	m, ok := v.(map[string]any)
	if !ok {
		panic(refuse("form", part+" is not an object"))
	}
	return m
}

type compact struct {
	input, signature []byte
	header, payload  map[string]any
}

// readCompact checks the too-long and form parts of a compact JWS. It panics with *Refused.
func readCompact(token any, most int) *compact {
	s, ok := token.(string)
	if !ok {
		panic(refuse("form", "not a string"))
	}
	if len(s) > most {
		panic(refuse("too-long", fmt.Sprintf("%d bytes, more than %d", len(s), most)))
	}
	parts := strings.Split(s, ".")
	if len(parts) != 3 {
		panic(refuse("form", "not three parts"))
	}
	var raw [3][]byte
	for i, p := range parts {
		if raw[i], ok = unb64u(p); !ok {
			panic(refuse("form", "not base64url"))
		}
	}
	return &compact{
		input:     []byte(parts[0] + "." + parts[1]),
		signature: raw[2],
		header:    strictObject(raw[0], "header"),
		payload:   strictObject(raw[1], "payload"),
	}
}

// catch turns a *Refused panic into an error.
func catch(err *error) {
	if p := recover(); p != nil {
		if r, ok := p.(*Refused); ok {
			*err = r
			return
		}
		panic(p)
	}
}

// --- key sets (20 section 7) -------------------------------------------------------------------

type hostEntry struct {
	Kid, Key string
	May      []string
	Until    int64
}

type KeySet struct {
	JWS      string
	Payload  map[string]any
	Root     []byte
	RootKid  string
	RootText string
	Seq      int64
	Hosts    []hostEntry
}

// HostKey is the host key with this kid, if it may do `may` and its `until` is still to come.
func (k *KeySet) HostKey(kid, may string, now int64) []byte {
	for _, h := range k.Hosts {
		if h.Kid == kid && h.Until > now && contains(h.May, may) {
			raw, _ := unb64u(h.Key)
			return raw
		}
	}
	return nil
}

func (k *KeySet) Lists(may string, now int64) bool {
	for _, h := range k.Hosts {
		if h.Until > now && contains(h.May, may) {
			return true
		}
	}
	return false
}

func contains(list []string, s string) bool {
	for _, x := range list {
		if x == s {
			return true
		}
	}
	return false
}

func cpLen(s string) int { return utf8.RuneCountInString(s) }

var (
	readCacheMu sync.Mutex
	readCache   = map[string]*KeySet{}
)

// readKeySet is 20 section 7.3, in its order. The error is a *Refused with the reason name.
func readKeySet(jws any) (set *KeySet, err error) {
	if s, ok := jws.(string); ok {
		readCacheMu.Lock()
		hit := readCache[s]
		readCacheMu.Unlock()
		if hit != nil {
			return hit, nil
		}
	}
	defer catch(&err)
	c := readCompact(jws, maxJWS)
	h, p := c.header, c.payload
	if alg, _ := h["alg"].(string); alg != "EdDSA" || h["alg"] == nil {
		panic(refuse("header", ""))
	}
	if _, ok := h["kid"]; !ok {
		panic(refuse("header", ""))
	}
	if _, ok := h["crit"]; ok {
		panic(refuse("header", ""))
	}
	bad := func(why string) { panic(refuse("payload", why)) }
	need := func(o map[string]any, what string, names ...string) {
		for _, m := range names {
			if _, ok := o[m]; !ok {
				bad(what + m + " missing")
			}
		}
	}
	key := func(v any, what string) {
		if !isKey(v) {
			bad(what + " is not a key")
		}
	}
	kid := func(v any, what string) {
		if !isKid(v) {
			bad(what + " is not a kid")
		}
	}
	when := func(v any, what string) {
		if !isTime(v) {
			bad(what + " is not a time")
		}
	}
	items := func(name string, most int) []any {
		v, ok := p[name].([]any)
		if !ok {
			bad(name + " is not a list")
		}
		if len(v) > most {
			bad(fmt.Sprintf("%s holds %d, at most %d", name, len(v), most))
		}
		return v
	}
	need(p, "", "type", "root", "seq", "issued", "devices", "hosts", "revoked")
	if p["type"] != "key-set" {
		bad("type")
	}
	key(p["root"], "root")
	n, ok := p["seq"].(json.Number)
	seq, e := n.Int64()
	if !ok || e != nil || seq < 1 || seq > maxSeq {
		bad("seq out of range")
	}
	when(p["issued"], "issued")
	var listed [][2]string
	for _, x := range items("devices", 16) {
		d, ok := x.(map[string]any)
		if !ok {
			bad("a device is not an object")
		}
		need(d, "device ", "kid", "name", "sign", "seal", "added")
		kid(d["kid"], "device kid")
		if name, ok := d["name"].(string); !ok || cpLen(name) < 1 || cpLen(name) > 40 {
			bad("device name")
		}
		key(d["sign"], "sign")
		key(d["seal"], "seal")
		when(d["added"], "added")
		listed = append(listed, [2]string{d["kid"].(string), d["sign"].(string)})
	}
	var hosts []hostEntry
	for _, x := range items("hosts", 4) {
		ho, ok := x.(map[string]any)
		if !ok {
			bad("a host key is not an object")
		}
		need(ho, "host ", "kid", "key", "may", "until")
		kid(ho["kid"], "host kid")
		key(ho["key"], "host key")
		may, ok := ho["may"].([]any)
		if !ok || len(may) < 1 || len(may) > 8 {
			bad("may")
		}
		var mays []string
		for _, m := range may {
			s, ok := m.(string)
			if !ok {
				bad("may")
			}
			mays = append(mays, s)
		}
		when(ho["until"], "until")
		hosts = append(hosts, hostEntry{ho["kid"].(string), ho["key"].(string), mays, seconds(ho["until"].(string))})
		listed = append(listed, [2]string{ho["kid"].(string), ho["key"].(string)})
	}
	var revoked []string
	for _, r := range items("revoked", 32) {
		kid(r, "revoked kid")
		revoked = append(revoked, r.(string))
	}

	rootText := p["root"].(string)
	root, _ := unb64u(rootText)
	rootKid := kidOf(root)
	if h["kid"] != rootKid {
		panic(refuse("kid", ""))
	}
	if !verifies(root, c.input, c.signature) {
		panic(refuse("signature", ""))
	}
	seen := map[string]bool{}
	for _, kv := range listed {
		raw, _ := unb64u(kv[1])
		if kv[0] != kidOf(raw) {
			panic(refuse("keys", kv[0]+" is not the kid of its key"))
		}
	}
	for _, kv := range listed {
		if seen[kv[0]] {
			panic(refuse("keys", "a kid twice"))
		}
		seen[kv[0]] = true
	}
	for _, r := range revoked {
		if seen[r] {
			panic(refuse("keys", "a revoked kid is listed"))
		}
	}
	set = &KeySet{JWS: jws.(string), Payload: p, Root: root, RootKid: rootKid, RootText: rootText, Seq: seq, Hosts: hosts}
	readCacheMu.Lock()
	if len(readCache) > 500 {
		readCache = map[string]*KeySet{}
	}
	readCache[set.JWS] = set
	readCacheMu.Unlock()
	return set, nil
}

// readSetText reads a stored or sent set that is known to be text; nil when it fails §7.3.
func readSetText(jws string) *KeySet {
	if jws == "" {
		return nil
	}
	k, err := readKeySet(jws)
	if err != nil {
		return nil
	}
	return k
}

// seqOutcome is 20 section 8.3: accept, same, conflict, lower or new-root.
func seqOutcome(held, next *KeySet) string {
	switch {
	case held == nil:
		return "accept"
	case held.JWS == next.JWS:
		return "same"
	case held.RootText != next.RootText:
		return "new-root"
	case next.Seq > held.Seq:
		return "accept"
	case next.Seq == held.Seq:
		return "conflict"
	}
	return "lower"
}

// safetyNumber is 20 section 10.2.
func safetyNumber(a, b []byte) string {
	if bytes.Compare(a, b) > 0 {
		a, b = b, a
	}
	d := sha(append(append([]byte{}, a...), b...))
	n := new(big.Int).SetBytes(d)
	n.Mod(n, new(big.Int).Exp(big.NewInt(10), big.NewInt(60), nil))
	digits := fmt.Sprintf("%060s", n.String())
	groups := make([]string, 0, 12)
	for i := 0; i < 60; i += 5 {
		groups = append(groups, digits[i:i+5])
	}
	return strings.Join(groups, " ")
}

// --- signed requests and responses (20 section 9) ----------------------------------------------

func contentDigest(body []byte) string { return "sha-256=:" + b64(sha(body)) + ":" }

type line struct{ name, value string }

func sigParams(lines []line, created int64, keyid string) string {
	names := make([]string, len(lines))
	for i, l := range lines {
		names[i] = l.name
	}
	return "(" + strings.Join(names, " ") + ");created=" + strconv.FormatInt(created, 10) + `;keyid="` + keyid + `"`
}

func sigBase(lines []line, params string) []byte {
	var b strings.Builder
	for _, l := range lines {
		b.WriteString(l.name + ": " + l.value + "\n")
	}
	b.WriteString(`"@signature-params": ` + params)
	return []byte(b.String())
}

func requestLines(method, uri string, body []byte) []line {
	lines := []line{{`"@method"`, strings.ToUpper(method)}, {`"@target-uri"`, uri}}
	if len(body) > 0 {
		lines = append(lines, line{`"content-digest"`, contentDigest(body)})
	}
	return lines
}

func responseLines(status int, body []byte, requestURI string) []line {
	return []line{{`"@status"`, strconv.Itoa(status)}, {`"content-digest"`, contentDigest(body)}, {`"@target-uri";req`, requestURI}}
}

// requestBase is the signature base of a request and its parameters (20 section 9.1).
func requestBase(method, uri string, body []byte, created int64, keyid string) ([]byte, string) {
	lines := requestLines(method, uri, body)
	p := sigParams(lines, created, keyid)
	return sigBase(lines, p), p
}

func responseBase(status int, body []byte, requestURI string, created int64, keyid string) ([]byte, string) {
	lines := responseLines(status, body, requestURI)
	p := sigParams(lines, created, keyid)
	return sigBase(lines, p), p
}

// signRequest gives the headers that sign one request (20 section 9.1).
func signRequest(seed []byte, keyid, method, uri string, body []byte, created int64) http.Header {
	b, p := requestBase(method, uri, body, created, keyid)
	h := http.Header{}
	h.Set("Signature-Input", sigLabel+"="+p)
	h.Set("Signature", sigLabel+"=:"+b64(signWith(seed, b))+":")
	if len(body) > 0 {
		h.Set("Content-Digest", contentDigest(body))
	}
	return h
}

func signResponse(seed []byte, keyid string, status int, body []byte, requestURI string, created int64) http.Header {
	b, p := responseBase(status, body, requestURI, created, keyid)
	h := http.Header{}
	h.Set("Content-Digest", contentDigest(body))
	h.Set("Signature-Input", sigLabel+"="+p)
	h.Set("Signature", sigLabel+"=:"+b64(signWith(seed, b))+":")
	return h
}

// member is the value of one dictionary member of a structured field, split on top-level commas.
func member(header, label string) (string, bool) {
	if header == "" {
		return "", false
	}
	depth, quoted, start := 0, false, 0
	var parts []string
	for i := 0; i < len(header); i++ {
		ch := header[i]
		switch {
		case ch == '"' && (i == 0 || header[i-1] != '\\'):
			quoted = !quoted
		case !quoted && ch == '(':
			depth++
		case !quoted && ch == ')':
			depth--
		case !quoted && depth == 0 && ch == ',':
			parts = append(parts, header[start:i])
			start = i + 1
		}
	}
	parts = append(parts, header[start:])
	for _, part := range parts {
		t := strings.TrimSpace(part)
		if eq := strings.Index(t, "="); eq >= 0 && strings.TrimSpace(t[:eq]) == label {
			return strings.TrimSpace(t[eq+1:]), true
		}
	}
	return "", false
}

type signature struct {
	components []string
	params     string
	created    int64
	keyid      string
	sig        []byte
}

// joined reads every value of a header as one comma-separated field.
func joined(h http.Header, name string) string { return strings.Join(h.Values(name), ", ") }

// readSignature is rules 1 and 2 of 20 section 9.2, the form only: the htidp member of each header.
func readSignature(h http.Header) *signature {
	si, ok1 := member(joined(h, "Signature-Input"), sigLabel)
	sv, ok2 := member(joined(h, "Signature"), sigLabel)
	if !ok1 || !ok2 {
		return nil
	}
	m := inputRE.FindStringSubmatch(si)
	if m == nil || !(strings.HasPrefix(sv, ":") && strings.HasSuffix(sv, ":") && len(sv) > 2) {
		return nil
	}
	ps := map[string]string{}
	for _, p := range strings.Split(m[2], ";")[1:] {
		if eq := strings.Index(p, "="); eq < 0 {
			ps[p] = ""
		} else if _, dup := ps[p[:eq]]; !dup {
			ps[p[:eq]] = p[eq+1:]
		}
	}
	created, ok1 := ps["created"]
	keyid, ok2 := ps["keyid"]
	if !ok1 || !ok2 {
		return nil
	}
	c := strings.TrimSpace(created)
	if !intRE.MatchString(c) {
		return nil
	}
	n, err := strconv.ParseInt(c, 10, 64)
	if err != nil {
		return nil
	}
	if !(strings.HasPrefix(keyid, `"`) && strings.HasSuffix(keyid, `"`) && len(keyid) >= 2) {
		return nil
	}
	sig, ok := unb64(sv[1 : len(sv)-1])
	if !ok {
		return nil
	}
	return &signature{compRE.FindAllString(m[1], -1), si, n, keyid[1 : len(keyid)-1], sig}
}

func sameList(a, b []string) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

// checkRequest is 20 section 9.2: "" when signed, or why not. "keyid" means the key was not
// found (the caller may fetch the peer's keys again and try once more).
func checkRequest(h http.Header, method, uri string, body []byte, now int64, keys *KeySet) string {
	sig := readSignature(h)
	if sig == nil {
		return "no signature"
	}
	want := []string{`"@method"`, `"@target-uri"`}
	if len(body) > 0 {
		want = append(want, `"content-digest"`)
	}
	if !sameList(sig.components, want) {
		return "components"
	}
	if d := now - sig.created; d > skew || d < -skew {
		return "created"
	}
	if len(body) > 0 {
		got, ok := member(joined(h, "Content-Digest"), "sha-256")
		if !ok || "sha-256="+got != contentDigest(body) {
			return "digest"
		}
	}
	key := keys.HostKey(sig.keyid, peerRequests, now)
	if key == nil {
		return "keyid"
	}
	if !verifies(key, sigBase(requestLines(method, uri, body), sig.params), sig.sig) {
		return "signature"
	}
	return ""
}

// checkResponse is 20 section 9.4: signed by a host key of keys with card. The clock is not
// checked against created, but a host key's until still counts.
func checkResponse(h http.Header, status int, body []byte, requestURI string, keys *KeySet, now int64) bool {
	sig := readSignature(h)
	if sig == nil || !sameList(sig.components, []string{`"@status"`, `"content-digest"`, `"@target-uri";req`}) {
		return false
	}
	got, ok := member(joined(h, "Content-Digest"), "sha-256")
	if !ok || "sha-256="+got != contentDigest(body) {
		return false
	}
	key := keys.HostKey(sig.keyid, mayCard, now)
	if key == nil {
		return false
	}
	return verifies(key, sigBase(responseLines(status, body, requestURI), sig.params), sig.sig)
}

// --- vouches: the shape a host checks (21 section 5.2) -------------------------------------------

func isDomain(v any) bool {
	s, ok := v.(string)
	return ok && len(s) >= 1 && len(s) <= 253 && domainRE.MatchString(s)
}

// readVouch is 21 section 4.3, steps 2 to 6, for one link. It panics with *Refused.
func readVouch(token any) map[string]any {
	c := readCompact(token, maxVouch)
	h, p := c.header, c.payload
	_, crit := h["crit"]
	if h["alg"] != "EdDSA" || !isKid(h["kid"]) || crit {
		panic(refuse("header", ""))
	}
	for _, m := range []string{"type", "id", "org", "issuer", "subject", "subject-key", "role", "may-vouch", "issued", "until"} {
		if _, ok := p[m]; !ok {
			panic(refuse("payload", m+" missing"))
		}
	}
	id, _ := p["id"].(string)
	role, roleOK := p["role"].(string)
	_, mayOK := p["may-vouch"].(bool)
	ok := p["type"] == "vouch" && idRE.MatchString(id) && isDomain(p["org"]) && isKid(p["issuer"]) &&
		isKid(p["subject"]) && isKey(p["subject-key"]) && roleOK && cpLen(role) >= 1 && cpLen(role) <= 80 &&
		mayOK && isTime(p["issued"]) && isTime(p["until"])
	if !ok {
		panic(refuse("payload", "a member has the wrong form"))
	}
	span := seconds(p["until"].(string)) - seconds(p["issued"].(string))
	if !(span > 0 && span <= yearSecs) {
		panic(refuse("payload", fmt.Sprintf("until is %d s after issued", span)))
	}
	sk, _ := unb64u(p["subject-key"].(string))
	if h["kid"] != p["issuer"] || kidOf(sk) != p["subject"] {
		panic(refuse("kid", ""))
	}
	return p
}

type vouchFacts struct{ Org, Role, Until, Subject string }

// vouchShape is steps 1 to 7 of 21 section 4.3, and that the last subject is rootKid (when not
// empty). It gives org, role and until as the owner's lists show them, and the last subject.
func vouchShape(chain any, rootKid string) (f *vouchFacts, err error) {
	defer catch(&err)
	list, ok := chain.([]any)
	if !ok || len(list) < 1 || len(list) > mostLinks {
		panic(refuse("chain", "count"))
	}
	var ps []map[string]any
	for _, t := range list {
		ps = append(ps, readVouch(t))
	}
	for _, p := range ps[1:] {
		if p["org"] != ps[0]["org"] {
			panic(refuse("chain", "the links name more than one org"))
		}
	}
	for i := 1; i < len(ps); i++ {
		if ps[i]["issuer"] != ps[i-1]["subject"] {
			panic(refuse("chain", "a link's issuer is not the subject of the link before"))
		}
	}
	seen := map[any]bool{ps[0]["issuer"]: true}
	for _, p := range ps {
		if seen[p["subject"]] {
			panic(refuse("chain", "a kid twice"))
		}
		seen[p["subject"]] = true
	}
	last := ps[len(ps)-1]
	if rootKid != "" && last["subject"] != rootKid {
		panic(refuse("subject", "the last subject is not the owner's root"))
	}
	until := ps[0]["until"].(string)
	for _, p := range ps {
		if u := p["until"].(string); seconds(u) < seconds(until) {
			until = u
		}
	}
	return &vouchFacts{ps[0]["org"].(string), last["role"].(string), until, last["subject"].(string)}, nil
}

// sortedKeys gives a map's keys in order (for stable output).
func sortedKeys[V any](m map[string]V) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}
