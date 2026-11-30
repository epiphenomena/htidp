package main

import (
	"crypto/ecdh"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/sha256"
	"encoding/json"
	"math/big"
	"net/http/httptest"
	"regexp"
	"slices"
	"strings"
	"testing"
	"time"
)

// Level 3 vectors that need no host: the inbox check (message.json, message-refused.json),
// Web Push (push.json: RFC 8291 and RFC 8292), and digest times.

func b(t *testing.T, s any) []byte {
	t.Helper()
	raw, ok := unb64u(s.(string))
	if !ok {
		t.Fatalf("not base64url: %v", s)
	}
	return raw
}

func aliceDevices(t *testing.T) map[string]bool {
	ks, err := readKeySet(vectors(t, "message.json")["held"].(map[string]any)["alice"])
	if err != nil {
		t.Fatal(err)
	}
	out := map[string]bool{}
	for _, d := range ks.Payload["devices"].([]any) {
		out[d.(map[string]any)["kid"].(string)] = true
	}
	return out
}

func answerOf(p InboxPolicy, body any, seen []any, devices map[string]bool) int {
	if r := checkPost(p, body, devices); r != nil {
		return r.Status
	}
	id := body.(map[string]any)["id"]
	for _, old := range seen {
		if old.(map[string]any)["id"] == id {
			if sameBody(old, body) {
				return 202
			}
			return 409
		}
	}
	return 202
}

func strs(v any) []string {
	var out []string
	for _, x := range v.([]any) {
		out = append(out, x.(string))
	}
	return out
}

func TestMessagePostsTaken(t *testing.T) {
	devices := aliceDevices(t)
	m := vectors(t, "message.json")
	p := InboxPolicy{Kinds: []string{"text", "file", "request"}, Urgency: "interrupt", Keyed: true}
	for name, body := range m["posts"].(map[string]any) {
		if got := answerOf(p, body, nil, devices); got != 202 {
			t.Errorf("%s: %d", name, got)
		}
	}
	plain := InboxPolicy{Kinds: []string{"text", "request"}, Urgency: "digest"}
	if got := answerOf(plain, m["plain"], nil, devices); got != 202 {
		t.Errorf("plain: %d", got)
	}
}

func TestMessageRefusedHost(t *testing.T) {
	devices := aliceDevices(t)
	list := vectors(t, "message-refused.json")["host"].([]any)
	if len(list) == 0 {
		t.Fatal("no cases")
	}
	for _, x := range list {
		c := x.(map[string]any)
		p := InboxPolicy{Kinds: strs(c["kinds"]), Urgency: c["urgency"].(string), Keyed: c["keyed"].(bool)}
		seen, _ := c["seen"].([]any)
		if got, want := answerOf(p, c["body"], seen, devices), int(c["status"].(float64)); got != want {
			t.Errorf("%s: %d, want %d", c["name"], got, want)
		}
	}
}

func TestRequestFieldsTwice(t *testing.T) {
	p := InboxPolicy{Kinds: []string{"text", "request"}, Urgency: "digest"}
	body := map[string]any{"id": "yCex7MpQLJO1hlc1FfqEVQ", "kind": "request", "urgency": "hold", "fields": []any{"tel", "tel"}}
	if r := checkPost(p, body, nil); r == nil || r.Status != 422 || r.Field != "fields" {
		t.Errorf("twice: %v", r)
	}
	body["fields"] = []any{"tel", "adr"}
	if r := checkPost(p, body, nil); r != nil {
		t.Errorf("once each: %v", r)
	}
}

func TestPolicy(t *testing.T) {
	if p := cleanPolicy(nil); !p.isDefault() || p.marker() != "" {
		t.Errorf("default: %+v", p)
	}
	if p := cleanPolicy(&Policy{MaySend: true, Kinds: []string{"request"}, Urgency: "digest"}); !slices.Equal(p.Kinds, []string{"text", "request"}) {
		t.Errorf("text always: %v", p.Kinds)
	}
	if _, bad := policyChange(defaultPolicy, map[string]any{"kinds": []string{"fax"}}); bad != "kinds" {
		t.Errorf("fax: %q", bad)
	}
	if _, bad := policyChange(defaultPolicy, map[string]any{"urgency": "loud"}); bad != "urgency" {
		t.Errorf("loud: %q", bad)
	}
	p, _ := policyChange(defaultPolicy, map[string]any{"urgency": "interrupt", "kinds": []string{"file"}})
	if !p.MaySend || !slices.Equal(p.Kinds, []string{"text", "file"}) || p.Urgency != "interrupt" || p.marker() == "" {
		t.Errorf("changed: %+v", p)
	}
	raw, _ := json.Marshal(fieldsObj(sendFields(p, true)))
	var fields map[string]any
	json.Unmarshal(raw, &fields)
	ip := policyOfFields(fields)
	if !slices.Equal(ip.Kinds, []string{"text", "file", "reply"}) || ip.Urgency != "interrupt" || !ip.Keyed {
		t.Errorf("read back: %+v", ip)
	}
	var us []string
	for _, o := range fields["urgency"].(map[string]any)["options"].([]any) {
		us = append(us, o.(map[string]any)["value"].(string))
	}
	if !slices.Equal(us, []string{"interrupt", "digest", "hold"}) {
		t.Errorf("urgency options: %v", us)
	}
}

func TestSameBody(t *testing.T) {
	var a, c any
	json.Unmarshal([]byte(`{"a":1,"b":{"d":[1,{"y":2,"x":1}],"c":"é"}}`), &a)
	json.Unmarshal([]byte(`{"b":{"c":"é","d":[1,{"x":1,"y":2}]},"a":1}`), &c)
	if !sameBody(a, c) {
		t.Error("same")
	}
	if sameBody(map[string]any{"a": 1.0}, map[string]any{"a": 2.0}) {
		t.Error("differ")
	}
}

func TestRFC8291AppendixA(t *testing.T) {
	v := vectors(t, "push.json")["rfc8291"].(map[string]any)
	as, err := ecdh.P256().NewPrivateKey(b(t, v["as_private"]))
	if err != nil {
		t.Fatal(err)
	}
	if b64u(as.PublicKey().Bytes()) != v["as_public"] {
		t.Fatal("as_public")
	}
	ua, _ := ecdh.P256().NewPublicKey(b(t, v["ua_public"]))
	secret, _ := as.ECDH(ua)
	if b64u(secret) != v["ecdh_secret"] {
		t.Error("ecdh_secret")
	}
	k := derivePushKeys(secret, b(t, v["auth_secret"]), b(t, v["ua_public"]), b(t, v["as_public"]), b(t, v["salt"]))
	for name, got := range map[string][]byte{"PRK_key": k.PRKKey, "IKM": k.IKM, "PRK": k.PRK, "CEK": k.CEK, "NONCE": k.Nonce} {
		if b64u(got) != v[name] {
			t.Errorf("%s: %s", name, b64u(got))
		}
	}
	body, err := pushEncrypt(b(t, v["plaintext"]), b(t, v["ua_public"]), b(t, v["auth_secret"]), as, b(t, v["salt"]))
	if err != nil || b64u(body) != v["body"] {
		t.Fatalf("body: %v", err)
	}
	uaPriv, _ := ecdh.P256().NewPrivateKey(b(t, v["ua_private"]))
	pt, err := pushDecrypt(body, uaPriv, b(t, v["auth_secret"]))
	if err != nil || b64u(pt) != v["plaintext"] {
		t.Errorf("decrypt: %v", err)
	}
}

func TestPushCases(t *testing.T) {
	for _, x := range vectors(t, "push.json")["cases"].([]any) {
		c := x.(map[string]any)
		as, err := ecdh.P256().NewPrivateKey(b(t, c["as-private"]))
		if err != nil || b64u(as.PublicKey().Bytes()) != c["as-public"] {
			t.Fatalf("%s: as key", c["name"])
		}
		body, err := pushEncrypt([]byte(c["plaintext"].(string)), b(t, c["ua-public"]), b(t, c["auth"]), as, b(t, c["salt"]))
		if err != nil || b64u(body) != c["body"] {
			t.Errorf("%s: body %v", c["name"], err)
		}
		ua, _ := ecdh.P256().NewPrivateKey(b(t, c["ua-private"]))
		if pt, err := pushDecrypt(body, ua, b(t, c["auth"])); err != nil || string(pt) != c["plaintext"] {
			t.Errorf("%s: decrypt %v", c["name"], err)
		}
		h, err := pushHeaders(newPushPrivate(), "https://push.example/send/x", "interrupt", "mailto:a@a.example", now(), pushTTL)
		if err != nil {
			t.Fatal(err)
		}
		for name, want := range c["headers"].(map[string]any) {
			if h[name] != want {
				t.Errorf("%s: header %s %q", c["name"], name, h[name])
			}
		}
	}
}

func TestVAPID(t *testing.T) {
	vapid := newPushPrivate()
	at := int64(1_800_000_000)
	h, err := pushHeaders(vapid, "https://push.example:8443/send/x", "digest", "mailto:a@a.example", at, pushTTL)
	if err != nil {
		t.Fatal(err)
	}
	if h["Urgency"] != "normal" || h["TTL"] != "86400" {
		t.Error("urgency or TTL")
	}
	if s, _ := pushHeaders(vapid, "https://push.example/x", "interrupt", "mailto:a@a.example", at, signalTTL); s["TTL"] != "60" || s["Urgency"] != "high" {
		t.Errorf("signal push: %v", s)
	}
	m := regexp.MustCompile(`^vapid t=([^,]+), k=(.+)$`).FindStringSubmatch(h["Authorization"])
	if m == nil || m[2] != b64u(vapid.PublicKey().Bytes()) || len(b(t, m[2])) != 65 {
		t.Fatalf("authorization: %q", h["Authorization"])
	}
	parts := strings.Split(m[1], ".")
	x, y := elliptic.Unmarshal(elliptic.P256(), b(t, m[2]))
	pub := &ecdsa.PublicKey{Curve: elliptic.P256(), X: x, Y: y}
	sig := b(t, parts[2])
	hash := sha256.Sum256([]byte(parts[0] + "." + parts[1]))
	if !ecdsa.Verify(pub, hash[:], new(big.Int).SetBytes(sig[:32]), new(big.Int).SetBytes(sig[32:])) {
		t.Error("signature")
	}
	if string(b(t, parts[1])) != `{"aud":"https://push.example:8443","exp":1800043200,"sub":"mailto:a@a.example"}` {
		t.Errorf("claims: %s", b(t, parts[1]))
	}
	if string(b(t, parts[0])) != `{"alg":"ES256","typ":"JWT"}` {
		t.Errorf("header: %s", b(t, parts[0]))
	}
}

func TestPoints(t *testing.T) {
	pub := newPushPrivate().PublicKey().Bytes()
	if !pointOk(pub) {
		t.Error("on the curve")
	}
	bad, _ := unb64u("B" + strings.Repeat("A", 86))
	if pointOk(bad) || pointOk(pub[1:]) {
		t.Error("off the curve")
	}
}

func TestNextDigest(t *testing.T) {
	at := func(s string) int64 {
		x, _ := time.Parse(time.RFC3339, s)
		return x.Unix()
	}
	for _, c := range []struct {
		times []string
		zone  string
		after string
		want  string
	}{
		{[]string{"18:00"}, "America/Chicago", "2026-11-30T12:00:00Z", "2026-12-01T00:00:00Z"},
		{[]string{"08:00", "18:00"}, "UTC", "2026-11-30T08:00:00Z", "2026-11-30T18:00:00Z"},
		{[]string{"02:00"}, "America/New_York", "2026-03-07T08:00:00Z", "2026-03-09T06:00:00Z"},
		{[]string{"01:00"}, "America/New_York", "2026-11-01T04:00:00Z", "2026-11-01T05:00:00Z"},
		{[]string{"01:00"}, "America/New_York", "2026-11-01T05:00:00Z", "2026-11-02T06:00:00Z"},
	} {
		got, ok := nextDigest(c.times, c.zone, at(c.after))
		if !ok || got != at(c.want) {
			t.Errorf("%v %s %s: %s", c.times, c.zone, c.after, time.Unix(got, 0).UTC())
		}
	}
	if _, ok := nextDigest([]string{"18:00"}, "Not/AZone", now()); ok {
		t.Error("bad zone")
	}
	if _, ok := nextDigest(nil, "UTC", now()); ok {
		t.Error("no times")
	}
}

func TestEmptyFormBody(t *testing.T) {
	r := httptest.NewRequest("POST", "/x", nil)
	r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	body, err := parseBody(r, nil)
	if err != nil || !body.form {
		t.Fatalf("empty form: %v", err)
	}
	if v, present := body.fields().Bool("use-view"); v || !present {
		t.Error("an absent checkbox is false")
	}
}
