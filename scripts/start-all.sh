#!/usr/bin/env bash
# Start gateway (:8790) and world (:8787) in background, then report health.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

"$ROOT/scripts/start-gateway.sh"
"$ROOT/scripts/start-world.sh"

echo "--- health ---"
curl -sf --noproxy '*' http://127.0.0.1:8790/api/health || echo "gateway: DOWN"
echo
curl -sf --noproxy '*' http://127.0.0.1:8787/api/health || echo "world: DOWN"
echo
