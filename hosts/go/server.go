package main

import (
	"context"
	"encoding/json"
	"errors"
	"html/template"
	"log"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"time"
)

// App is the host. mu guards the store and is never held across a request to another host:
// a host may be its own peer.
type App struct {
	base    string // HTIDP_BASE_URL, no trailing slash
	origin  string // the origin of base
	dev     bool
	clients map[string]bool // HTIDP_CLIENT_ORIGIN
	st      *Store
	f       *Fetcher
	mu      sync.Mutex
	ctx     context.Context

	kick     chan struct{}
	inflight map[int64]bool // jobs running now; under mu

	// Level 3: the open event streams of each account (under mu), how long a stream stays
	// open, and the subject of the VAPID header.
	streams    map[string]map[chan []byte]bool
	eventsWait time.Duration
	vapidSub   string

	relay Relay // level 4: the relay servers given to the owner's client (40 §9)
}

const sessionCookie = "htidp_session"

// Q is one request being answered.
type Q struct {
	a    *App
	w    http.ResponseWriter
	r    *http.Request
	form Form
	acct *Account
	nav  []Nav
	salt string                   // joins the body in the ETag: what a side follows but does not show
	sign func([]byte) http.Header // signs a 200 JSON answer (20 §9.4)
}

type statusWriter struct {
	http.ResponseWriter
	status int
}

func (s *statusWriter) WriteHeader(code int) {
	s.status = code
	s.ResponseWriter.WriteHeader(code)
}

// Flush sends what is written so far: the event stream needs it (32 §2.2).
func (s *statusWriter) Flush() {
	if f, ok := s.ResponseWriter.(http.Flusher); ok {
		f.Flush()
	}
}

func (a *App) ServeHTTP(rw http.ResponseWriter, r *http.Request) {
	start := time.Now()
	w := &statusWriter{ResponseWriter: rw, status: 200}
	path := r.URL.Path
	defer func() {
		if p := recover(); p != nil {
			log.Printf("panic on %s %s: %v", r.Method, redact(path), p)
			if errors.Is(a.ctx.Err(), context.Canceled) {
				return
			}
			w.Header().Set("Content-Type", "text/plain; charset=utf-8")
			w.WriteHeader(500)
			w.Write([]byte("Internal error\n"))
		}
		log.Printf("%s %s %d %dms", r.Method, redact(path), w.status, time.Since(start).Milliseconds())
	}()
	h := w.Header()
	secretPath := strings.HasPrefix(path, "/i/") || strings.HasPrefix(path, "/c/") || strings.HasPrefix(path, "/f/")
	if secretPath {
		h.Set("Cache-Control", "private")
		h.Set("X-Robots-Tag", "noindex")
	} else {
		h.Set("Cache-Control", "private, no-cache")
	}
	h.Set("Referrer-Policy", "no-referrer")
	h.Set("Vary", "Accept")
	q := &Q{a: a, w: w, r: r, form: negotiate(r.Header.Get("Accept"), false)}
	if !secretPath {
		if o := r.Header.Get("Origin"); o != "" && a.clients[o] {
			h.Set("Access-Control-Allow-Origin", o)
			h.Set("Access-Control-Allow-Headers", "Authorization, Content-Type, If-None-Match")
			h.Set("Access-Control-Allow-Methods", "GET, HEAD, POST")
			h.Set("Access-Control-Expose-Headers", "ETag, Location")
			h.Add("Vary", "Origin")
			if r.Method == http.MethodOptions {
				w.WriteHeader(204)
				return
			}
		}
	}
	parts := strings.Split(strings.Trim(path, "/"), "/")
	switch {
	case path == "/healthz":
		h.Set("Content-Type", "text/plain; charset=utf-8")
		w.Write([]byte("ok\n"))
	case path == "/style.css":
		if !q.methods("GET", "HEAD") {
			return
		}
		h.Set("Content-Type", "text/css; charset=utf-8")
		h.Set("Cache-Control", "public, max-age=3600")
		h.Del("Vary")
		if r.Method == "GET" {
			w.Write([]byte(stylesheet))
		}
	case path == "/dev/clock" && a.dev:
		a.devClock(q)
	case path == "/":
		a.root(q)
	case path == "/signin":
		a.signin(q)
	case parts[0] == "i" && len(parts) >= 2:
		a.invitePath(q, parts[1], parts[2:])
	case parts[0] == "c" && len(parts) >= 2:
		a.sidePath(q, parts[1], parts[2:])
	case parts[0] == "f" && len(parts) >= 2:
		a.formPath(q, parts[1], parts[2:])
	case parts[0] == "o" && len(parts) >= 2:
		a.ownerPath(q, parts[1], parts[2:])
	default:
		q.problem(404, "No such resource.")
	}
}

// methods answers 405 when the method is not one of these.
// devClock is the host profile's dev clock (hosts/README.md, decision 220): it moves this
// host's time forward, so that a test of a 60-second rule need not wait 60 seconds.
func (a *App) devClock(q *Q) {
	if !q.post() {
		return
	}
	raw, ok := q.readRaw(4096)
	if !ok {
		return
	}
	var got map[string]any
	if len(raw) == 0 {
		raw = []byte("{}")
	}
	if json.Unmarshal(raw, &got) != nil {
		q.problem(400, "The body is not a JSON object.")
		return
	}
	n, ok := got["advance"].(float64)
	if !ok || n < 0 || n > 7*86400 {
		q.invalidField("advance", "0 to 604800 seconds.")
		return
	}
	clockAhead.Add(int64(n * 1000))
	q.w.Header().Set("Cache-Control", "no-store")
	b, _ := json.Marshal(map[string]any{"now": rfc(now())})
	q.raw(200, b, "application/json")
	select {
	case a.kick <- struct{}{}:
	default:
	}
}

func (q *Q) methods(allowed ...string) bool {
	for _, m := range allowed {
		if q.r.Method == m {
			return true
		}
	}
	q.w.Header().Set("Allow", strings.Join(allowed, ", "))
	q.problem(405, "This URL answers "+strings.Join(allowed, " and ")+".")
	return false
}

func (q *Q) get() bool  { return q.methods("GET", "HEAD") }
func (q *Q) post() bool { return q.methods("POST") }

// ---------------------------------------------------------------------------------------------
// Answers

func (q *Q) encode(res *Res) (body []byte, ctype string) {
	if q.form == JSON {
		b, err := json.Marshal(res)
		if err != nil {
			panic(err)
		}
		return b, "application/json"
	}
	return renderPage(q.a.base, res, q.nav), "text/html; charset=utf-8"
}

// resource answers a GET or HEAD with the resource in the form asked for. vc is its vCard
// form, or nil when it has none.
func (q *Q) resource(res *Res, vc []byte, filename string) {
	form := negotiate(q.r.Header.Get("Accept"), vc != nil)
	var body []byte
	var ctype string
	if form == VCard {
		body, ctype = vc, "text/vcard; charset=utf-8"
		q.w.Header().Set("Content-Disposition", `attachment; filename="`+filename+`"`)
	} else {
		body, ctype = q.encode(res)
	}
	q.raw(200, body, ctype)
}

// raw writes a 200 body with its ETag, or 304 when If-None-Match names it.
func (q *Q) raw(status int, body []byte, ctype string) {
	tag := etagOf(body)
	if q.salt != "" {
		tag = etagOf(append(append([]byte{}, body...), q.salt...))
	}
	h := q.w.Header()
	h.Set("ETag", tag)
	if status == 200 && etagMatch(q.r.Header.Get("If-None-Match"), tag) {
		q.w.WriteHeader(304)
		return
	}
	if status == 200 && ctype == "application/json" && q.sign != nil {
		for k, v := range q.sign(body) {
			h[k] = v
		}
	}
	h.Set("Content-Type", ctype)
	h.Set("Content-Length", strconv.Itoa(len(body)))
	q.w.WriteHeader(status)
	if q.r.Method != http.MethodHead {
		q.w.Write(body)
	}
}

func etagMatch(header, tag string) bool {
	for _, t := range strings.Split(header, ",") {
		t = strings.TrimSpace(t)
		if t == tag || t == "*" || strings.TrimPrefix(t, "W/") == tag {
			return true
		}
	}
	return false
}

func (q *Q) see(loc string) {
	q.w.Header().Set("Location", loc)
	q.w.WriteHeader(303)
}

// created is 00 §6 for an action that made a resource.
func (q *Q) created(res *Res, htmlLoc string) {
	if q.form != JSON {
		if htmlLoc == "" {
			htmlLoc = res.Self()
		}
		q.see(htmlLoc)
		return
	}
	q.w.Header().Set("Location", res.Self())
	body, ctype := q.encode(res)
	q.raw(201, body, ctype)
}

// changed is 00 §6 for an action that changed a resource.
func (q *Q) changed(res *Res, htmlLoc string) {
	if q.form != JSON {
		if htmlLoc == "" {
			htmlLoc = res.Self()
		}
		q.see(htmlLoc)
		return
	}
	body, ctype := q.encode(res)
	q.raw(200, body, ctype)
}

// none is 00 §6 for an action with nothing to show.
func (q *Q) none(htmlLoc string) {
	if q.form != JSON {
		q.see(htmlLoc)
		return
	}
	q.w.WriteHeader(204)
}

// ---------------------------------------------------------------------------------------------
// Errors (00 §7)

type problemOpts struct {
	errs       []FieldError
	peerStatus int
	signature  bool // a 401 that asks for a signed request (20 §9.3), not a sign-in
}

func (q *Q) problem(status int, detail string) { q.problemWith(status, detail, problemOpts{}) }

func (q *Q) invalid(errs []FieldError) {
	q.problemWith(422, "A field is missing or breaks a rule.", problemOpts{errs: errs})
}

func (q *Q) invalidField(field, detail string) { q.invalid([]FieldError{{field, detail}}) }

func (q *Q) problemWith(status int, detail string, o problemOpts) {
	title := http.StatusText(status)
	h := q.w.Header()
	h.Del("ETag")
	if o.signature {
		h.Set("WWW-Authenticate", "Signature")
		h.Set("Accept-Signature", `htidp=("@method" "@target-uri" "content-digest");keyid`)
	} else if status == 401 && q.form == JSON {
		h.Set("WWW-Authenticate", `Bearer realm="htidp"`)
	}
	var body []byte
	if q.form == JSON {
		p := Obj{{"type", "about:blank"}, {"title", title}, {"status", status}}
		p.Add("detail", detail)
		if len(o.errs) > 0 {
			var list []Obj
			for _, e := range o.errs {
				list = append(list, Obj{{"field", e.Field}, {"detail", e.Detail}})
			}
			p.Put("errors", list)
		}
		if o.peerStatus != 0 {
			p.Put("peer-status", o.peerStatus)
		}
		body, _ = json.Marshal(p)
		h.Set("Content-Type", "application/problem+json")
	} else if status == 401 && !o.signature {
		body = signInPage(q.a.base)
		h.Set("Content-Type", "text/html; charset=utf-8")
	} else {
		body = problemPage(q.a.base, status, title, detail, o)
		h.Set("Content-Type", "text/html; charset=utf-8")
	}
	h.Set("Content-Length", strconv.Itoa(len(body)))
	q.w.WriteHeader(status)
	if q.r.Method != http.MethodHead {
		q.w.Write(body)
	}
}

func problemPage(base string, status int, title, detail string, o problemOpts) []byte {
	var b strings.Builder
	b.WriteString("<h1>" + esc(title) + "</h1>\n")
	m := Obj{{"status", status}, {"title", title}}
	m.Add("detail", detail)
	if o.peerStatus != 0 {
		m.Put("peer-status", o.peerStatus)
	}
	if len(o.errs) > 0 {
		errs := []Obj{}
		for _, e := range o.errs {
			errs = append(errs, Obj{{"field", e.Field}, {"detail", e.Detail}})
		}
		m.Put("errors", errs)
	}
	writeMembers(&b, m)
	b.WriteString(`<p><a href="` + esc(base) + `/">Home</a></p>` + "\n")
	var out strings.Builder
	pageTmpl.Execute(&out, pageData{Title: title, Style: base + "/style.css", Type: "problem", Body: template.HTML(b.String())})
	return []byte(out.String())
}

// body reads an action body. With noFields, the action takes no fields: any body of any type
// is accepted and ignored (00 §5 rule 6).
func (q *Q) body(limit int64, noFields bool) (*Fields, bool) {
	if noFields {
		_, err := readBody(q.r, limit)
		var be *bodyError
		if errors.As(err, &be) && be.status == 413 {
			q.problem(413, be.detail)
			return nil, false
		}
		return (&Body{vals: map[string]any{}}).fields(), true
	}
	b, err := readBody(q.r, limit)
	if err != nil {
		be := err.(*bodyError)
		q.problem(be.status, be.detail)
		return nil, false
	}
	return b.fields(), true
}

// readRaw reads the body's bytes, answering 413 or 400 when it cannot.
func (q *Q) readRaw(limit int64) ([]byte, bool) {
	raw, err := readRaw(q.r, limit)
	if err != nil {
		be := err.(*bodyError)
		q.problem(be.status, be.detail)
		return nil, false
	}
	return raw, true
}

// parse reads fields from a body read by readRaw.
func (q *Q) parse(raw []byte) (*Fields, bool) {
	b, err := parseBody(q.r, raw)
	if err != nil {
		be := err.(*bodyError)
		q.problem(be.status, be.detail)
		return nil, false
	}
	return b.fields(), true
}

// ---------------------------------------------------------------------------------------------
// Signing in (12 §1)

func (a *App) auth(q *Q) *Account {
	a.mu.Lock()
	defer a.mu.Unlock()
	if h := q.r.Header.Get("Authorization"); h != "" {
		if tok, ok := strings.CutPrefix(h, "Bearer "); ok {
			return a.st.accountByToken(strings.TrimSpace(tok))
		}
		return nil
	}
	c, err := q.r.Cookie(sessionCookie)
	if err != nil || c.Value == "" {
		return nil
	}
	if q.r.Method == http.MethodPost {
		if o := q.r.Header.Get("Origin"); o != "" && o != a.origin {
			return nil
		}
	}
	return a.st.sessionAccount(c.Value)
}

func (a *App) root(q *Q) {
	acct := a.auth(q)
	if acct == nil {
		q.problem(401, "Sign in to see this page.")
		return
	}
	if !q.get() {
		return
	}
	q.see(a.ownerURL(acct.Name))
}

func (a *App) signin(q *Q) {
	if !q.methods("GET", "HEAD", "POST") {
		return
	}
	if q.r.Method != http.MethodPost {
		q.problem(401, "Sign in to see this page.")
		return
	}
	if o := q.r.Header.Get("Origin"); o != "" && o != a.origin {
		q.problem(401, "A sign-in from another site is refused.")
		return
	}
	f, ok := q.body(maxBody, false)
	if !ok {
		return
	}
	tok, _ := f.Text("token", 1024, true)
	a.mu.Lock()
	acct := a.st.accountByToken(tok)
	var sess string
	if acct != nil {
		sess = a.st.newSession(acct.Name)
	}
	a.mu.Unlock()
	if acct == nil {
		q.problem(401, "That token is not right.")
		return
	}
	http.SetCookie(q.w, &http.Cookie{Name: sessionCookie, Value: sess, Path: "/", HttpOnly: true,
		SameSite: http.SameSiteLaxMode, Secure: strings.HasPrefix(a.base, "https:")})
	q.see(a.base + "/")
}

// ---------------------------------------------------------------------------------------------
// URLs. Each is always written the same way (00 §10.6).

func (a *App) ownerURL(acct string) string { return a.base + "/o/" + url.PathEscape(acct) }
func (a *App) inviteURL(sec string) string { return a.base + "/i/" + sec }
func (a *App) sideURL(sec string) string   { return a.base + "/c/" + sec }

func (a *App) ownerNav(acct string) []Nav {
	o := a.ownerURL(acct)
	return []Nav{{o, "Home"}, {o + "/card", "Card"}, {o + "/views", "Views"}, {o + "/invites", "Invites"},
		{o + "/connections", "Contacts"}}
}
