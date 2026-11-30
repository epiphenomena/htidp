-- Level 2: keys (20) and vouches (21). Times are milliseconds since 1970 (UTC).

create table account_keys (
  account  text primary key,
  seed     text not null,                -- the host key's 32-byte Ed25519 seed, hex (20 §6)
  key      text not null,                -- its public key, base64url
  jws      text                          -- the owner's published key set (20 §3), or null
);

create table vouches (
  account  text not null,
  id       text not null,
  pos      integer not null,
  chain    text not null,                -- JSON list of JWS tokens (21 §3)
  views    text not null default '[]',   -- the views it is shown in
  primary key (account, id)
);

-- The peer's key set as held: JSON {jws, conflict, offered, href, etag} (20 §7).
alter table connections add column peer_keys text;
-- no, safety-number or in-person (20 §8)
alter table connections add column verified text;
-- when their keys resource was last fetched
alter table connections add column keys_fetched integer;
