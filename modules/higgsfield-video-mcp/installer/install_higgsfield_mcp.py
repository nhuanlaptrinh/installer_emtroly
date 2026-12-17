#!/usr/bin/env python3
"""Install the official Higgsfield MCP definition and its private Telegram agent."""

from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid


APP_ID = "higgsfield-video-mcp"
ACCOUNT_ID = "trolyhiggsfield"
AGENT_ID = "higgsfield-video-creator"
MCP_NAME = "higgsfield"
MCP_URL = "https://mcp.higgsfield.ai/mcp"
TOKEN_FILENAME = "telegram-higgsfield.token"


def module_root() -> Path:
    return Path(__file__).resolve().parents[1]


def load_video_telegram_access():
    source = module_root().parents[1] / "video_telegram_access.py"
    spec = importlib.util.spec_from_file_location("_emtroly_video_telegram_access_higgsfield", source)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Không tìm thấy bộ cấu hình Telegram dùng chung: {source}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def resolve_config_path() -> Path | None:
    configured = os.environ.get("OPENCLAW_CONFIG_PATH", "").strip()
    if configured and Path(configured).is_file():
        return Path(configured).expanduser().resolve()

    raw_home = os.environ.get("USERPROFILE" if os.name == "nt" else "HOME", "").strip()
    home = Path(raw_home).expanduser() if raw_home else Path.home()
    candidates = [home / "openclaw/openclaw.json"]
    candidates.extend(sorted(home.glob(".openclaw-member-*/openclaw.json")))
    candidates.extend([home / ".openclaw/openclaw.json", home / ".openclaw-member-emtroly/openclaw.json"])
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return None


def atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    temp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temp_path, path)
    try:
        path.chmod(0o600)
    except OSError:
        pass


def copy_skill(state_dir: Path, workspace: Path | None = None) -> None:
    source = module_root() / "skills" / "higgsfield-video-mcp"
    if not (source / "SKILL.md").is_file():
        raise RuntimeError(f"Thiếu skill Higgsfield: {source / 'SKILL.md'}")
    targets = [state_dir / "workspace" / "skills"]
    if workspace:
        targets.append(workspace / "skills")
    seen: set[Path] = set()
    for skills_root in targets:
        resolved_root = skills_root.expanduser().resolve()
        if resolved_root in seen:
            continue
        seen.add(resolved_root)
        target = resolved_root / "higgsfield-video-mcp"
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(source, target)


def token_file(state_dir: Path) -> Path:
    return state_dir / TOKEN_FILENAME


def require_private_bot(options: dict, state_dir: Path) -> None:
    mode = str(options.get("mode") or "separate_bot").strip().lower()
    if mode != "separate_bot":
        return
    supplied = str(options.get("bot_token") or "").strip()
    saved = token_file(state_dir)
    if supplied or (saved.is_file() and saved.read_text(encoding="utf-8", errors="ignore").strip()):
        return
    raise RuntimeError(
        "Higgsfield Video MCP yêu cầu Bot Telegram riêng. "
        "Hãy nhập Bot Token riêng trong cửa sổ cấu hình hoặc truyền --bot-token."
    )


def patch_private_account(config: dict, account_id: str, mode: str) -> None:
    if mode != "separate_bot":
        return
    telegram = ((config.get("channels") or {}).get("telegram") or {})
    accounts = telegram.get("accounts") if isinstance(telegram, dict) else None
    account = accounts.get(account_id) if isinstance(accounts, dict) else None
    if not isinstance(account, dict):
        return
    # A Higgsfield bot is private by default even if the primary EmTroLy bot has groups.
    account["groupPolicy"] = "allowlist"
    account["groupAllowFrom"] = []
    account["groups"] = {}


def configure_mcp(config_path: Path, mode: str, result: dict) -> Path:
    original = json.loads(config_path.read_text(encoding="utf-8-sig"))
    if not isinstance(original, dict):
        raise RuntimeError("openclaw.json phải là JSON object.")
    config = copy.deepcopy(original)
    mcp = config.setdefault("mcp", {})
    if not isinstance(mcp, dict):
        raise RuntimeError("openclaw.json có mcp không hợp lệ.")
    servers = mcp.setdefault("servers", {})
    if not isinstance(servers, dict):
        raise RuntimeError("openclaw.json có mcp.servers không hợp lệ.")
    entry = dict(servers.get(MCP_NAME)) if isinstance(servers.get(MCP_NAME), dict) else {}
    entry.update(
        {
            "enabled": True,
            "url": MCP_URL,
            "transport": "streamable-http",
            "auth": "oauth",
            "requestTimeoutMs": 120000,
            "connectionTimeoutMs": 15000,
            "oauth": {"identity": "shared"},
        }
    )
    servers[MCP_NAME] = entry
    patch_private_account(config, str(result.get("account_id") or ACCOUNT_ID), mode)

    backup = config_path.with_name(f"openclaw.json.bak-higgsfield-mcp-{time.strftime('%Y%m%d-%H%M%S')}")
    shutil.copy2(config_path, backup)
    atomic_write_json(config_path, config)
    return backup


def write_state(state_dir: Path, result: dict, mcp_backup: Path) -> Path:
    marker = state_dir / "module-state" / f"{APP_ID}.json"
    marker.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": APP_ID,
        "version": "1.0.0",
        "tier": "optional",
        "status": "installed",
        "installed_at": int(time.time()),
        "platform": sys.platform,
        "mcp": {
            "name": MCP_NAME,
            "url": MCP_URL,
            "transport": "streamable-http",
            "auth": "oauth",
            "oauth_identity": "shared",
            "authorization": "pending_owner_login",
        },
        "telegram": {
            "account_id": result.get("account_id") or ACCOUNT_ID,
            "agent_id": AGENT_ID,
            "mode": result.get("mode") or "separate_bot",
            "owner_ids": list(result.get("owner_ids") or []),
            "group_ids": list(result.get("group_ids") or []),
        },
        "config_backup": str(mcp_backup),
    }
    atomic_write_json(marker, payload)
    return marker


def restart_gateway(state_dir: Path) -> None:
    command = os.environ.get("OPENCLAW_CLI_ENTRY", "").strip()
    if not command:
        command = shutil.which("openclaw") or shutil.which("openclaw.cmd") or ""
    if not command:
        print("[Lưu ý] Không tìm thấy OpenClaw CLI để reload Gateway. Cấu hình vẫn đã được lưu.")
        return
    env = dict(os.environ)
    env["OPENCLAW_STATE_DIR"] = str(state_dir)
    env["OPENCLAW_CONFIG_PATH"] = str(state_dir / "openclaw.json")
    try:
        subprocess.run(
            [command, "gateway", "restart"],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=45,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        print("[Lưu ý] Gateway chưa được reload tự động. Hãy khởi động lại Gateway sau khi OAuth.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Install Higgsfield MCP for an OpenClaw member")
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--update", action="store_true")
    parser.add_argument("--configure-only", action="store_true")
    parser.add_argument("--telegram-config", default="")
    parser.add_argument("--telegram-mode", default="separate_bot")
    parser.add_argument("--bot-token", default="")
    parser.add_argument("--owner-ids", default="")
    parser.add_argument("--group-ids", default="")
    args = parser.parse_args()

    config_path = resolve_config_path()
    if config_path is None:
        raise RuntimeError("Không tìm thấy openclaw.json. Hãy cài Em Trợ Lý/OpenClaw trước khi cài Higgsfield Video MCP.")
    state_dir = config_path.parent
    vta = load_video_telegram_access()
    options = vta.load_cli_telegram_options(
        args.telegram_config,
        telegram_mode=args.telegram_mode,
        bot_token=args.bot_token,
        owner_ids=args.owner_ids,
        group_ids=args.group_ids,
    )
    if not options.get("mode"):
        options["mode"] = "separate_bot"
    require_private_bot(options, state_dir)

    raw_workspace = ""
    try:
        raw_workspace = str(
            ((json.loads(config_path.read_text(encoding="utf-8-sig")).get("agents") or {}).get("defaults") or {}).get(
                "workspace"
            )
            or ""
        ).strip()
    except (OSError, ValueError, AttributeError):
        raw_workspace = ""
    copy_skill(state_dir, Path(raw_workspace) if raw_workspace else None)
    result = vta.apply_video_app_telegram_config(
        state_dir=state_dir,
        app_id=APP_ID,
        requested_mode=str(options.get("mode") or "separate_bot"),
        bot_token=str(options.get("bot_token") or ""),
        owner_ids=options.get("owner_ids"),
        group_ids=options.get("group_ids"),
        account_id_override=ACCOUNT_ID,
        agent_id_override=AGENT_ID,
    )
    mcp_backup = configure_mcp(config_path, str(result.get("mode") or ""), result)
    marker = write_state(state_dir, result, mcp_backup)
    if result.get("active_bot_token"):
        vta.sync_telegram_menu_for_token(result["active_bot_token"])
    restart_gateway(state_dir)

    print(f"Higgsfield Video MCP đã cài tại {state_dir}")
    print(f"MCP URL: {MCP_URL}")
    print(f"Telegram account: {result.get('account_id') or ACCOUNT_ID}")
    print(f"State: {marker}")
    print("Bước tiếp theo: chạy 'openclaw mcp login higgsfield' trên đúng Gateway để hoàn tất OAuth.")
    print("Sau đó kiểm tra: 'openclaw mcp doctor higgsfield --probe'.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"Higgsfield Video MCP lỗi: {exc}", file=sys.stderr)
        raise SystemExit(1)
