-- The whole store of the Workers host. Times are milliseconds since 1970 (UTC).
-- Lists of ids and cards are JSON text.

create table accounts (
  name        text primary key,          -- the account name from HTIDP_ACCOUNTS
  token_hash  text not null,             -- sha256 of the bearer token, base64url
  owner_name  text not null              -- the owner's `name` (12 §3)
);

create table sessions (
  id       text primary key,             -- the cookie value: 16 random bytes
  account  text not null,
  created  integer not null
);

create table entries (
  id        text primary key,
  account   text not null,
  pos       integer not null,            -- the owner's order: the order they were added
  property  text not null,
  value     text not null,               -- JSON: a string, or an object of address parts
  label     text
);
create index entries_account on entries (account, pos);

create table views (
  id       text primary key,
  account  text not null,
  pos      integer not null,
  name     text not null,
  entries  text not null default '[]'
);
create index views_account on views (account, pos);

create table invites (
  id          text primary key,
  account     text not null,
  secret      text not null unique,
  name        text not null,
  note        text,
  view        text not null,
  review      integer not null default 0,
  uses_left   integer not null,
  expires     integer not null,
  created     integer not null,
  revoked     integer not null default 0
);
create index invites_account on invites (account, created);

create table connections (
  id              text primary key,
  account         text not null,
  secret          text not null unique,  -- the secret of my side, /c/<secret>
  listed          integer not null default 1, -- 0: the side of a failed accept (12 §7)
  state           text not null,         -- pending, active, ended
  name            text not null,         -- what I call myself on my side
  petname         text,
  view            text not null,
  also            text not null default '[]',
  except_ids      text not null default '[]',
  one_sided       integer not null default 0,
  created         integer not null,
  invite          text,                  -- the invite it was made from, for connect repeats
  connect_side    text,                  -- the `side` that connect was given (10 §3 step 6)
  peer            text,                  -- the URL of their side
  was             text not null default '[]', -- URLs my side had before a move
  forwarded       text,                  -- the new URL after `forward` (12 §8)
  checked         integer not null default 1, -- 0 until the check of 10 §3 step 5 passes
  check_until     integer,               -- when an unpassed check ends the connection
  side_hash       text,                  -- the JSON of my side when last compared, for `changed`
  theirs_state    text,
  theirs_name     text not null,
  theirs_note     text,
  theirs_card     text,
  theirs_fetched  integer,
  theirs_etag     text,
  theirs_actions  text                   -- the actions of their side as last fetched: name to href
);
create index connections_account on connections (account, created);
create unique index connections_repeat on connections (invite, connect_side);

create table jobs (
  id      integer primary key autoincrement,
  conn    text not null,
  kind    text not null,                 -- check, fetch, post
  action  text not null default '',      -- for post: changed, end, moved
  body    text not null default '{}',
  due     integer not null,
  tries   integer not null default 0,
  until   integer                        -- give up after this time
);
create unique index jobs_one on jobs (conn, kind, action);
create index jobs_due on jobs (due);
