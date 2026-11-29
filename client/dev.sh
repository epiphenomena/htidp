#!/usr/bin/env bash
# Two Python hosts and the client, for development:
#   alice  http://127.0.0.1:8101  token a
#   bob    http://127.0.0.1:8102  token b
#   client http://127.0.0.1:8100
# Data is kept in memory; stop with Ctrl-C. Seed the cards with: uv run --script client/seed.py
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
run="$here/../hosts/python/run"
origin="http://127.0.0.1:8100,http://localhost:8100"

pids=()
cleanup() { kill "${pids[@]}" 2>/dev/null || true; wait 2>/dev/null || true; }
trap cleanup EXIT INT TERM

start_host() {
  PORT="$1" HTIDP_BASE_URL="http://127.0.0.1:$1" HTIDP_DEV=1 HTIDP_ACCOUNTS="$2" \
    HTIDP_DATA="${HTIDP_DATA:-}" HTIDP_CLIENT_ORIGIN="$origin" "$run" &
  pids+=($!)
}

start_host 8101 alice:a
start_host 8102 bob:b,carol:c,dan:d,erin:e,grace:g
python3 -m http.server 8100 --bind 127.0.0.1 --directory "$here" &
pids+=($!)

for port in 8101 8102; do
  for _ in $(seq 100); do
    curl -fs "http://127.0.0.1:$port/healthz" >/dev/null 2>&1 && break
    sleep 0.2
  done
done
echo "client http://127.0.0.1:8100  alice http://127.0.0.1:8101 (token a)  bob http://127.0.0.1:8102 (token b)"
wait
