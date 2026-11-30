-- Level 4: calls (40). Times are milliseconds since 1970 (UTC).
--
-- A message's own tries and next try: signals and the other kinds are delivered in two lanes, and
-- each lane keeps its own schedule (40 §6, decision 221).
alter table messages add column tries integer not null default 0;
alter table messages add column next_try integer;

-- An account's relay id, which names nothing (40 §9), and the ice-servers list it last gave out,
-- as JSON {mark, made, servers, expires}, given again until half its life is gone (decision 222).
alter table accounts add column turn_id text;
alter table accounts add column ice text;
