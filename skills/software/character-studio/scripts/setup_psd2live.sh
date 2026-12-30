#!/usr/bin/env bash
# Install / locate PSD2Live 3.15.0 (headless Linux x64) into a persistent user directory.
# Upstream: https://github.com/tsunehimatoi/psd2live (GPL-3.0)
# Usage: bash scripts/setup_psd2live.sh [--force]
set -euo pipefail

VERSION="${PSD2LIVE_VERSION:-3.15.0}"
DEST="${PSD2LIVE_HOME:-$HOME/.local/share/psd2live-$VERSION}"
BIN="$DEST/PSD2Live-headless/bin/psd2live-headless"
URL="https://github.com/tsunehimatoi/psd2live/releases/download/v${VERSION}/PSD2Live-${VERSION}-linux-x64-headless.tar.gz"
FORCE="${1:-}"

if command -v PSD2Live >/dev/null 2>&1 && [ "$FORCE" != "--force" ]; then
  echo "PSD2Live already on PATH: $(command -v PSD2Live)"
  exit 0
fi

if [ -x "$BIN" ] && [ "$FORCE" != "--force" ]; then
  echo "PSD2Live found at $BIN"
else
  echo "Downloading PSD2Live $VERSION (linux-x64 headless) ..."
  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT
  if ! curl --noproxy '*' -fL --retry 3 --connect-timeout 20 -o "$TMP/pkg.tar.gz" "$URL"; then
    echo "Direct download failed; retry through proxy ..." >&2
    curl -fL --retry 3 --connect-timeout 20 -o "$TMP/pkg.tar.gz" "$URL"
  fi
  mkdir -p "$DEST"
  tar -xzf "$TMP/pkg.tar.gz" -C "$DEST"
fi

if [ ! -x "$BIN" ]; then
  echo "error: expected binary not found: $BIN" >&2
  exit 1
fi
mkdir -p "$HOME/.local/bin"
# wrapper script (a bare symlink breaks the launcher's dirname($0) runtime lookup)
for name in PSD2Live psd2live; do
  printf '#!/usr/bin/env bash\nexec "%s" "$@"\n' "$BIN" > "$HOME/.local/bin/$name"
  chmod +x "$HOME/.local/bin/$name"
done
echo "PSD2Live ready: $BIN"
echo "wrappers: $HOME/.local/bin/PSD2Live, $HOME/.local/bin/psd2live"
"$BIN" -h | head -3
