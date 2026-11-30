package main

import (
	"encoding/json"
	"regexp"
	"slices"
	"time"
	_ "time/tzdata" // digest zones (32 §3) on a machine without a zone database
)

// The rules of level 3 that need no store: policy, the check of a post to an inbox (30 §5), and
// digest times (32 §3).

var urgencies = []string{"hold", "digest", "interrupt"} // lowest first
var policyKinds = []string{"text", "file", "request", "signal"}
var cardFields = []string{"name", "nickname", "photo", "tel", "email", "url", "adr", "org", "job-title", "bday", "note", "impp"}
var messageIDRE = regexp.MustCompile(`^[A-Za-z0-9_-]{22,64}$`)

const (
	mostWraps = 32
	maxFile   = 1048576
	inboxCap  = 1500000
	maxText   = 2000
	pageSize  = 50
)

var kindLabels = map[string]string{"text": "Text", "file": "Files", "request": "Requests for card details", "signal": "Calls"}
var sendKindLabels = map[string]string{"text": "Text", "file": "File", "request": "Request", "signal": "Call",
	"reply": "Reply", "retract": "Retract"}
var urgencyLabels = map[string]string{"interrupt": "Interrupt", "digest": "Digest", "hold": "Hold"}

// Policy is what a contact may send (30 §2.1).
type Policy struct {
	MaySend bool     `json:"may-send"`
	Kinds   []string `json:"kinds"`
	Urgency string   `json:"urgency"`
}

var defaultPolicy = Policy{MaySend: true, Kinds: []string{"text"}, Urgency: "digest"}

func urgencyRank(u string) int { return slices.Index(urgencies, u) }

// cleanPolicy gives a policy as stored: text always among the kinds, in their usual order.
func cleanPolicy(p *Policy) Policy {
	if p == nil {
		p = &defaultPolicy
	}
	kinds := []string{}
	for _, k := range policyKinds {
		if k == "text" || slices.Contains(p.Kinds, k) {
			kinds = append(kinds, k)
		}
	}
	u := p.Urgency
	if urgencyRank(u) < 0 {
		u = "digest"
	}
	return Policy{MaySend: p.MaySend, Kinds: kinds, Urgency: u}
}

func (p Policy) isDefault() bool {
	return p.MaySend && slices.Equal(p.Kinds, defaultPolicy.Kinds) && p.Urgency == defaultPolicy.Urgency
}

// marker is what a side's ETag must follow and its body does not show: empty for the default
// policy, so a side's tag is as it was before level 3 until the owner changes one.
func (p Policy) marker() string {
	if p.isDefault() {
		return ""
	}
	b, _ := json.Marshal(p)
	return hashOf(b)[:20]
}

// policyFields are the fields of a `policy` action (12 §5, §7).
func policyFields(useView bool) []*Field {
	var f []*Field
	if useView {
		f = append(f, &Field{Name: "use-view", Type: "boolean", Label: "Use the view's policy"})
	}
	f = append(f, &Field{Name: "may-send", Type: "boolean", Label: "May send messages"})
	var kinds []Opt
	for _, k := range policyKinds {
		kinds = append(kinds, Opt{k, kindLabels[k]})
	}
	f = append(f, listField("kinds", "Kinds", kinds))
	var us []Opt
	for _, u := range []string{"interrupt", "digest", "hold"} {
		us = append(us, Opt{u, urgencyLabels[u]})
	}
	f = append(f, choice("urgency", "Urgency", us))
	return f
}

// policyChange puts the fields read into the policy, or gives the name of the field that is wrong.
// The map holds may-send (bool), kinds ([]string) and urgency (string) when given.
func policyChange(cur Policy, got map[string]any) (Policy, string) {
	next := Policy{MaySend: cur.MaySend, Kinds: cur.Kinds, Urgency: cur.Urgency}
	if v, ok := got["may-send"].(bool); ok {
		next.MaySend = v
	}
	if v, ok := got["kinds"]; ok && v != nil {
		kinds, isList := v.([]string)
		if !isList {
			return cur, "kinds"
		}
		for _, k := range kinds {
			if !slices.Contains(policyKinds, k) {
				return cur, "kinds"
			}
		}
		next.Kinds = kinds
	}
	if u, ok := got["urgency"].(string); ok && u != "" {
		if urgencyRank(u) < 0 {
			return cur, "urgency"
		}
		next.Urgency = u
	}
	return cleanPolicy(&next), ""
}

// sendFields are the fields of an inbox's `send` (30 §3).
func sendFields(p Policy, keyed bool) []*Field {
	// 40 §5: signal only when listed and keyed; reply on every keyed connection.
	kinds := []string{}
	for _, k := range p.Kinds {
		if k != "signal" || keyed {
			kinds = append(kinds, k)
		}
	}
	if keyed {
		kinds = append(kinds, "reply")
	}
	kinds = append(kinds, "retract")
	var ko []Opt
	for _, k := range kinds {
		ko = append(ko, Opt{k, sendKindLabels[k]})
	}
	var uo []Opt
	for i := urgencyRank(p.Urgency); i >= 0; i-- {
		uo = append(uo, Opt{urgencies[i], urgencyLabels[urgencies[i]]})
	}
	f := []*Field{
		req(text("id", "Id", 64)),
		req(choice("kind", "Kind", ko)),
		req(choice("urgency", "Urgency", uo)),
	}
	if keyed {
		f = append(f, &Field{Name: "sealed", Type: "json", Required: true, Max: 65536, Label: "Sealed"})
		if slices.Contains(kinds, "file") {
			f = append(f, &Field{Name: "file", Type: "json", Max: 1400000, Label: "File"})
		}
	} else {
		f = append(f, long(text("text", "Text", maxText)))
		if slices.Contains(kinds, "request") {
			var co []Opt
			for _, c := range cardFields {
				co = append(co, Opt{c, c})
			}
			f = append(f, listField("fields", "Fields", co))
		}
		f = append(f, text("retracts", "Retracts", 64))
	}
	return f
}

// fieldsObj is fields as an action's JSON shows them.
func fieldsObj(fields []*Field) Obj {
	o := Obj{}
	for _, f := range fields {
		o = append(o, KV{f.Name, f})
	}
	return o
}

// InboxPolicy is what check needs: the kinds and urgency taken, and whether posts are sealed.
type InboxPolicy struct {
	Kinds   []string
	Urgency string
	Keyed   bool
}

// policyOfFields reads a held inbox's `send` fields back into what check needs.
func policyOfFields(fields map[string]any) InboxPolicy {
	opts := func(name string) []string {
		var out []string
		f, _ := fields[name].(map[string]any)
		list, _ := f["options"].([]any)
		for _, o := range list {
			if m, ok := o.(map[string]any); ok {
				if v, ok := m["value"].(string); ok {
					out = append(out, v)
				}
			}
		}
		return out
	}
	var kinds []string
	for _, k := range opts("kind") {
		if k != "retract" {
			kinds = append(kinds, k)
		}
	}
	top := "hold"
	for _, u := range opts("urgency") {
		if urgencyRank(u) > urgencyRank(top) {
			top = u
		}
	}
	_, keyed := fields["sealed"]
	return InboxPolicy{Kinds: kinds, Urgency: top, Keyed: keyed}
}

func b64Len(v any) int {
	s, ok := v.(string)
	if !ok {
		return -1
	}
	raw, ok := unb64u(s)
	if !ok {
		return -1
	}
	return len(raw)
}

// sealedFormOk is 23 §6 row 1, with at most 32 wraps: what a host can check without a key.
func sealedFormOk(v any) bool {
	s, ok := v.(map[string]any)
	if !ok || s["type"] != "sealed" {
		return false
	}
	if _, ok := s["head"].(string); !ok {
		return false
	}
	to, ok := s["to"].([]any)
	if !ok || len(to) < 1 || len(to) > mostWraps || b64Len(s["iv"]) != 12 || b64Len(s["ct"]) < 16 {
		return false
	}
	seen := map[string]bool{}
	for _, e := range to {
		m, ok := e.(map[string]any)
		if !ok || !isKid(m["kid"]) || b64Len(m["enc"]) != 32 || b64Len(m["key"]) != 32 {
			return false
		}
		kid := m["kid"].(string)
		if seen[kid] {
			return false
		}
		seen[kid] = true
	}
	return true
}

func textOk(v any) bool {
	s, ok := v.(string)
	return ok && cpLen(s) >= 1 && cpLen(s) <= maxText
}

// Refusal is why a post is not taken: a status, the field at fault, and a detail.
type Refusal struct {
	Status      int
	Field, Why string
}

// checkPost is 30 §5: nil when the body may be taken, else the first refusal in the spec's
// order. devices are the kids a wrap must reach.
func checkPost(p InboxPolicy, v any, devices map[string]bool) *Refusal {
	body, ok := v.(map[string]any)
	if !ok {
		return &Refusal{400, "", "The body is not a JSON object."}
	}
	if id, ok := body["id"].(string); !ok || !messageIDRE.MatchString(id) {
		return &Refusal{422, "id", "Not a message id."}
	}
	// Step 2 as 40 §5 changes it: reply on every keyed connection; signal and reply only keyed.
	kind, ok := body["kind"].(string)
	if !ok || !(slices.Contains(p.Kinds, kind) || kind == "retract" || (kind == "reply" && p.Keyed)) ||
		((kind == "signal" || kind == "reply") && !p.Keyed) {
		return &Refusal{422, "kind", "Not a kind this contact may send."}
	}
	urgency, ok := body["urgency"].(string)
	if !ok || urgencyRank(urgency) < 0 || urgencyRank(urgency) > urgencyRank(p.Urgency) {
		return &Refusal{422, "urgency", "Not an urgency this contact may use."}
	}
	_, hasFile := body["file"]
	if p.Keyed {
		for _, name := range []string{"text", "fields", "retracts"} {
			if _, ok := body[name]; ok {
				return &Refusal{422, name, "Not taken beside a seal."}
			}
		}
		if !sealedFormOk(body["sealed"]) {
			return &Refusal{422, "sealed", "Not a sealed payload."}
		}
		reaches := false
		for _, e := range body["sealed"].(map[string]any)["to"].([]any) {
			if devices[e.(map[string]any)["kid"].(string)] {
				reaches = true
			}
		}
		if !reaches {
			return &Refusal{422, "sealed", "No wrap is for a current device."}
		}
		if (kind == "file") != hasFile {
			return &Refusal{422, "file", "A file goes with kind file, and only then."}
		}
		if kind == "file" {
			f, ok := body["file"].(map[string]any)
			if !ok || b64Len(f["iv"]) != 12 || b64Len(f["ct"]) < 16 || b64Len(f["ct"]) > maxFile+16 {
				return &Refusal{422, "file", "Not a file box."}
			}
		}
		return nil
	}
	if _, ok := body["sealed"]; ok {
		return &Refusal{422, "sealed", "This connection is not keyed."}
	}
	if hasFile || kind == "file" {
		return &Refusal{422, "file", "Files go only on a keyed connection."}
	}
	if _, hasText := body["text"]; (kind == "text" || hasText) && !textOk(body["text"]) {
		return &Refusal{422, "text", "1 to 2000 characters."}
	}
	if kind == "request" {
		fl, ok := body["fields"].([]any)
		good := ok && len(fl) >= 1 && len(fl) <= len(cardFields)
		seen := map[string]bool{}
		for _, x := range fl {
			s, isStr := x.(string)
			if !isStr || !slices.Contains(cardFields, s) || seen[s] {
				good = false
				break
			}
			seen[s] = true
		}
		if !good {
			return &Refusal{422, "fields", "1 to 12 card properties, none twice."}
		}
	}
	if kind == "retract" {
		if r, ok := body["retracts"].(string); !ok || !messageIDRE.MatchString(r) {
			return &Refusal{422, "retracts", "Not a message id."}
		}
	}
	return nil
}

// sameBody compares two bodies as JSON with keys sorted at every depth; encoding/json sorts
// the keys of a map, which is what a decoded body is.
func sameBody(a, b any) bool {
	x, err1 := json.Marshal(a)
	y, err2 := json.Marshal(b)
	return err1 == nil && err2 == nil && string(x) == string(y)
}

// --- digest times (32 §3) --------------------------------------------------------------------

var digestHours = func() []string {
	var h []string
	for i := 0; i < 24; i++ {
		h = append(h, time.Date(2000, 1, 1, i, 0, 0, 0, time.UTC).Format("15:04"))
	}
	return h
}()

var defaultDigest = []string{"18:00"}

func zoneOf(name string) *time.Location {
	if name == "" {
		name = "UTC"
	}
	if name == "Local" {
		return nil
	}
	loc, err := time.LoadLocation(name)
	if err != nil {
		return nil
	}
	return loc
}

// wallAsUTC is the wall clock of loc at t, read as if it were UTC.
func wallAsUTC(loc *time.Location, t int64) int64 {
	w := time.Unix(t, 0).In(loc)
	return time.Date(w.Year(), w.Month(), w.Day(), w.Hour(), w.Minute(), w.Second(), 0, time.UTC).Unix()
}

// nextDigest is the first digest time after `after`, by the clock of zone. An hour that a change
// of clocks skips is skipped; one that comes twice counts once, the first time. ok is false for
// an unknown zone or no times.
func nextDigest(times []string, zone string, after int64) (int64, bool) {
	loc := zoneOf(zone)
	if loc == nil || len(times) == 0 {
		return 0, false
	}
	w := time.Unix(after, 0).In(loc)
	var best int64
	found := false
	for day := -1; day <= 2; day++ {
		for _, hhmm := range times {
			hour := int(hhmm[0]-'0')*10 + int(hhmm[1]-'0')
			asUTC := time.Date(w.Year(), w.Month(), w.Day()+day, hour, 0, 0, 0, time.UTC).Unix()
			var first int64
			has := false
			for _, probe := range []int64{asUTC - 12*3600, asUTC + 12*3600} {
				_, off := time.Unix(probe, 0).In(loc).Zone()
				t := asUTC - int64(off)
				if wallAsUTC(loc, t) != asUTC {
					continue // skipped by a change of clocks
				}
				if !has || t < first {
					first, has = t, true
				}
			}
			if has && first > after && (!found || first < best) {
				best, found = first, true
			}
		}
	}
	return best, found
}
