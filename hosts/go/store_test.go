package main

import (
	"database/sql"
	"path/filepath"
	"testing"
)

// The schema a level 2 host wrote (step 8c), before the level 3 tables.
const schemaLevel2 = `
CREATE TABLE accounts (name TEXT PRIMARY KEY, token TEXT NOT NULL, owner_name TEXT NOT NULL);
CREATE TABLE ids (account TEXT, id TEXT, PRIMARY KEY (account, id));
CREATE TABLE sessions (token TEXT PRIMARY KEY, account TEXT NOT NULL, created INTEGER NOT NULL);
CREATE TABLE entries (account TEXT, id TEXT, seq INTEGER, property TEXT, value TEXT, adr TEXT, label TEXT,
  PRIMARY KEY (account, id));
CREATE TABLE views (account TEXT, id TEXT, seq INTEGER, name TEXT, entries TEXT, PRIMARY KEY (account, id));
CREATE TABLE invites (account TEXT, id TEXT, secret TEXT UNIQUE, seq INTEGER, name TEXT, note TEXT, view TEXT,
  review INTEGER, uses_left INTEGER, expires INTEGER, created INTEGER, revoked INTEGER, PRIMARY KEY (account, id));
CREATE TABLE conns (account TEXT, id TEXT, secret TEXT UNIQUE, seq INTEGER, data TEXT, PRIMARY KEY (account, id));
CREATE TABLE gone (secret TEXT PRIMARY KEY);
CREATE TABLE jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, account TEXT, conn TEXT, target TEXT,
  body TEXT, due INTEGER, tries INTEGER, until_ INTEGER);
CREATE TABLE account_keys (account TEXT PRIMARY KEY, seed TEXT NOT NULL, key TEXT NOT NULL, jws TEXT);
CREATE TABLE vouches (account TEXT, id TEXT, pos INTEGER, chain TEXT, views TEXT, PRIMARY KEY (account, id));
INSERT INTO accounts VALUES ('alice', 'tok', 'Alice');
INSERT INTO views VALUES ('alice', 'v1', 1, 'Friends', '[]');
INSERT INTO conns VALUES ('alice', 'c1', 'sec1', 1,
  '{"state":"active","name":"Alice","view":"v1","also":[],"except":[],"peer":"https://b.example/c/x","theirs":{"name":"Bob"}}');
`

func TestOpensLevel2Store(t *testing.T) {
	dir := t.TempDir()
	db, err := sql.Open("sqlite", "file:"+filepath.Join(dir, "htidp.sqlite"))
	if err != nil {
		t.Fatal(err)
	}
	if _, err := db.Exec(schemaLevel2); err != nil {
		t.Fatal(err)
	}
	db.Close()

	st, err := openStore(dir)
	if err != nil {
		t.Fatalf("a level 2 file does not open: %v", err)
	}
	defer st.Close()
	a := &App{st: st, base: "https://a.example"}
	c := st.connAny("alice", "c1")
	if c == nil || c.Theirs.Name != "Bob" {
		t.Fatalf("the connection did not survive: %+v", c)
	}
	if c.Policy != nil || c.Inbox != nil {
		t.Error("a level 2 connection has no policy of its own and no inbox held")
	}
	if p := a.policyOf(c); !p.MaySend || p.Urgency != defaultPolicy.Urgency {
		t.Errorf("policy in force = %+v, want the default", p)
	}
	m := a.storeMessage(c, map[string]any{"id": "m1", "kind": "text", "urgency": "hold", "text": "hi"}, "in")
	if got := a.message(c, "m1"); got == nil || got.Seq != m.Seq || got.Body["text"] != "hi" {
		t.Errorf("a message did not store in the new table: %+v", got)
	}
	if d := a.digestOf("alice"); len(d.Times) != 1 || d.Times[0] != "18:00" || d.Zone != "UTC" || d.HasNext {
		t.Errorf("digest = %+v, want the defaults", d)
	}
}
