#!/usr/bin/env bash
# Local end-to-end test: Worker (wrangler dev, local D1+R2) + GitHub API mock + Python engine.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
export WRANGLER_SEND_METRICS=false
export MOCK_GH_LOG="$TMP/gh.log"
cd "$ROOT/worker"
rm -rf .wrangler/state/e2e
npx wrangler d1 migrations apply quantlab --local --persist-to .wrangler/state/e2e >/dev/null
curl -s -o /dev/null http://127.0.0.1:8787 && { echo "port 8787 busy: stop the old wrangler dev first"; exit 1; }
setsid python3 "$ROOT/scripts/mock_github.py" 8790 & MOCK=$!
setsid npx wrangler dev --local --port 8787 --persist-to .wrangler/state/e2e \
  --var ADMIN_TOKEN:test-admin-token --var ENGINE_TOKEN:test-engine-token --var GITHUB_TOKEN:test-gh-token \
  --var GITHUB_API:http://127.0.0.1:8790 --var GITHUB_OWNER:o --var GITHUB_REPO:r \
  --var ALLOWED_ORIGINS:http://localhost:8080 > "$TMP/wrangler.log" 2>&1 & W=$!
trap 'kill -- -$MOCK -$W 2>/dev/null || true' EXIT
for i in $(seq 1 60); do curl -sf http://127.0.0.1:8787/api/health >/dev/null && break; sleep 1; done
cd "$ROOT/engine"
QUANTLAB_E2E_URL=http://127.0.0.1:8787 python3 -m pytest -q tests/test_worker_e2e.py "$@"

# seed a replay through the real CLI, then smoke-test the dashboard UI
SID=$(curl -s -H "Authorization: Bearer test-admin-token" "http://127.0.0.1:8787/api/strategies?limit=1" | python3 -c "import sys,json;print(json.load(sys.stdin)['records'][0]['id'])")
QUANTLAB_API_URL=http://127.0.0.1:8787 QUANTLAB_ENGINE_TOKEN=test-engine-token \
  python3 -m quantlab replay --strategy "$SID" --instrument NAS100 --date 2024-04-10 --session newyork --display-tf 5m --cache-dir "$TMP/cache"
(cd "$ROOT/dashboard" && exec setsid python3 -m http.server 8080 --bind 127.0.0.1 >/dev/null 2>&1) & WEB=$!
trap 'kill -- -$MOCK -$W -$WEB 2>/dev/null || true' EXIT
SHOTS="${SHOTS:-$TMP/shots}"; mkdir -p "$SHOTS"
sleep 1
node "$ROOT/scripts/ui_smoke.mjs" http://localhost:8080 http://127.0.0.1:8787 test-admin-token "$SHOTS"
echo "screenshots: $SHOTS"
