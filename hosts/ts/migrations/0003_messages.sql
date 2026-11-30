-- Level 3: messages (30), the contact form (31), notices and push (32). Times are milliseconds
-- since 1970 (UTC).
--
-- D1 holds at most 2,000,000 bytes in one value or row, and 100,000 bytes in one SQL statement.
-- A post may be 1,500,000 bytes, nearly all of it the file box, so the box has a table of its own
-- (a message row stays small and a page of messages never loads files) and every value is a bound
-- parameter, never text in the statement.

-- A policy (30 §2.1) as JSON {may-send, kinds, urgency}; null on a view is the default policy,
-- null on a connection means the view's.
alter table views add column policy text;
alter table connections add column policy text;
-- The peer's inbox as held (30 §3): JSON {url, href, etag, fields}, or null.
alter table connections add column peer_inbox text;

-- Digest times (32 §3): JSON list of "hh:00", null for the default ["18:00"].
alter table accounts add column digest_times text;
alter table accounts add column zone text;
alter table accounts add column digest_count integer not null default 0;
alter table accounts add column next_digest integer;

create table messages (
  account   text not null,
  conn      text not null,
  seq       integer not null,
  id        text not null,
  direction text not null,             -- in or out
  kind      text not null,
  urgency   text not null,
  at        integer not null,
  body      text not null,             -- the post's members but the file, JSON
  has_file  integer not null default 0,
  delivery  text,                      -- out only: sent, delivered or failed
  reason    text,                      -- failed only: a status, timeout or 410
  primary key (conn, seq),
  unique (conn, id)
);

create table message_files (
  conn  text not null,
  id    text not null,
  file  text not null,                 -- the file box (30 §4), JSON
  primary key (conn, id)
);

create table contact_forms (
  account text primary key,
  secret  text unique,
  is_on   integer not null default 0
);

-- Secrets that once named something and now answer 410 (31 §2: a renewed form).
create table dead_secrets (
  secret text primary key
);

-- Notes taken by a form, for its limits (31 §6): who is a hash of the client address and secret.
create table form_hits (
  form text not null,
  who  text not null,
  at   integer not null
);
create index form_hits_form on form_hits (form, at);

create table requests (
  account  text not null,
  id       text not null,
  name     text not null,
  tel      text,
  email    text,
  message  text not null,
  received integer not null,
  primary key (account, id)
);

create table pushes (
  account  text not null,
  id       text not null,
  name     text,
  endpoint text not null,
  p256dh   text not null,
  auth     text not null,
  added    integer not null,
  primary key (account, id)
);

-- Values of the whole host: 'vapid', the VAPID key as a private JWK.
create table host_values (
  name  text primary key,
  value text not null
);

-- Notices for the event stream (32 §4). A Worker holds no state between requests, so a stream
-- polls this table for rows past the last it sent; rows older than an hour are cleared.
create table notices (
  id      integer primary key autoincrement,
  account text not null,
  body    text not null,
  at      integer not null
);
create index notices_account on notices (account, id);
