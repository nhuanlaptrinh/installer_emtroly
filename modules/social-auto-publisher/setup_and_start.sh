#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

resolve_python() {
  local cand
  if [[ -n "${PYTHON_BIN:-}" ]] && command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    cand="$(command -v "$PYTHON_BIN")"
    if "$cand" -c 'import sys,sqlite3; assert sys.version_info >= (3,10)' >/dev/null 2>&1; then
      printf '%s\n' "$cand"
      return 0
    fi
  fi
  for cand in \
    "$ROOT_DIR/.venv/bin/python" \
    "$HOME"/.local/share/installer_emtroly/dependencies/python*/bin/python3 \
    "/opt/homebrew/bin/python3" \
    "/usr/local/bin/python3" \
    "$(command -v python3 2>/dev/null || true)"; do
    if [[ -n "$cand" && -x "$cand" ]] && "$cand" -c 'import sys,sqlite3; assert sys.version_info >= (3,10)' >/dev/null 2>&1; then
      printf '%s\n' "$cand"
      return 0
    fi
  done
  return 1
}

PYTHON_BIN="$(resolve_python)" || { echo "Không tìm thấy Python 3.10+" >&2; exit 1; }
mkdir -p "$ROOT_DIR/media" "$ROOT_DIR/logs" "$ROOT_DIR/data"
if [[ ! -f "$ROOT_DIR/.env" ]]; then
  printf '%s\n' 'DRY_RUN=true' 'PAUSED=true' 'POLL_INTERVAL_SECONDS=300' 'GOOGLE_SHEET_TAB=Lịch đăng' > "$ROOT_DIR/.env"
  chmod 600 "$ROOT_DIR/.env" 2>/dev/null || true
fi
"$PYTHON_BIN" "$ROOT_DIR/app/cli.py" init >/dev/null
if command -v systemctl >/dev/null 2>&1; then
  UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
  mkdir -p "$UNIT_DIR"
  cat > "$UNIT_DIR/social-auto-publisher.service" <<EOF
[Unit]
Description=EmTroLy Social Auto Publisher
After=network-online.target

[Service]
Type=simple
WorkingDirectory=$ROOT_DIR
ExecStart="$PYTHON_BIN" "$ROOT_DIR/app/cli.py" run-loop
Restart=on-failure
RestartSec=10

[Install]
WantedBy=default.target
EOF
  systemctl --user daemon-reload || true
  systemctl --user enable social-auto-publisher.service || true
  systemctl --user restart social-auto-publisher.service || true
  echo "Đã cài user service (đang tạm dừng theo PAUSED=true)."
else
  echo "Đã khởi tạo runtime. Hãy chạy ./manage.sh resume để bật worker."
fi

