package main

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"slices"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

// Level 4 vectors that need no host (call.json, call-refused.json), the relay credential, and
// the relay list: Cloudflare against a fake, reuse, and a change of settings.

func callDevices(t *testing.T) map[string]map[string]bool {
	out := map[string]map[string]bool{}
	for name, jws := range vectors(t, "call.json")["held"].(map[string]any) {
		ks, err := readKeySet(jws)
		if err != nil {
			t.Fatal(err)
		}
		out[name] = map[string]bool{}
		for _, d := range ks.Payload["devices"].([]any) {
			out[name][d.(map[string]any)["kid"].(string)] = true
		}
	}
	return out
}

func statusOf(p InboxPolicy, body any, devices map[string]bool) int {
	if r := checkPost(p, body, devices); r != nil {
		return r.Status
	}
	return 202
}

func TestCallPostsTaken(t *testing.T) {
	c, devices := vectors(t, "call.json"), callDevices(t)
	to := c["posted-to"].(map[string]any)
	p := InboxPolicy{Kinds: []string{"text", "signal"}, Urgency: "interrupt", Keyed: true}
	for name, body := range c["posts"].(map[string]any) {
		if got := statusOf(p, body, devices[to[name].(string)]); got != 202 {
			t.Errorf("%s: %d", name, got)
		}
	}
}

func TestCallRefusedHost(t *testing.T) {
	c, devices := vectors(t, "call.json"), callDevices(t)
	to := c["posted-to"].(map[string]any)
	for _, x := range vectors(t, "call-refused.json")["host"].([]any) {
		cs := x.(map[string]any)
		body := cs["body"].(map[string]any)
		who := "alice"
		for name, post := range c["posts"].(map[string]any) {
			if s, ok := body["sealed"]; ok && sameBody(post.(map[string]any)["sealed"], s) {
				who = to[name].(string)
			}
		}
		p := InboxPolicy{Kinds: strs(cs["kinds"]), Urgency: cs["urgency"].(string), Keyed: cs["keyed"].(bool)}
		if got := statusOf(p, body, devices[who]); got != int(cs["status"].(float64)) {
			t.Errorf("%s: %d, want %v", cs["name"], got, cs["status"])
		}
	}
}

// The refusals that end at the kind, apart from those at the seal: both are 422.
func TestCallRefusalField(t *testing.T) {
	c, devices := vectors(t, "call.json"), callDevices(t)
	offer := c["posts"].(map[string]any)["offer"]
	for _, x := range []struct {
		p     InboxPolicy
		body  any
		field string
	}{
		{InboxPolicy{Kinds: []string{"text", "signal"}, Urgency: "interrupt"}, offer, "kind"},
		{InboxPolicy{Kinds: []string{"text"}, Urgency: "interrupt", Keyed: true}, offer, "kind"},
		{InboxPolicy{Kinds: []string{"text", "signal"}, Urgency: "interrupt", Keyed: true},
			map[string]any{"id": "8r3ztih1s7-6B5mGje1XRw", "kind": "signal", "urgency": "interrupt"}, "sealed"},
		{InboxPolicy{Kinds: []string{"text"}, Urgency: "digest"},
			map[string]any{"id": "short", "kind": "signal", "urgency": "digest", "text": "x"}, "id"},
		{InboxPolicy{Kinds: []string{"text", "request"}, Urgency: "digest"},
			map[string]any{"id": "P6z_acX918wXM3kkKTOP-g", "kind": "reply", "urgency": "digest", "text": "x"}, "kind"},
	} {
		r := checkPost(x.p, x.body, devices["bob"])
		if r == nil || r.Status != 422 || r.Field != x.field {
			t.Errorf("%+v: %+v, want 422 %s", x.p, r, x.field)
		}
	}
}

func TestSendFieldsCalls(t *testing.T) {
	kinds := func(p Policy, keyed bool) []string {
		raw, _ := json.Marshal(fieldsObj(sendFields(p, keyed)))
		var f map[string]any
		json.Unmarshal(raw, &f)
		var out []string
		for _, o := range f["kind"].(map[string]any)["options"].([]any) {
			out = append(out, o.(map[string]any)["value"].(string))
		}
		return out
	}
	listed := Policy{MaySend: true, Kinds: []string{"text", "signal"}, Urgency: "interrupt"}
	if got := kinds(listed, true); !slices.Equal(got, []string{"text", "signal", "reply", "retract"}) {
		t.Errorf("keyed: %v", got)
	}
	if got := kinds(listed, false); !slices.Equal(got, []string{"text", "retract"}) {
		t.Errorf("plain: %v", got)
	}
	if got := kinds(defaultPolicy, true); !slices.Equal(got, []string{"text", "reply", "retract"}) {
		t.Errorf("default: %v", got)
	}
	if slices.Contains(cleanPolicy(nil).Kinds, "signal") {
		t.Error("a new view lists signal")
	}
	if p, bad := policyChange(defaultPolicy, map[string]any{"kinds": []string{"signal"}}); bad != "" || !slices.Equal(p.Kinds, []string{"text", "signal"}) {
		t.Errorf("signal chosen: %+v %q", p, bad)
	}
	raw, _ := json.Marshal(fieldsObj(sendFields(listed, true)))
	var f map[string]any
	json.Unmarshal(raw, &f)
	if ip := policyOfFields(f); !slices.Equal(ip.Kinds, []string{"text", "signal", "reply"}) || !ip.Keyed {
		t.Errorf("read back: %+v", ip)
	}
}

func TestTurnCredential(t *testing.T) {
	tv := vectors(t, "call.json")["turn"].(map[string]any)
	user, cred, exp := turnCredential(tv["secret"].(string), tv["id"].(string), int64(tv["now-unix"].(float64)))
	if user != tv["username"] || cred != tv["credential"] {
		t.Errorf("%s %s", user, cred)
	}
	if string(rfc(exp)) != tv["expires"] || turnTTL != int(tv["ttl"].(float64)) {
		t.Errorf("expires %s", rfc(exp))
	}
	caps := vectors(t, "call.json")["caps"].(map[string]any)
	if int(caps["turn-ttl"].(float64)) != turnTTL {
		t.Error("turn-ttl")
	}
}

func TestTurnID(t *testing.T) {
	for range 20 {
		id := newTurnID()
		if len(id) != 12 || strings.Trim(id, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_") != "" {
			t.Errorf("%q", id)
		}
	}
}

func TestPortOf(t *testing.T) {
	for u, want := range map[string]int{
		"stun:stun.cloudflare.com:3478": 3478, "turn:turn.cloudflare.com:53?transport=udp": 53,
		"turns:turn.cloudflare.com:443?transport=tcp": 443, "stun:stun.example": -1,
		"turn:[2001:db8::1]:53?transport=udp": 53, "turn:[2001:db8::1]?transport=udp": -1,
	} {
		if got := portOf(u); got != want {
			t.Errorf("%s: %d", u, got)
		}
	}
}

func cfAnswer() string {
	return `{"iceServers":[{"urls":["stun:stun.cloudflare.com:3478","stun:stun.cloudflare.com:53"]},
	  {"urls":["turn:turn.cloudflare.com:3478?transport=udp","turn:turn.cloudflare.com:53?transport=udp",
	    "turns:turn.cloudflare.com:443?transport=tcp","https://example.com/"],"username":"u1","credential":"c1"},
	  {"urls":["turn:turn.cloudflare.com:53?transport=tcp"],"username":"u2","credential":"c2"}]}`
}

var cfWant = []iceServer{{URLs: []string{"stun:stun.cloudflare.com:3478"}},
	{URLs: []string{"turn:turn.cloudflare.com:3478?transport=udp", "turns:turn.cloudflare.com:443?transport=tcp"},
		Username: "u1", Credential: "c1"}}

func sameServers(a, b []iceServer) bool {
	x, _ := json.Marshal(a)
	y, _ := json.Marshal(b)
	return string(x) == string(y)
}

func TestCloudflareAnswer(t *testing.T) {
	var v any
	json.Unmarshal([]byte(cfAnswer()), &v)
	if got := fromCloudflare(v); !sameServers(got, cfWant) {
		t.Errorf("%+v", got)
	}
	json.Unmarshal([]byte(`{"iceServers":{"urls":"stun:stun.cloudflare.com:3478"}}`), &v)
	if got := fromCloudflare(v); !sameServers(got, []iceServer{{URLs: []string{"stun:stun.cloudflare.com:3478"}}}) {
		t.Errorf("one object: %+v", got)
	}
	json.Unmarshal([]byte(`{"error":"no"}`), &v)
	if got := fromCloudflare(v); len(got) != 0 {
		t.Errorf("error: %+v", got)
	}
	long := "turn:" + strings.Repeat("a", 2041)
	if iceURLOk(long) || !iceURLOk(long[:len(long)-1]) {
		t.Error("length")
	}
}

// relayApp is a host with a store and no listener, enough for iceServers.
func relayApp(t *testing.T, r Relay) *App {
	st, err := openStore(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { st.Close() })
	return &App{st: st, ctx: context.Background(), relay: r}
}

// moveClock moves the dev clock for one test and puts it back after.
func moveClock(t *testing.T, seconds int64) {
	clockAhead.Add(seconds * 1000)
	t.Cleanup(func() { clockAhead.Add(-seconds * 1000) })
}

func TestIceCloudflare(t *testing.T) {
	var calls atomic.Int32
	var status atomic.Int32
	status.Store(201)
	fake := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		raw, _ := io.ReadAll(r.Body)
		if r.Method != "POST" || r.URL.Path != "/v1/turn/keys/key-1/credentials/generate-ice-servers" ||
			r.Header.Get("Authorization") != "Bearer token-1" || strings.TrimSpace(string(raw)) != `{"ttl":86400}` {
			t.Errorf("request: %s %s %q %s", r.Method, r.URL.Path, r.Header.Get("Authorization"), raw)
		}
		w.WriteHeader(int(status.Load()))
		io.WriteString(w, cfAnswer())
	}))
	defer fake.Close()
	r := Relay{StunURLs: []string{"stun:a.example:3478"}, CFKeyID: "key-1", CFToken: "token-1",
		cfURL: fake.URL + "/v1/turn/keys/%s/credentials/generate-ice-servers", client: fake.Client()}
	a := relayApp(t, r)

	// Cloudflare down: its servers are left out, and nothing is kept.
	status.Store(500)
	got, exp := a.iceServers("alice")
	if !sameServers(got, []iceServer{{URLs: r.StunURLs}}) || exp != 0 {
		t.Errorf("down: %+v %d", got, exp)
	}
	status.Store(201)
	t0 := now()
	got, exp = a.iceServers("alice")
	if !sameServers(got, append([]iceServer{{URLs: r.StunURLs}}, cfWant...)) || exp < t0+turnTTL || exp > now()+turnTTL {
		t.Errorf("up: %+v %d", got, exp)
	}
	if calls.Load() != 2 {
		t.Errorf("calls %d", calls.Load())
	}
	// Kept: no third call, the same expiry.
	if _, again := a.iceServers("alice"); again != exp || calls.Load() != 2 {
		t.Errorf("reuse: %d %d", again, calls.Load())
	}
	// Only STUN from Cloudflare: no credentials, no expires.
	b := relayApp(t, Relay{CFKeyID: "key-1", CFToken: "token-1", cfURL: r.cfURL, client: fake.Client()})
	fake.Config.Handler = http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		io.WriteString(w, `{"iceServers":{"urls":["stun:stun.cloudflare.com:3478"]}}`)
	})
	if got, exp := b.iceServers("alice"); len(got) != 1 || exp != 0 {
		t.Errorf("stun only: %+v %d", got, exp)
	}
	// A 201 with no iceServers is no answer (238): left out, and asked again on the next read.
	c := relayApp(t, Relay{CFKeyID: "key-1", CFToken: "token-1", cfURL: r.cfURL, client: fake.Client()})
	fake.Config.Handler = http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(201)
		io.WriteString(w, `{"result":"ok"}`)
	})
	if got, _ := c.iceServers("alice"); len(got) != 0 {
		t.Errorf("no iceServers: %+v", got)
	}
	fake.Config.Handler = http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		io.WriteString(w, `{"iceServers":{"urls":["stun:stun.cloudflare.com:3478"]}}`)
	})
	if got, _ := c.iceServers("alice"); len(got) != 1 {
		t.Errorf("kept after no iceServers: %+v", got)
	}
}

func TestIceReuse(t *testing.T) {
	tv := vectors(t, "call.json")["turn"].(map[string]any)
	stun, turn := strs(tv["ice-servers"].([]any)[0].(map[string]any)["urls"]), strs(tv["ice-servers"].([]any)[1].(map[string]any)["urls"])
	r := Relay{StunURLs: stun, TurnURLs: turn, TurnSecret: "s1"}
	a := relayApp(t, r)
	got, exp := a.iceServers("alice")
	if len(got) != 2 || !slices.Equal(got[0].URLs, stun) || got[1].Username == "" || exp == 0 {
		t.Fatalf("%+v %d", got, exp)
	}
	id := strings.SplitN(got[1].Username, ":", 2)[1]
	if got[1].Username != strconv.FormatInt(exp, 10)+":"+id || strings.Contains(id, "alice") {
		t.Errorf("username %s", got[1].Username)
	}
	moveClock(t, iceReuse-10)
	if again, e2 := a.iceServers("alice"); !sameServers(again, got) || e2 != exp {
		t.Error("not reused before half its life")
	}
	// A change of the secret is not hidden by the list held.
	a.relay.TurnSecret = "s2"
	changed, e3 := a.iceServers("alice")
	if changed[1].Credential == got[1].Credential || e3 == exp {
		t.Error("kept across a change of settings")
	}
	if !strings.HasSuffix(changed[1].Username, ":"+id) {
		t.Error("the id changed")
	}
	moveClock(t, 20)
	if again, _ := a.iceServers("alice"); !sameServers(again, changed) {
		t.Error("the new list was not kept")
	}
	moveClock(t, iceReuse)
	if again, _ := a.iceServers("alice"); sameServers(again, changed) {
		t.Error("given out past half its life")
	}
	// No settings: an empty list and no expires.
	if got, exp := relayApp(t, Relay{}).iceServers("alice"); len(got) != 0 || exp != 0 {
		t.Errorf("none: %+v %d", got, exp)
	}
}

// 40 §6 and decision 221: a signal is tried at 0, 5, 15 and 35 seconds, and failed at 60.
func TestSignalSchedule(t *testing.T) {
	var at, tries []int64
	t0 := int64(1000)
	when := t0
	for n := 0; ; n++ {
		if when-t0 >= signalGiveUp {
			break
		}
		tries = append(tries, when-t0)
		when = nextTry(when, backoff(n, firstGap, mostGap), t0, signalGiveUp)
		at = append(at, when-t0)
	}
	if !slices.Equal(tries, []int64{0, 5, 15, 35}) || when-t0 != 60 {
		t.Errorf("tries %v, failed at %d (%v)", tries, when-t0, at)
	}
	if laneOf("signal") == laneOf("text") || laneOf("reply") != laneOf("text") {
		t.Error("lanes")
	}
}

func TestDevClock(t *testing.T) {
	a := &App{dev: true, kick: make(chan struct{}, 1), clients: map[string]bool{}}
	post := func(body string) *httptest.ResponseRecorder {
		w := httptest.NewRecorder()
		r := httptest.NewRequest("POST", "/dev/clock", strings.NewReader(body))
		r.Header.Set("Content-Type", "application/json")
		r.Header.Set("Accept", "application/json")
		a.ServeHTTP(w, r)
		return w
	}
	before := now()
	w := post(`{"advance": 100}`)
	t.Cleanup(func() { clockAhead.Add(-100_000) })
	if w.Code != 200 || w.Header().Get("Cache-Control") != "no-store" {
		t.Fatalf("%d %v", w.Code, w.Header())
	}
	var got map[string]string
	json.Unmarshal(w.Body.Bytes(), &got)
	tm, err := time.Parse(time.RFC3339, got["now"])
	if err != nil || tm.Unix() < before+100 || tm.Unix() > before+102 {
		t.Errorf("now %v", got)
	}
	for _, bad := range []string{`{"advance": -1}`, `{"advance": 604801}`, `{"advance": "5"}`, `{}`} {
		if w := post(bad); w.Code != 422 {
			t.Errorf("%s: %d", bad, w.Code)
		}
	}
	a.dev = false
	if w := post(`{"advance": 1}`); w.Code != 404 {
		t.Errorf("without dev: %d", w.Code)
	}
}
