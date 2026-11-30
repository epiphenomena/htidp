package main

import (
	"encoding/hex"
	"encoding/json"
	"errors"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// The vectors of spec/vectors, read as the spec writes them.

func vectors(t *testing.T, name string) map[string]any {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join("..", "..", "spec", "vectors", name))
	if err != nil {
		t.Fatal(err)
	}
	var m map[string]any
	if err := json.Unmarshal(raw, &m); err != nil {
		t.Fatal(err)
	}
	return m
}

func cases(t *testing.T, name string) []map[string]any {
	var out []map[string]any
	for _, c := range vectors(t, name)["cases"].([]any) {
		out = append(out, c.(map[string]any))
	}
	return out
}

func unhex(t *testing.T, s string) []byte {
	b, err := hex.DecodeString(s)
	if err != nil {
		t.Fatal(err)
	}
	return b
}

func reasonOf(err error) string {
	var r *Refused
	if errors.As(err, &r) {
		return r.Reason
	}
	return ""
}

func TestKeySetVectors(t *testing.T) {
	v := vectors(t, "key-set.json")
	in := v["inputs"].(map[string]any)
	roots := map[string][]byte{
		"alice": publicOf(unhex(t, in["alice-root-seed"].(string))),
		"bob":   publicOf(unhex(t, in["bob-root-seed"].(string))),
	}
	for _, c := range cases(t, "key-set.json") {
		name := c["name"].(string)
		jws := c["jws"].(string)
		if want := b64u([]byte(c["header"].(string))) + "." + b64u([]byte(c["payload"].(string))); want != c["signing-input"] {
			t.Errorf("%s: signing input differs", name)
		}
		root := roots[strings.SplitN(name, "-", 2)[0]]
		seed := unhex(t, in["alice-root-seed"].(string))
		if strings.HasPrefix(name, "bob") {
			seed = unhex(t, in["bob-root-seed"].(string))
		}
		if got := b64u(signWith(seed, []byte(c["signing-input"].(string)))); got != c["signature"] {
			t.Errorf("%s: signature differs", name)
		}
		if c["signing-input"].(string)+"."+c["signature"].(string) != jws {
			t.Errorf("%s: jws differs", name)
		}
		k, err := readKeySet(jws)
		if err != nil {
			t.Fatalf("%s: refused: %v", name, err)
		}
		if k.RootKid != kidOf(root) || string(k.Root) != string(root) {
			t.Errorf("%s: root differs", name)
		}
	}
}

func TestKeySetRefused(t *testing.T) {
	for _, c := range cases(t, "key-set-refused.json") {
		readCache = map[string]*KeySet{}
		_, err := readKeySet(c["jws"])
		if got := reasonOf(err); got != c["reason"] {
			t.Errorf("%s: got %q (%v), want %q", c["name"], got, err, c["reason"])
		}
	}
}

func TestStrictJSON(t *testing.T) {
	for text, ok := range map[string]bool{
		`{"a":1}`: true, `{"a":1,"a":2}`: false, `{"a":{"b":1,"b":1}}`: false, `{"a":1} x`: false,
		`{"a":1}{}`: false, `{"a":"a","a":1}`: false, `[1,2]`: true, `{"a":}`: false,
	} {
		if _, err := strictJSON([]byte(text)); (err == nil) != ok {
			t.Errorf("%s: %v", text, err)
		}
	}
	v, _ := strictJSON([]byte(`{"a":1.0,"b":1,"c":1e3}`))
	m := v.(map[string]any)
	if _, ok := m["a"].(fraction); !ok {
		t.Error("1.0 read as an integer")
	}
	if _, ok := m["c"].(fraction); !ok {
		t.Error("1e3 read as an integer")
	}
	if _, ok := m["b"].(json.Number); !ok {
		t.Error("1 not read as an integer")
	}
}

func TestSeqVectors(t *testing.T) {
	for _, c := range cases(t, "seq.json") {
		held, err1 := readKeySet(c["held"])
		next, err2 := readKeySet(c["offered"])
		if err1 != nil || err2 != nil {
			t.Fatalf("%s: %v %v", c["name"], err1, err2)
		}
		want := c["outcome"].(string)
		if want == "higher" {
			want = "accept"
		}
		if got := seqOutcome(held, next); got != want {
			t.Errorf("%s: got %s, want %s", c["name"], got, want)
		}
	}
}

func TestSafetyNumber(t *testing.T) {
	for _, c := range cases(t, "safety-number.json") {
		a, _ := unb64u(c["a"].(string))
		b, _ := unb64u(c["b"].(string))
		if got := safetyNumber(a, b); got != c["shown"] {
			t.Errorf("got %s", got)
		}
		if got := safetyNumber(b, a); got != c["shown"] {
			t.Errorf("reversed: got %s", got)
		}
	}
}

// hostSeeds maps the kid of each host key of the key-set vectors to its seed.
func hostSeeds(t *testing.T) map[string][]byte {
	in := vectors(t, "key-set.json")["inputs"].(map[string]any)
	out := map[string][]byte{}
	for _, n := range []string{"host-key-seed", "bob-host-key-seed"} {
		seed := unhex(t, in[n].(string))
		out[kidOf(publicOf(seed))] = seed
	}
	return out
}

func headerOf(m map[string]any) http.Header {
	h := http.Header{}
	for k, v := range m {
		h.Set(k, v.(string))
	}
	return h
}

func TestSignedRequestVectors(t *testing.T) {
	seeds := hostSeeds(t)
	for _, c := range cases(t, "signed-request.json") {
		name := c["name"].(string)
		keyid := c["keyid"].(string)
		seed := seeds[keyid]
		if seed == nil {
			t.Fatalf("%s: no seed for %s", name, keyid)
		}
		if b64u(publicOf(seed)) != c["key"] {
			t.Errorf("%s: key differs", name)
		}
		body := []byte(c["body"].(string))
		created := int64(c["created"].(float64))
		method, uri := c["method"].(string), c["target-uri"].(string)
		base, _ := requestBase(method, uri, body, created, keyid)
		if string(base) != c["signature-base"] {
			t.Errorf("%s: base\n%s\nwant\n%s", name, base, c["signature-base"])
		}
		if got := b64u(signWith(seed, base)); got != c["signature-b64url"] {
			t.Errorf("%s: signature differs", name)
		}
		want := headerOf(c["headers"].(map[string]any))
		got := signRequest(seed, keyid, method, uri, body, created)
		for _, k := range []string{"Signature-Input", "Signature", "Content-Digest"} {
			if got.Get(k) != want.Get(k) {
				t.Errorf("%s: %s: got %q, want %q", name, k, got.Get(k), want.Get(k))
			}
		}
		// The receiving side: a key set that lists this key with peer-requests.
		set := &KeySet{Hosts: []hostEntry{{Kid: keyid, Key: c["key"].(string), May: []string{peerRequests}, Until: created + 86400}}}
		if why := checkRequest(want, method, uri, body, created+10, set); why != "" {
			t.Errorf("%s: check: %s", name, why)
		}
		if why := checkRequest(want, method, uri+"x", body, created+10, set); why != "signature" {
			t.Errorf("%s: other uri: %s", name, why)
		}
		if why := checkRequest(want, method, uri, body, created+skew+1, set); why != "created" {
			t.Errorf("%s: late: %s", name, why)
		}
		if why := checkRequest(http.Header{}, method, uri, body, created, set); why != "no signature" {
			t.Errorf("%s: unsigned: %s", name, why)
		}
		other := &KeySet{}
		if why := checkRequest(want, method, uri, body, created, other); why != "keyid" {
			t.Errorf("%s: unknown key: %s", name, why)
		}
	}
}

func TestSignedResponseVectors(t *testing.T) {
	seeds := hostSeeds(t)
	for _, c := range cases(t, "signed-response.json") {
		name := c["name"].(string)
		keyid := c["keyid"].(string)
		seed := seeds[keyid]
		if seed == nil {
			t.Fatalf("%s: no seed for %s", name, keyid)
		}
		body := []byte(c["body"].(string))
		created := int64(c["created"].(float64))
		status := int(c["status"].(float64))
		uri := c["request-target-uri"].(string)
		base, _ := responseBase(status, body, uri, created, keyid)
		if string(base) != c["signature-base"] {
			t.Errorf("%s: base\n%s\nwant\n%s", name, base, c["signature-base"])
		}
		if got := b64u(signWith(seed, base)); got != c["signature-b64url"] {
			t.Errorf("%s: signature differs", name)
		}
		want := headerOf(c["headers"].(map[string]any))
		got := signResponse(seed, keyid, status, body, uri, created)
		for _, k := range []string{"Signature-Input", "Signature", "Content-Digest"} {
			if got.Get(k) != want.Get(k) {
				t.Errorf("%s: %s: got %q, want %q", name, k, got.Get(k), want.Get(k))
			}
		}
		set := &KeySet{Hosts: []hostEntry{{Kid: keyid, Key: c["key"].(string), May: []string{mayCard}, Until: created + 86400}}}
		if !checkResponse(want, status, body, uri, set, created+1000) {
			t.Errorf("%s: does not check", name)
		}
		if checkResponse(want, status, append(body, ' '), uri, set, created) {
			t.Errorf("%s: a changed body checks", name)
		}
	}
}

func TestVouchVectors(t *testing.T) {
	for _, c := range cases(t, "vouch.json") {
		f, err := vouchShape(c["chain"], c["root"].(string))
		if err != nil {
			t.Errorf("%s: %v", c["name"], err)
			continue
		}
		o := c["outcome"].(map[string]any)
		if f.Org != o["org"] || f.Role != o["role"] || f.Until != o["until"] {
			t.Errorf("%s: got %+v", c["name"], f)
		}
	}
	// Only some refusals are the host's to see (21 section 5.2); the rest need the org file.
	mine := map[string]bool{"too-long": true, "payload": true, "kid": true, "chain": true, "subject": true, "header": true}
	for _, c := range cases(t, "vouch-refused.json") {
		reason := c["reason"].(string)
		if !mine[reason] {
			continue
		}
		_, err := vouchShape(c["chain"], c["root"].(string))
		if got := reasonOf(err); got != reason {
			t.Errorf("%s: got %q (%v), want %q", c["name"], got, err, reason)
		}
	}
	if _, err := vouchShape("good", ""); reasonOf(err) != "chain" {
		t.Error("a string is a chain")
	}
	if _, err := vouchShape([]any{}, ""); reasonOf(err) != "chain" {
		t.Error("an empty list is a chain")
	}
}
