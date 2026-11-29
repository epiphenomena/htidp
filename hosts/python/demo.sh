#!/bin/sh
# Two Python hosts, Alice on 8101 and Bob on 8102. Alice makes an invite, Bob accepts it, and
# each host prints the card it holds for the other. Everything goes through curl and the JSON
# owner interface; python3 only picks values out of the answers.
set -eu

here="$(dirname "$(readlink -f "$0")")"
A=http://127.0.0.1:8101
B=http://127.0.0.1:8102
data="$(mktemp -d)"
pids=""

stop() {
    for pid in $pids; do kill "$pid" 2>/dev/null || true; done
    wait 2>/dev/null || true
    rm -rf "$data"
}
trap stop EXIT INT TERM

start() {  # port account:token
    mkdir -p "$data/$1"
    PORT=$1 HTIDP_BASE_URL=http://127.0.0.1:$1 HTIDP_DEV=1 HTIDP_ACCOUNTS=$2 HTIDP_DATA="$data/$1" \
        "$here/run" >"$data/$1.log" 2>&1 &
    pids="$pids $!"
}

ready() {
    for _ in $(seq 1 100); do
        curl -fs "$1/healthz" >/dev/null 2>&1 && return 0
        sleep 0.1
    done
    echo "the host at $1 did not start; its log:" >&2
    cat "$data/${1##*:}.log" >&2
    exit 1
}

post() {  # base token path json
    curl -fsS -X POST -H "Authorization: Bearer $2" -H "Accept: application/json" \
        -H "Content-Type: application/json" -d "$4" "$1$3"
}

get() {  # base token path
    curl -fsS -H "Authorization: Bearer $2" -H "Accept: application/json" "$1$3"
}

pick() {  # a Python expression on the JSON read from stdin, called d
    python3 -c "import json, sys; d = json.load(sys.stdin); print($1)"
}

start 8101 alice:a
start 8102 bob:b
ready $A
ready $B

post $A a /u/alice/update '{"name": "Alice"}' >/dev/null
post $A a /u/alice/card/add-entry '{"property": "name", "value": "Alice Example"}' >/dev/null
post $A a /u/alice/card/add-entry '{"property": "tel", "value": "+15555550100", "label": "mobile"}' >/dev/null
post $A a /u/alice/card/add-entry '{"property": "email", "value": "alice@a.example"}' >/dev/null
post $A a /u/alice/views/v2/update '{"entries": ["e1", "e2", "e3"]}' >/dev/null

post $B b /u/bob/update '{"name": "Bob"}' >/dev/null
post $B b /u/bob/card/add-entry '{"property": "name", "value": "Bob Sample"}' >/dev/null
post $B b /u/bob/card/add-entry '{"property": "email", "value": "bob@b.example"}' >/dev/null
post $B b /u/bob/views/v1/update '{"entries": ["e1", "e2"]}' >/dev/null

invite="$(post $A a /u/alice/invites/create '{"view": "v2", "note": "From the demo"}' | pick 'd["url"]')"
echo "Alice's invite: $invite"

post $B b /u/bob/connections/accept "{\"invite\": \"$invite\", \"view\": \"v1\"}" >/dev/null
echo "Bob accepted it."

# Alice's host checks Bob's side and fetches his card in the background; wait for it.
for _ in $(seq 1 100); do
    has="$(get $A a /u/alice/connections | pick '"card" in (d["connections"] or [{}])[0].get("theirs", {})')"
    [ "$has" = True ] && break
    sleep 0.2
done

echo
echo "Bob's host holds Alice's card:"
get $B b /u/bob/connections | pick 'json.dumps(d["connections"][0]["theirs"]["card"], indent=2)'
echo
echo "Alice's host holds Bob's card:"
get $A a /u/alice/connections | pick 'json.dumps(d["connections"][0]["theirs"]["card"], indent=2)'
echo
echo "Alice's side as vCard, as Bob's host would offer it:"
side="$(get $B b /u/bob/connections | pick 'd["connections"][0]["links"]["peer"]["href"]')"
curl -fsS "$side/card.vcf" | tr -d '\r'
