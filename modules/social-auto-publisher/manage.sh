#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ -z "${PYTHON_BIN:-}" ]]; then
  for cand in \
    "$ROOT_DIR/.venv/bin/python" \
    "$HOME"/.local/share/installer_emtroly/dependencies/python*/bin/python3 \
    "/opt/homebrew/bin/python3" \
    "/usr/local/bin/python3" \
    "$(command -v python3 2>/dev/null || true)"; do
    if [[ -n "$cand" && -x "$cand" ]]; then
      PYTHON_BIN="$cand"
      break
    fi
  done
fi
PYTHON_BIN="${PYTHON_BIN:-python3}"
exec "$PYTHON_BIN" "$ROOT_DIR/app/cli.py" "$@"

