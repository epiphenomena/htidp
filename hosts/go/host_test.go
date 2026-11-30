package main

import (
	"encoding/json"
	"net/http/httptest"
	"net/netip"
	"strings"
	"testing"
)

func TestDigestVector(t *testing.T) {
	// 10 §4, the test vector.
	got := digest("https://b.example/c/Xh5cN1tGy8Wq3ZfB7mKa2Q")
	if want := "sha256:ZYI8sYxqDcggYR1-O6cTO82vAL7acHSRD2rWaG8mpok"; got != want {
		t.Fatalf("digest = %s, want %s", got, want)
	}
}

func TestNegotiate(t *testing.T) {
	cases := []struct {
		accept string
		vcard  bool
		want   Form
	}{
		{"", false, HTML},
		{"*/*", false, HTML},
		{"application/json", false, JSON},
		{"text/html, application/json", false, JSON},
		{"text/html;q=0.9, application/json;q=0.5", false, HTML},
		{"application/json;q=0", false, HTML},
		{"text/vcard", true, VCard},
		{"text/vcard", false, HTML},
		{"text/vcard, text/html", true, VCard},
		{"text/vcard, application/json", true, JSON},
		{"APPLICATION/JSON", false, JSON},
		{"application/*", false, HTML},
	}
	for _, c := range cases {
		if got := negotiate(c.accept, c.vcard); got != c.want {
			t.Errorf("negotiate(%q, %v) = %v, want %v", c.accept, c.vcard, got, c.want)
		}
	}
}

func body(t *testing.T, ctype, s string) *Fields {
	t.Helper()
	r := httptest.NewRequest("POST", "/", strings.NewReader(s))
	r.Header.Set("Content-Type", ctype)
	b, err := readBody(r, maxBody)
	if err != nil {
		t.Fatalf("readBody(%q): %v", s, err)
	}
	return b.fields()
}

func TestReadBodyErrors(t *testing.T) {
	cases := []struct {
		ctype, body string
		status      int
	}{
		{"text/plain", "x=1", 415},
		{"application/json", "{", 400},
		{"application/json", "[1]", 400},
		{"application/json", "{} {}", 400},
		{"application/x-www-form-urlencoded", "a=%zz", 400},
	}
	for _, c := range cases {
		r := httptest.NewRequest("POST", "/", strings.NewReader(c.body))
		r.Header.Set("Content-Type", c.ctype)
		_, err := readBody(r, maxBody)
		be, ok := err.(*bodyError)
		if !ok || be.status != c.status {
			t.Errorf("%s %q: got %v, want %d", c.ctype, c.body, err, c.status)
		}
	}
	r := httptest.NewRequest("POST", "/", strings.NewReader(strings.Repeat("a", 11)))
	r.Header.Set("Content-Type", "application/json")
	if _, err := readBody(r, 10); err == nil || err.(*bodyError).status != 413 {
		t.Errorf("an 11-byte body over a 10-byte limit: %v", err)
	}
}

func TestFormFields(t *testing.T) {
	f := body(t, "application/x-www-form-urlencoded",
		"name=+Ann+&uses=3&also=a&also=b&also=a&also=&_lists=except&review=true&twice=1&twice=2")
	if s, ok := f.Text("name", 80, true); !ok || s != "Ann" {
		t.Errorf("name = %q %v", s, ok)
	}
	if n, ok := f.Int("uses"); !ok || n != 3 {
		t.Errorf("uses = %d %v", n, ok)
	}
	if l, ok := f.List("also"); !ok || strings.Join(l, ",") != "a,b" {
		t.Errorf("also = %v %v", l, ok)
	}
	if l, ok := f.List("except"); !ok || len(l) != 0 {
		t.Errorf("except, named in _lists only, = %v %v", l, ok)
	}
	if _, ok := f.List("other"); ok {
		t.Errorf("a list left out is not present")
	}
	if b, ok := f.Bool("review"); !ok || !b {
		t.Errorf("review = %v %v", b, ok)
	}
	if b, ok := f.Bool("absent"); !ok || b {
		t.Errorf("a form's missing bool is false: %v %v", b, ok)
	}
	if len(f.Errs()) != 0 {
		t.Errorf("unexpected errors %v", f.Errs())
	}
	f.Text("twice", 10, false)
	f.Text("long", 0, true)
	if !f.has("twice") || !f.has("long") {
		t.Errorf("a repeated field and a missing required one fail: %v", f.Errs())
	}
}

func TestJSONFields(t *testing.T) {
	f := body(t, "application/json", `{"name":"x","uses":2.5,"also":"a","data":{"k":1},"n":"  "}`)
	if _, ok := f.Text("name", 0, false); !ok {
		t.Error("name")
	}
	f.Int("uses")
	f.List("also")
	if v, ok := f.JSON("data", 100); !ok || v.(map[string]any)["k"] != float64(1) {
		t.Errorf("data = %v", v)
	}
	if !f.has("uses") || !f.has("also") {
		t.Errorf("a fraction and a string for a list fail: %v", f.Errs())
	}
	if s, ok := f.Text("n", 80, true); s != "" || !ok || !f.has("n") {
		t.Errorf("blank required text is an error")
	}
	if _, ok := f.JSON("n", 100); ok {
		t.Error("a blank string for a json field is no value (00 §5 rule 8)")
	}
	f2 := body(t, "application/json", `{"name":"`+strings.Repeat("é", 81)+`"}`)
	f2.Text("name", 80, false)
	if !f2.has("name") {
		t.Error("81 characters over a limit of 80 fail, counted in characters")
	}
}

func TestAddressCheck(t *testing.T) {
	refused := []string{"127.0.0.1", "10.1.2.3", "192.168.0.1", "172.16.5.5", "169.254.1.1", "100.64.0.1",
		"0.0.0.0", "::1", "fe80::1", "fc00::1", "::ffff:127.0.0.1", "224.0.0.1"}
	for _, s := range refused {
		if !addrRefused(netip.MustParseAddr(s), false) {
			t.Errorf("%s should be refused", s)
		}
	}
	for _, s := range []string{"8.8.8.8", "2001:4860:4860::8888"} {
		if addrRefused(netip.MustParseAddr(s), false) {
			t.Errorf("%s should be allowed", s)
		}
	}
	if addrRefused(netip.MustParseAddr("127.0.0.1"), true) {
		t.Error("dev mode allows loopback")
	}
	bad := []string{"ftp://x.example/", "https://user@x.example/", "https://x.example/#f", "not a url",
		"https://127.0.0.1/", "http://x.example/"}
	for _, s := range bad {
		if checkURL(s, false, true) == nil {
			t.Errorf("checkURL(%q) should fail", s)
		}
	}
	if err := checkURL("https://x.example/i/abc", false, true); err != nil {
		t.Errorf("a plain https URL: %v", err)
	}
	if err := checkURL("http://127.0.0.1:8000/i/abc", true, true); err != nil {
		t.Errorf("dev allows http to loopback: %v", err)
	}
}

func TestCard(t *testing.T) {
	entries := []*Entry{
		{ID: "e1", Property: "tel", Value: "+15551234567", Label: "cell"},
		{ID: "e2", Property: "email", Value: "a@b.example"},
		{ID: "e3", Property: "adr", Adr: map[string]string{"locality": "Copán", "country-name": "Honduras"}},
		{ID: "e4", Property: "note", Value: "hidden"},
	}
	c := buildCard(entries, chosenIDs([]string{"e1", "e2", "e4"}, []string{"e3"}, []string{"e4"}), "Ann")
	props := c["properties"].(map[string]any)
	if n := props["name"].([]any); len(n) != 1 || n[0] != "Ann" {
		t.Errorf("name = %v", n)
	}
	if _, ok := props["note"]; ok {
		t.Error("except takes e4 out")
	}
	if _, ok := props["adr"]; !ok {
		t.Error("also adds e3")
	}
	enc, _ := json.Marshal(c)
	if got := string(enc); !strings.Contains(got, `"properties":{"name":[`) ||
		strings.Index(got, `"tel"`) > strings.Index(got, `"email"`) || strings.Index(got, `"email"`) > strings.Index(got, `"adr"`) ||
		strings.Contains(got, "order") {
		t.Errorf("properties are in card order, name first, the order key hidden: %s", got)
	}
	if validCard(map[string]any(c)) == nil {
		t.Error("a built card is valid")
	}
	if validCard(map[string]any{"type": []any{"h-card"}, "properties": map[string]any{}}) != nil {
		t.Error("a card with no name is not valid")
	}
	if validCard("x") != nil || validCard(map[string]any{"type": []any{"h-entry"}}) != nil {
		t.Error("a string, or an item that is not an h-card, is not a card")
	}
}

func TestVCard(t *testing.T) {
	c := buildCard([]*Entry{
		{ID: "e1", Property: "tel", Value: "+15551234567"},
		{ID: "e2", Property: "note", Value: "one; two, three\nfour " + strings.Repeat("x", 80)},
	}, map[string]bool{"e1": true, "e2": true}, "Ann Lee")
	out := string(vcard(c, "fallback"))
	if !strings.HasPrefix(out, "BEGIN:VCARD\r\nVERSION:4.0\r\n") || !strings.HasSuffix(out, "END:VCARD\r\n") {
		t.Fatalf("frame:\n%q", out)
	}
	if strings.Contains(strings.ReplaceAll(out, "\r\n", ""), "\n") {
		t.Error("every line ends in CRLF")
	}
	for _, line := range strings.Split(strings.TrimSuffix(out, "\r\n"), "\r\n") {
		if len(line) > 75 {
			t.Errorf("line over 75 octets: %q", line)
		}
	}
	if !strings.Contains(out, "FN:Ann Lee\r\n") {
		t.Errorf("FN missing:\n%s", out)
	}
	unfolded := strings.ReplaceAll(out, "\r\n ", "")
	if !strings.Contains(unfolded, `NOTE:one\; two\, three\nfour`) {
		t.Errorf("escaping:\n%s", unfolded)
	}
}
