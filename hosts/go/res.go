package main

import (
	"bytes"
	"encoding/json"
)

// A resource as both forms show it (00 §3, §4). Handlers build one Res; the JSON encoder and
// the page template read the same value, so the two forms agree by construction.
type Res struct {
	Type     string
	Title    string // the page's <title> and heading; not a member
	Members  Obj
	Links    []Link
	Actions  []*Action
	Sections []Section // page only
}

// Section is, on a page only, a member list and the action that adds to it, under a heading of
// their own.
type Section struct {
	Heading, Member, Action string
}

// Group is, on a page only, a fieldset around some of a form's fields.
type Group struct {
	Legend string
	Names  []string
}

type Link struct {
	Rel, Href, Text string
}

type Action struct {
	Name, Href, Label string
	Fields            []*Field
	Prefill           bool    // fill text inputs from members of the same name (an edit form)
	Groups            []Group // page only: fieldsets around these fields
	Disclose          string  // page only: the form folded in a <details> with this summary
}

type Opt struct {
	Value string `json:"value"`
	Label string `json:"label"`
}

type Field struct {
	Name     string
	Type     string // text, url, json, boolean, integer, list
	Required bool
	Max      int
	Options  []Opt
	HasOpts  bool // options declared, even when there are none
	Label    string
	Long     bool   // a textarea
	Input    string // the HTML input type for plain text fields: tel, email
	NoHTML   bool   // a field only a program fills; the page leaves it out (00 §4)
	Raw      json.RawMessage // a field another host declared, passed on as it came (30 §3)
}

// Obj is an object whose members keep their order.
type Obj []KV

type KV struct {
	K string
	V any
}

// Time is an RFC 3339 time member: <time datetime> in a page.
type Time string

// Card is a microformats2 h-card, as parsed JSON.
type Card map[string]any

// IDs is a list of strings: entry ids, URLs.
type IDs []string

func (o Obj) Get(k string) (any, bool) {
	for _, kv := range o {
		if kv.K == k {
			return kv.V, true
		}
	}
	return nil, false
}

// Add appends a member, leaving out a value that is absent (00 §3: never null).
func (o *Obj) Add(k string, v any) {
	switch x := v.(type) {
	case nil:
		return
	case string:
		if x == "" {
			return
		}
	case Time:
		if x == "" {
			return
		}
	case Card:
		if x == nil {
			return
		}
	case Obj:
		if x == nil {
			return
		}
	}
	*o = append(*o, KV{k, v})
}

// Put appends a member even when it is empty (a list a type always carries).
func (o *Obj) Put(k string, v any) { *o = append(*o, KV{k, v}) }

func (o Obj) MarshalJSON() ([]byte, error) {
	var b bytes.Buffer
	b.WriteByte('{')
	for i, kv := range o {
		if i > 0 {
			b.WriteByte(',')
		}
		k, _ := json.Marshal(kv.K)
		b.Write(k)
		b.WriteByte(':')
		v, err := json.Marshal(kv.V)
		if err != nil {
			return nil, err
		}
		b.Write(v)
	}
	b.WriteByte('}')
	return b.Bytes(), nil
}

func (ids IDs) MarshalJSON() ([]byte, error) {
	if ids == nil {
		return []byte("[]"), nil
	}
	return json.Marshal([]string(ids))
}

func (f *Field) MarshalJSON() ([]byte, error) {
	if f.Raw != nil {
		return f.Raw, nil
	}
	o := Obj{{"type", f.Type}}
	if f.Required {
		o = append(o, KV{"required", true})
	}
	if f.HasOpts || f.Options != nil {
		opts := f.Options
		if opts == nil {
			opts = []Opt{}
		}
		o = append(o, KV{"options", opts})
	} else if f.Max > 0 {
		o = append(o, KV{"max", f.Max})
	}
	return json.Marshal(o)
}

func (r *Res) Obj() Obj {
	o := Obj{{"type", r.Type}}
	o = append(o, r.Members...)
	links := Obj{}
	for _, l := range r.Links {
		links = append(links, KV{l.Rel, map[string]string{"href": l.Href}})
	}
	o = append(o, KV{"links", links})
	actions := Obj{}
	for _, a := range r.Actions {
		fields := Obj{}
		for _, f := range a.Fields {
			fields = append(fields, KV{f.Name, f})
		}
		actions = append(actions, KV{a.Name, Obj{{"href", a.Href}, {"fields", fields}}})
	}
	o = append(o, KV{"actions", actions})
	return o
}

func (r *Res) MarshalJSON() ([]byte, error) { return json.Marshal(r.Obj()) }

func (r *Res) Link(rel string) string {
	for _, l := range r.Links {
		if l.Rel == rel {
			return l.Href
		}
	}
	return ""
}

func (r *Res) Self() string { return r.Link("self") }

// Field constructors.

func text(name, label string, max int) *Field {
	return &Field{Name: name, Type: "text", Max: max, Label: label}
}

func req(f *Field) *Field { f.Required = true; return f }

func long(f *Field) *Field { f.Long = true; return f }

func urlField(name, label string) *Field {
	return &Field{Name: name, Type: "url", Max: 2048, Label: label}
}

func listField(name, label string, opts []Opt) *Field {
	if opts == nil {
		opts = []Opt{}
	}
	return &Field{Name: name, Type: "list", Label: label, Options: opts, HasOpts: true}
}

func choice(name, label string, opts []Opt) *Field {
	if opts == nil {
		opts = []Opt{}
	}
	return &Field{Name: name, Type: "text", Label: label, Options: opts, HasOpts: true}
}

// Problem is an error body (00 §7).
func problemRes(status int, title, detail string) *Res {
	r := &Res{Type: "problem", Title: title}
	r.Members.Put("status", status)
	r.Members.Put("title", title)
	r.Members.Add("detail", detail)
	return r
}
