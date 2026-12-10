package main

import (
	"database/sql"
	"encoding/json"
	"errors"
	"path/filepath"
	"time"

	_ "modernc.org/sqlite"
)

// Storage: one SQLite file. Every write and every read that a write depends on happens under
// App.mu, and the lock is never held across a request to another host.

const schema = `
CREATE TABLE IF NOT EXISTS accounts (name TEXT PRIMARY KEY, token TEXT NOT NULL, owner_name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ids (account TEXT, id TEXT, PRIMARY KEY (account, id));
CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, account TEXT NOT NULL, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS entries (account TEXT, id TEXT, seq INTEGER, property TEXT, value TEXT, adr TEXT, label TEXT,
  PRIMARY KEY (account, id));
CREATE TABLE IF NOT EXISTS views (account TEXT, id TEXT, seq INTEGER, name TEXT, entries TEXT, PRIMARY KEY (account, id));
CREATE TABLE IF NOT EXISTS invites (account TEXT, id TEXT, secret TEXT UNIQUE, seq INTEGER, name TEXT, note TEXT, view TEXT,
  review INTEGER, uses_left INTEGER, expires INTEGER, created INTEGER, revoked INTEGER, PRIMARY KEY (account, id));
CREATE TABLE IF NOT EXISTS conns (account TEXT, id TEXT, secret TEXT UNIQUE, seq INTEGER, data TEXT, PRIMARY KEY (account, id));
CREATE TABLE IF NOT EXISTS gone (secret TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, account TEXT, conn TEXT, target TEXT,
  body TEXT, due INTEGER, tries INTEGER, until_ INTEGER);
CREATE TABLE IF NOT EXISTS account_keys (account TEXT PRIMARY KEY, seed TEXT NOT NULL, key TEXT NOT NULL, jws TEXT);
CREATE TABLE IF NOT EXISTS vouches (account TEXT, id TEXT, pos INTEGER, chain TEXT, views TEXT, PRIMARY KEY (account, id));
CREATE TABLE IF NOT EXISTS view_policies (account TEXT, id TEXT, policy TEXT, PRIMARY KEY (account, id));
CREATE TABLE IF NOT EXISTS messages (account TEXT, conn TEXT, seq INTEGER, id TEXT, direction TEXT, kind TEXT,
  urgency TEXT, at INTEGER, body TEXT, file TEXT, delivery TEXT, reason TEXT,
  PRIMARY KEY (account, conn, seq), UNIQUE (account, conn, id));
CREATE TABLE IF NOT EXISTS digests (account TEXT PRIMARY KEY, times TEXT, zone TEXT, next INTEGER, count INTEGER);
CREATE TABLE IF NOT EXISTS contact_forms (account TEXT PRIMARY KEY, secret TEXT, is_on INTEGER);
CREATE TABLE IF NOT EXISTS form_hits (form TEXT, who TEXT, at INTEGER);
CREATE TABLE IF NOT EXISTS requests (account TEXT, id TEXT, name TEXT, tel TEXT, email TEXT, message TEXT,
  received INTEGER, PRIMARY KEY (account, id));
CREATE TABLE IF NOT EXISTS pushes (account TEXT, id TEXT, name TEXT, endpoint TEXT, p256dh TEXT, auth TEXT,
  added INTEGER, PRIMARY KEY (account, id));
CREATE TABLE IF NOT EXISTS host_values (name TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS ice (account TEXT PRIMARY KEY, turn_id TEXT, held TEXT);
`

// Levels 2 and 3 came after level 1 databases were made: their tables are added to an older
// file by CREATE TABLE IF NOT EXISTS, and a connection's later fields (keys, policy, the peer's
// inbox) are optional members of its JSON, so an older file opens as it is. Retry times of
// delivery are the due times of deliver jobs, one job for each lane (decision 221). Level 4
// adds only the ice table: the account's relay id and the list of relay servers last given out.

type Store struct {
	db *sql.DB
}

func openStore(dir string) (*Store, error) {
	dsn := "file:" + filepath.Join(dir, "htidp.sqlite") + "?_pragma=journal_mode(WAL)&_pragma=busy_timeout(10000)&_pragma=foreign_keys(off)"
	db, err := sql.Open("sqlite", dsn)
	if err != nil {
		return nil, err
	}
	db.SetMaxOpenConns(1)
	if _, err := db.Exec(schema); err != nil {
		return nil, err
	}
	return &Store{db: db}, nil
}

func (s *Store) Close() error { return s.db.Close() }

func (s *Store) exec(q string, args ...any) {
	if _, err := s.db.Exec(q, args...); err != nil {
		panic(err)
	}
}

// ---------------------------------------------------------------------------------------------
// Accounts and sessions

type Account struct {
	Name, Token, OwnerName string
}

func (s *Store) ensureAccount(name, token, ownerName string) {
	s.exec(`INSERT INTO accounts (name, token, owner_name) VALUES (?, ?, ?)
	  ON CONFLICT (name) DO UPDATE SET token = excluded.token`, name, token, ownerName)
	var n int
	s.db.QueryRow(`SELECT count(*) FROM views WHERE account = ?`, name).Scan(&n)
	var used int
	s.db.QueryRow(`SELECT count(*) FROM ids WHERE account = ?`, name).Scan(&used)
	if n == 0 && used == 0 {
		for _, v := range []string{"Everyone", "Friends", "Work"} {
			s.putView(name, &View{ID: s.newID(name), Name: v, Entries: []string{}})
		}
	}
}

func (s *Store) accountByToken(token string) *Account {
	if token == "" {
		return nil
	}
	a := &Account{}
	err := s.db.QueryRow(`SELECT name, token, owner_name FROM accounts WHERE token = ?`, token).Scan(&a.Name, &a.Token, &a.OwnerName)
	if err != nil {
		return nil
	}
	return a
}

func (s *Store) account(name string) *Account {
	a := &Account{}
	err := s.db.QueryRow(`SELECT name, token, owner_name FROM accounts WHERE name = ?`, name).Scan(&a.Name, &a.Token, &a.OwnerName)
	if err != nil {
		return nil
	}
	return a
}

func (s *Store) setOwnerName(account, name string) {
	s.exec(`UPDATE accounts SET owner_name = ? WHERE name = ?`, name, account)
}

func (s *Store) newSession(account string) string {
	t := secret()
	s.exec(`INSERT INTO sessions (token, account, created) VALUES (?, ?, ?)`, t, account, time.Now().Unix())
	return t
}

func (s *Store) sessionAccount(token string) *Account {
	var name string
	if err := s.db.QueryRow(`SELECT account FROM sessions WHERE token = ?`, token).Scan(&name); err != nil {
		return nil
	}
	return s.account(name)
}

// newID makes an id never used before in this account (00 §13).
func (s *Store) newID(account string) string {
	for {
		id := randomID()
		if s.claimID(account, id) {
			return id
		}
	}
}

// claimID records an id as used; false when it was used before.
func (s *Store) claimID(account, id string) bool {
	res, err := s.db.Exec(`INSERT OR IGNORE INTO ids (account, id) VALUES (?, ?)`, account, id)
	if err != nil {
		panic(err)
	}
	n, _ := res.RowsAffected()
	return n == 1
}

func (s *Store) nextSeq(table, account string) int64 {
	var n sql.NullInt64
	s.db.QueryRow(`SELECT max(seq) FROM `+table+` WHERE account = ?`, account).Scan(&n)
	return n.Int64 + 1
}

// ---------------------------------------------------------------------------------------------
// Entries

func (s *Store) entries(account string) []*Entry {
	rows, err := s.db.Query(`SELECT id, property, value, adr, label FROM entries WHERE account = ? ORDER BY seq`, account)
	if err != nil {
		panic(err)
	}
	defer rows.Close()
	var out []*Entry
	for rows.Next() {
		e := &Entry{}
		var adr string
		rows.Scan(&e.ID, &e.Property, &e.Value, &adr, &e.Label)
		if adr != "" {
			json.Unmarshal([]byte(adr), &e.Adr)
		}
		out = append(out, e)
	}
	return out
}

func (s *Store) entry(account, id string) *Entry {
	for _, e := range s.entries(account) {
		if e.ID == id {
			return e
		}
	}
	return nil
}

func (s *Store) putEntry(account string, e *Entry) {
	adr := ""
	if e.Property == "adr" {
		b, _ := json.Marshal(e.Adr)
		adr = string(b)
	}
	res, _ := s.db.Exec(`UPDATE entries SET value = ?, adr = ?, label = ? WHERE account = ? AND id = ?`, e.Value, adr, e.Label, account, e.ID)
	if n, _ := res.RowsAffected(); n == 0 {
		s.exec(`INSERT INTO entries (account, id, seq, property, value, adr, label) VALUES (?, ?, ?, ?, ?, ?, ?)`,
			account, e.ID, s.nextSeq("entries", account), e.Property, e.Value, adr, e.Label)
	}
}

func (s *Store) deleteEntry(account, id string) {
	s.exec(`DELETE FROM entries WHERE account = ? AND id = ?`, account, id)
}

// ---------------------------------------------------------------------------------------------
// Views

type View struct {
	ID, Name string
	Entries  []string
}

func (s *Store) views(account string) []*View {
	rows, err := s.db.Query(`SELECT id, name, entries FROM views WHERE account = ? ORDER BY seq`, account)
	if err != nil {
		panic(err)
	}
	defer rows.Close()
	var out []*View
	for rows.Next() {
		v := &View{}
		var ents string
		rows.Scan(&v.ID, &v.Name, &ents)
		json.Unmarshal([]byte(ents), &v.Entries)
		if v.Entries == nil {
			v.Entries = []string{}
		}
		out = append(out, v)
	}
	return out
}

func (s *Store) view(account, id string) *View {
	for _, v := range s.views(account) {
		if v.ID == id {
			return v
		}
	}
	return nil
}

func (s *Store) putView(account string, v *View) {
	b, _ := json.Marshal(v.Entries)
	if v.Entries == nil {
		b = []byte("[]")
	}
	res, _ := s.db.Exec(`UPDATE views SET name = ?, entries = ? WHERE account = ? AND id = ?`, v.Name, string(b), account, v.ID)
	if n, _ := res.RowsAffected(); n == 0 {
		s.exec(`INSERT INTO views (account, id, seq, name, entries) VALUES (?, ?, ?, ?, ?)`,
			account, v.ID, s.nextSeq("views", account), v.Name, string(b))
	}
}

func (s *Store) deleteView(account, id string) {
	s.exec(`DELETE FROM views WHERE account = ? AND id = ?`, account, id)
	s.exec(`DELETE FROM view_policies WHERE account = ? AND id = ?`, account, id)
}

// ---------------------------------------------------------------------------------------------
// Invites

type Invite struct {
	Account, ID, Secret, Name, Note, View string
	Review                                bool
	UsesLeft                              int
	Expires, Created                      int64
	Revoked                               bool
}

func (i *Invite) live(now int64) bool {
	return !i.Revoked && i.UsesLeft > 0 && now < i.Expires
}

const inviteCols = `account, id, secret, name, note, view, review, uses_left, expires, created, revoked`

func scanInvite(sc interface{ Scan(...any) error }) *Invite {
	i := &Invite{}
	if err := sc.Scan(&i.Account, &i.ID, &i.Secret, &i.Name, &i.Note, &i.View, &i.Review, &i.UsesLeft, &i.Expires, &i.Created, &i.Revoked); err != nil {
		return nil
	}
	return i
}

func (s *Store) invites(account string) []*Invite {
	rows, err := s.db.Query(`SELECT `+inviteCols+` FROM invites WHERE account = ? ORDER BY seq DESC`, account)
	if err != nil {
		panic(err)
	}
	defer rows.Close()
	var out []*Invite
	for rows.Next() {
		if i := scanInvite(rows); i != nil {
			out = append(out, i)
		}
	}
	return out
}

func (s *Store) invite(account, id string) *Invite {
	return scanInvite(s.db.QueryRow(`SELECT `+inviteCols+` FROM invites WHERE account = ? AND id = ?`, account, id))
}

func (s *Store) inviteBySecret(secret string) *Invite {
	return scanInvite(s.db.QueryRow(`SELECT `+inviteCols+` FROM invites WHERE secret = ?`, secret))
}

func (s *Store) putInvite(i *Invite) {
	res, _ := s.db.Exec(`UPDATE invites SET name = ?, note = ?, view = ?, review = ?, uses_left = ?, expires = ?, revoked = ?
	  WHERE account = ? AND id = ?`, i.Name, i.Note, i.View, i.Review, i.UsesLeft, i.Expires, i.Revoked, i.Account, i.ID)
	if n, _ := res.RowsAffected(); n == 0 {
		s.exec(`INSERT INTO invites (`+inviteCols+`, seq) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
			i.Account, i.ID, i.Secret, i.Name, i.Note, i.View, i.Review, i.UsesLeft, i.Expires, i.Created, i.Revoked,
			s.nextSeq("invites", i.Account))
	}
}

// ---------------------------------------------------------------------------------------------
// Connections. One row per connection; the fields are kept as JSON in one column.

type Conn struct {
	Account  string            `json:"-"`
	ID       string            `json:"-"`
	Secret   string            `json:"-"`
	State    string            `json:"state"` // pending, active, ended
	Name     string            `json:"name"`
	Petname  string            `json:"petname,omitempty"`
	View     string            `json:"view"`
	Also     []string          `json:"also"`
	Except   []string          `json:"except"`
	OneSided bool              `json:"one_sided,omitempty"`
	Created  int64             `json:"created"`
	Invite   string            `json:"invite,omitempty"`  // the invite it was made from
	Peer     string            `json:"peer,omitempty"`    // their side's URL
	Was      []string          `json:"was,omitempty"`     // my side's URLs before a move
	Forward  string            `json:"forward,omitempty"` // forwarded to this URL (12 §8)
	Checked  bool              `json:"checked,omitempty"` // the check of 10 §3 step 5 has passed
	Hidden   bool              `json:"hidden,omitempty"`  // a side made for an accept still in progress
	Theirs   Theirs            `json:"theirs"`
	ETag     string            `json:"etag,omitempty"`     // their side's ETag as last fetched
	MaxAge   int64             `json:"max_age,omitempty"`  // seconds
	Failures int               `json:"failures,omitempty"` // fetches failed in a row
	Shown    string            `json:"shown,omitempty"`    // hash of my side's JSON when the peer was last told
	Hrefs    map[string]string `json:"hrefs,omitempty"`    // their side's action URLs and keys link, as last fetched

	PeerKeys    *PeerKeys `json:"peer_keys,omitempty"`    // their key set as held (20 §8.3)
	Verified    string    `json:"verified,omitempty"`     // no, safety-number, in-person
	KeysFetched int64     `json:"keys_fetched,omitempty"` // when their keys were last read, for the gap of 20 §9.2

	Policy *Policy     `json:"policy,omitempty"` // its own policy; nil follows the view's (30 §2.1)
	Inbox  *PeerInbox  `json:"inbox,omitempty"`  // their inbox as held (30 §3)

	Notes []*Note `json:"notes,omitempty"` // the owner's notes about them, oldest first (12 §7)
}

// Note is something the owner keeps about the other person (12 §7). Nothing a peer reads holds it.
type Note struct {
	ID       string            `json:"id"`
	Property string            `json:"property"`
	Value    string            `json:"value,omitempty"` // every property but adr
	Adr      map[string]string `json:"adr,omitempty"`   // adr: the parts present
	Label    string            `json:"label,omitempty"`
	From     string            `json:"from,omitempty"` // the id of the reply it came from
	At       int64             `json:"at"`
}

// PeerInbox is the peer's inbox as last fetched: where to post, and the fields of its send.
type PeerInbox struct {
	URL    string          `json:"url"`
	Href   string          `json:"href"`
	ETag   string          `json:"etag,omitempty"`
	Fields json.RawMessage `json:"fields"`
}

// PeerKeys is a peer's key set as held, with a conflict or a new root on offer (20 §8.3).
type PeerKeys struct {
	JWS      string `json:"jws,omitempty"`
	Conflict string `json:"conflict,omitempty"`
	Offered  string `json:"offered,omitempty"`
	Href     string `json:"href,omitempty"`
	ETag     string `json:"etag,omitempty"`
	// Decision 123: their side's vouches, as last fetched.
	Vouches     []string `json:"vouches,omitempty"`
	VouchesHref string   `json:"vouches-href,omitempty"`
	VouchesETag string   `json:"vouches-etag,omitempty"`
}

type Theirs struct {
	Name    string `json:"name"`
	Note    string `json:"note,omitempty"`
	State   string `json:"state,omitempty"`
	Card    Card   `json:"card,omitempty"`
	Fetched int64  `json:"fetched,omitempty"`
}

func scanConn(sc interface{ Scan(...any) error }) *Conn {
	c := &Conn{}
	var data string
	if err := sc.Scan(&c.Account, &c.ID, &c.Secret, &data); err != nil {
		return nil
	}
	json.Unmarshal([]byte(data), c)
	if c.Also == nil {
		c.Also = []string{}
	}
	if c.Except == nil {
		c.Except = []string{}
	}
	return c
}

func (s *Store) conns(account string) []*Conn {
	rows, err := s.db.Query(`SELECT account, id, secret, data FROM conns WHERE account = ? ORDER BY seq DESC`, account)
	if err != nil {
		panic(err)
	}
	defer rows.Close()
	var out []*Conn
	for rows.Next() {
		if c := scanConn(rows); c != nil && !c.Hidden {
			out = append(out, c)
		}
	}
	return out
}

// allConns includes hidden ones.
func (s *Store) allConns(account string) []*Conn {
	rows, err := s.db.Query(`SELECT account, id, secret, data FROM conns WHERE account = ? ORDER BY seq DESC`, account)
	if err != nil {
		panic(err)
	}
	defer rows.Close()
	var out []*Conn
	for rows.Next() {
		if c := scanConn(rows); c != nil {
			out = append(out, c)
		}
	}
	return out
}

func (s *Store) conn(account, id string) *Conn {
	c := scanConn(s.db.QueryRow(`SELECT account, id, secret, data FROM conns WHERE account = ? AND id = ?`, account, id))
	if c != nil && c.Hidden {
		return nil
	}
	return c
}

func (s *Store) connAny(account, id string) *Conn {
	return scanConn(s.db.QueryRow(`SELECT account, id, secret, data FROM conns WHERE account = ? AND id = ?`, account, id))
}

func (s *Store) connBySecret(secret string) *Conn {
	return scanConn(s.db.QueryRow(`SELECT account, id, secret, data FROM conns WHERE secret = ?`, secret))
}

// connByInvitePeer finds the connection a repeated connect names (10 §3 step 6).
func (s *Store) connByInvitePeer(account, invite, peer string) *Conn {
	for _, c := range s.allConns(account) {
		if c.Invite == invite && c.Peer == peer && !c.OneSided {
			return c
		}
	}
	return nil
}

func (s *Store) putConn(c *Conn) {
	b, _ := json.Marshal(c)
	res, _ := s.db.Exec(`UPDATE conns SET data = ? WHERE account = ? AND id = ?`, string(b), c.Account, c.ID)
	if n, _ := res.RowsAffected(); n == 0 {
		s.exec(`INSERT INTO conns (account, id, secret, seq, data) VALUES (?, ?, ?, ?, ?)`,
			c.Account, c.ID, c.Secret, s.nextSeq("conns", c.Account), string(b))
	}
}

func (s *Store) deleteConn(account, id string) {
	s.exec(`DELETE FROM conns WHERE account = ? AND id = ?`, account, id)
}

// A secret that answers 410 for good: an ended side whose connection was removed, or the side
// of a failed accept.
func (s *Store) bury(secret string) {
	s.exec(`INSERT OR IGNORE INTO gone (secret) VALUES (?)`, secret)
}

func (s *Store) buried(secret string) bool {
	var n int
	s.db.QueryRow(`SELECT count(*) FROM gone WHERE secret = ?`, secret).Scan(&n)
	return n > 0
}

// ---------------------------------------------------------------------------------------------
// Jobs: work after a response that must survive a restart.

type Job struct {
	ID                                int64
	Kind, Account, Conn, Target, Body string
	Due                               int64
	Tries                             int
	Until                             int64
}

func (s *Store) addJob(j *Job) {
	s.exec(`INSERT INTO jobs (kind, account, conn, target, body, due, tries, until_) VALUES (?, ?, ?, ?, ?, ?, ?, ?)`,
		j.Kind, j.Account, j.Conn, j.Target, j.Body, j.Due, j.Tries, j.Until)
}

func (s *Store) dueJobs(now int64) []*Job {
	rows, err := s.db.Query(`SELECT id, kind, account, conn, target, body, due, tries, until_ FROM jobs WHERE due <= ? ORDER BY due LIMIT 50`, now)
	if err != nil {
		if errors.Is(err, sql.ErrConnDone) {
			return nil
		}
		panic(err)
	}
	defer rows.Close()
	var out []*Job
	for rows.Next() {
		j := &Job{}
		rows.Scan(&j.ID, &j.Kind, &j.Account, &j.Conn, &j.Target, &j.Body, &j.Due, &j.Tries, &j.Until)
		out = append(out, j)
	}
	return out
}

func (s *Store) deleteJob(id int64) { s.exec(`DELETE FROM jobs WHERE id = ?`, id) }

func (s *Store) rescheduleJob(id, due int64, tries int) {
	s.exec(`UPDATE jobs SET due = ?, tries = ? WHERE id = ?`, due, tries, id)
}

// deleteJobs drops the jobs of one kind for one connection.
func (s *Store) deleteJobs(kind, account, conn string) {
	s.exec(`DELETE FROM jobs WHERE kind = ? AND account = ? AND conn = ?`, kind, account, conn)
}

func (s *Store) hasJob(kind, account, conn string) bool {
	var n int
	s.db.QueryRow(`SELECT count(*) FROM jobs WHERE kind = ? AND account = ? AND conn = ?`, kind, account, conn).Scan(&n)
	return n > 0
}
