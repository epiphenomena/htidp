package main

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha1"
	"crypto/sha256"
	"database/sql"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"io"
	"net/http"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

// Level 4 on the host: relay servers and their credentials (40 §9). Signals need little else
// from the host: step 2 of the inbox check (inbox.go), the notice's kind and push TTL, and the
// 60-second lane of delivery live in messaging.go.

const (
	turnTTL  = 86400       // 40 §9: the draft's own suggestion
	iceReuse = turnTTL / 2 // a list is given out again until half its life is gone (decision 222)
	cfAPI    = "https://rtc.live.cloudflare.com/v1/turn/keys/%s/credentials/generate-ice-servers"
)

// iceURLRE is 40 §9's ^(stun|turns?):[^\s]{1,2040}$; Go's regexp counts to 1000 at most, so
// the length is checked apart (iceURLOk).
var iceURLRE = regexp.MustCompile(`^(stun|turns?):\S+$`)

func iceURLOk(u string) bool {
	_, rest, _ := strings.Cut(u, ":")
	return iceURLRE.MatchString(u) && utf8.RuneCountInString(rest) <= 2040
}

// Relay is what the operator set: HTIDP_STUN_URLS and HTIDP_TURN_URLS (spaces between), with
// HTIDP_TURN_SECRET; and HTIDP_CF_TURN_KEY_ID with HTIDP_CF_TURN_TOKEN for Cloudflare's relay.
type Relay struct {
	StunURLs, TurnURLs []string
	TurnSecret         string
	CFKeyID, CFToken   string
	cfURL              string       // the API, with %s for the key id; tests point it elsewhere
	client             *http.Client // for Cloudflare only: the guarded fetcher refuses no host here
}

func relayFromEnv(get func(string) string) Relay {
	return Relay{StunURLs: strings.Fields(get("HTIDP_STUN_URLS")), TurnURLs: strings.Fields(get("HTIDP_TURN_URLS")),
		TurnSecret: get("HTIDP_TURN_SECRET"), CFKeyID: get("HTIDP_CF_TURN_KEY_ID"), CFToken: get("HTIDP_CF_TURN_TOKEN"),
		cfURL: cfAPI, client: &http.Client{Timeout: 10 * time.Second}}
}

// mark is a digest of all five settings, so that a change of them is not hidden by a stored
// list. The secrets go in only through the hash.
func (r Relay) mark() string {
	b, _ := json.Marshal([]any{r.StunURLs, r.TurnURLs, r.TurnSecret, r.CFKeyID, r.CFToken})
	h := sha256.Sum256(b)
	return hex.EncodeToString(h[:8])
}

// turnCredential is draft-uberti-behave-turn-rest-00 §2.2: the username is the expiry and the
// account's id, and the credential is base64 of HMAC-SHA1 of it under the shared secret.
func turnCredential(secret, id string, t int64) (username, credential string, expires int64) {
	expires = t + turnTTL
	username = strconv.FormatInt(expires, 10) + ":" + id
	m := hmac.New(sha1.New, []byte(secret))
	m.Write([]byte(username))
	return username, base64.StdEncoding.EncodeToString(m.Sum(nil)), expires
}

// newTurnID names the account to the relay and nothing else: 12 random characters of base64url.
func newTurnID() string {
	b := make([]byte, 9)
	rand.Read(b)
	return base64.RawURLEncoding.EncodeToString(b)
}

// portOf is the port of a stun:, turn: or turns: URL (RFC 7064, RFC 7065), or -1 for none.
func portOf(u string) int {
	_, rest, _ := strings.Cut(u, ":")
	rest, _, _ = strings.Cut(rest, "?")
	if strings.HasPrefix(rest, "[") {
		if i := strings.Index(rest, "]"); i >= 0 {
			rest = rest[i+1:]
		}
	}
	i := strings.LastIndex(rest, ":")
	if i < 0 {
		return -1
	}
	tail := rest[i+1:]
	if tail == "" || strings.Trim(tail, "0123456789") != "" {
		return -1
	}
	n, err := strconv.Atoi(tail)
	if err != nil {
		return -1
	}
	return n
}

// iceServer is one server as stored and shown.
type iceServer struct {
	URLs       []string `json:"urls"`
	Username   string   `json:"username,omitempty"`
	Credential string   `json:"credential,omitempty"`
}

// fromCloudflare reads the iceServers of Cloudflare's answer: one object or a list, a URL or a
// list of them. URLs on port 53 are left out (browsers block them), and a server left with no
// URL is dropped.
func fromCloudflare(v any) []iceServer {
	m, _ := v.(map[string]any)
	found := m["iceServers"]
	if one, ok := found.(map[string]any); ok {
		found = []any{one}
	}
	list, _ := found.([]any)
	out := []iceServer{}
	for _, x := range list {
		s, ok := x.(map[string]any)
		if !ok {
			continue
		}
		var urls []any
		switch u := s["urls"].(type) {
		case string:
			urls = []any{u}
		case []any:
			urls = u
		}
		srv := iceServer{}
		for _, u := range urls {
			if str, ok := u.(string); ok && iceURLOk(str) && portOf(str) != 53 {
				srv.URLs = append(srv.URLs, str)
			}
		}
		if len(srv.URLs) == 0 {
			continue
		}
		user, ok1 := s["username"].(string)
		cred, ok2 := s["credential"].(string)
		if ok1 && ok2 {
			srv.Username, srv.Credential = user, cred
		}
		out = append(out, srv)
	}
	return out
}

// cloudflareServers asks Cloudflare's relay for servers, or nil when its API did not answer: no
// response, a status other than 200 or 201, or a body with no iceServers object or list. Unlocked.
func (r Relay) cloudflareServers(ctx context.Context) []iceServer {
	body, _ := json.Marshal(map[string]int{"ttl": turnTTL})
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, strings.Replace(r.cfURL, "%s", url.PathEscape(r.CFKeyID), 1),
		bytes.NewReader(body))
	if err != nil {
		return nil
	}
	req.Header.Set("Authorization", "Bearer "+r.CFToken)
	req.Header.Set("Content-Type", "application/json")
	ans, err := r.client.Do(req)
	if err != nil {
		return nil
	}
	defer ans.Body.Close()
	raw, err := io.ReadAll(io.LimitReader(ans.Body, 65536))
	if err != nil || (ans.StatusCode != 200 && ans.StatusCode != 201) {
		return nil
	}
	var v any
	if json.Unmarshal(raw, &v) != nil {
		return nil
	}
	// A body with no iceServers object or list is no answer (decision 238).
	m, _ := v.(map[string]any)
	switch m["iceServers"].(type) {
	case map[string]any, []any:
	default:
		return nil
	}
	return fromCloudflare(v)
}

// heldIce is the list last given out, kept until half its life is gone or the settings change.
type heldIce struct {
	Mark    string      `json:"mark"`
	Made    int64       `json:"made"`
	Servers []iceServer `json:"servers"`
	Expires int64       `json:"expires,omitempty"`
}

// turnID is the account's relay id, made the first time it is needed. Locked.
func (a *App) turnID(acct string) string {
	var id sql.NullString
	a.st.db.QueryRow(`SELECT turn_id FROM ice WHERE account = ?`, acct).Scan(&id)
	if id.String != "" {
		return id.String
	}
	ident := newTurnID()
	a.st.exec(`INSERT INTO ice (account, turn_id) VALUES (?, ?) ON CONFLICT (account) DO UPDATE SET turn_id = excluded.turn_id`, acct, ident)
	return ident
}

// iceServers are the servers and when their credentials expire (0 for none). One list is given
// out until half its life is gone, so that two reads close together say the same thing. Unlocked.
func (a *App) iceServers(acct string) ([]iceServer, int64) {
	r, mark := a.relay, a.relay.mark()
	a.mu.Lock()
	var raw sql.NullString
	a.st.db.QueryRow(`SELECT held FROM ice WHERE account = ?`, acct).Scan(&raw)
	var held heldIce
	if raw.Valid && json.Unmarshal([]byte(raw.String), &held) == nil && held.Mark == mark && now() < held.Made+iceReuse {
		a.mu.Unlock()
		return held.Servers, held.Expires
	}
	t := now()
	servers := []iceServer{}
	var expires int64
	if len(r.StunURLs) > 0 {
		servers = append(servers, iceServer{URLs: r.StunURLs})
	}
	if len(r.TurnURLs) > 0 && r.TurnSecret != "" {
		user, cred, exp := turnCredential(r.TurnSecret, a.turnID(acct), t)
		servers = append(servers, iceServer{URLs: r.TurnURLs, Username: user, Credential: cred})
		expires = exp
	}
	a.mu.Unlock()
	complete := true
	if r.CFKeyID != "" && r.CFToken != "" {
		got := r.cloudflareServers(a.ctx)
		if got == nil {
			complete = false
		}
		for _, s := range got {
			servers = append(servers, s)
			if s.Username != "" {
				if expires == 0 || t+turnTTL < expires {
					expires = t + turnTTL
				}
			}
		}
	}
	if complete {
		b, _ := json.Marshal(heldIce{mark, t, servers, expires})
		a.locked(func() {
			a.st.exec(`INSERT INTO ice (account, held) VALUES (?, ?) ON CONFLICT (account) DO UPDATE SET held = excluded.held`,
				acct, string(b))
		})
	}
	return servers, expires
}

// iceServersPath is 40 §9: GET only, and never kept by a cache. Unlocked.
func (a *App) iceServersPath(q *Q) {
	if !q.get() {
		return
	}
	servers, expires := a.iceServers(q.acct.Name)
	o := a.ownerURL(q.acct.Name)
	r := &Res{Type: "owner-ice-servers", Title: "Relay servers"}
	list := []Obj{}
	for _, s := range servers {
		item := Obj{{"urls", IDs(s.URLs)}}
		if s.Username != "" {
			item.Put("username", s.Username)
			item.Put("credential", s.Credential)
		}
		list = append(list, item)
	}
	r.Members.Put("ice-servers", list)
	if expires != 0 {
		r.Members.Put("expires", rfc(expires))
	}
	r.Links = []Link{{"self", o + "/ice-servers", ""}, {"owner", o, "Account"}}
	q.w.Header().Set("Cache-Control", "no-store")
	a.locked(func() { q.show(r) })
}
