#!/usr/bin/env python3
"""Install Muse Video 2 through the Token Codex video API and its private Telegram agent."""

from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import uuid


APP_ID = "beatapi-video-mcp"
ACCOUNT_ID = "trolymusevideo"
AGENT_ID = "beatapi-video-creator"
MCP_NAME = "beatapi"
API_BASE = "https://codex.anhlaptrinh.vn/v1"
API_KEY_ENV = "TOKEN_CODEX_API_KEY"
DEFAULT_CAPABILITY = "model:muse-video-2"
LEGACY_API_KEY_ENV = "BEATAPI_API_KEY"
LEGACY_MCP_URL_ENV = "BEATAPI_MCP_URL"
TOKEN_FILENAME = "telegram-beatapi-video.token"
ENV_ASSIGN_RE = re.compile(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")


def module_root() -> Path:
    return Path(__file__).resolve().parents[1]


def load_video_telegram_access():
    source = module_root().parent / "video_telegram_access.py"
    spec = importlib.util.spec_from_file_location("_emtroly_video_telegram_access_beatapi", source)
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


def resolve_app_env_path() -> Path:
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app:
            return Path(local_app).expanduser() / "EmTroLy" / "Apps" / APP_ID / ".env"
        raw_home = os.environ.get("USERPROFILE", "").strip()
        home = Path(raw_home).expanduser() if raw_home else Path.home()
        return home / "AppData" / "Local" / "EmTroLy" / "Apps" / APP_ID / ".env"
    raw_home = os.environ.get("HOME", "").strip()
    home = Path(raw_home).expanduser() if raw_home else Path.home()
    return home / ".local" / "share" / "installer_emtroly" / "apps" / APP_ID / ".env"


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    with temp_path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(temp_path, path)
    try:
        path.chmod(0o600)
    except OSError:
        pass


def atomic_write_json(path: Path, data: dict) -> None:
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def normalize_api_key(raw: str | None) -> str:
    val = str(raw or "").strip()
    if not val:
        return ""
    if "\r" in val or "\n" in val:
        raise ValueError("Token Codex API Key không được chứa ký tự xuống dòng.")
    if val.lower().startswith("bearer "):
        val = val[7:].strip()
    if (len(val) >= 2) and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
        val = val[1:-1].strip()
    return val


def normalize_beatapi_key(raw: str | None) -> str:
    return normalize_api_key(raw)


def _unquote_env_value(raw_val: str) -> str:
    val = raw_val.strip()
    if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
        inner = val[1:-1]
        out: list[str] = []
        i = 0
        while i < len(inner):
            ch = inner[i]
            if ch == "\\" and i + 1 < len(inner):
                nxt = inner[i + 1]
                if nxt in ('"', "\\"):
                    out.append(nxt)
                    i += 2
                    continue
                if nxt == "n":
                    out.append("\n")
                    i += 2
                    continue
                if nxt == "r":
                    out.append("\r")
                    i += 2
                    continue
            out.append(ch)
            i += 1
        return "".join(out)
    if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
        return val[1:-1]
    return re.split(r"\s+#", val, maxsplit=1)[0].strip()


def _format_env_value(value: str) -> str:
    if "\r" in value or "\n" in value:
        raise ValueError("Giá trị .env không được chứa ký tự xuống dòng.")
    if value == "":
        return ""
    if any(ch.isspace() or ch in '#"\'=\\' for ch in value):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def read_env_map(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    try:
        raw_text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return {}
    for line in raw_text.splitlines():
        trimmed = line.strip()
        if not trimmed or trimmed.startswith("#"):
            continue
        match = ENV_ASSIGN_RE.match(trimmed)
        if match:
            values[match.group(1).strip()] = _unquote_env_value(match.group(2))
    return values


def upsert_env_vars(path: Path, updates: dict[str, str], remove_keys: set[str] | None = None) -> None:
    remove = set(remove_keys or set())
    existing_lines: list[str] = []
    if path.is_file():
        try:
            existing_lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        except OSError:
            existing_lines = []

    handled: set[str] = set()
    out_lines: list[str] = []
    for raw_line in existing_lines:
        trimmed = raw_line.strip()
        match = ENV_ASSIGN_RE.match(trimmed) if (trimmed and not trimmed.startswith("#")) else None
        if not match:
            out_lines.append(raw_line)
            continue
        key = match.group(1).strip()
        if key in remove and key not in updates:
            continue
        if key in handled:
            continue
        handled.add(key)
        if key in updates:
            out_lines.append(f"{key}={_format_env_value(updates[key])}")
        else:
            out_lines.append(raw_line)

    for key, val in updates.items():
        if key not in handled:
            out_lines.append(f"{key}={_format_env_value(val)}")
            handled.add(key)

    while out_lines and out_lines[-1] == "":
        out_lines.pop()
    content = ("\n".join(out_lines) + "\n") if out_lines else ""
    atomic_write_text(path, content)


def extract_raw_telegram_config(telegram_config_path: str) -> dict:
    if not telegram_config_path or not str(telegram_config_path).strip():
        return {}
    path = Path(str(telegram_config_path).strip())
    if not path.is_file():
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def read_member_codex_key(state_dir: Path) -> str:
    secret_file = state_dir / "member-provider.secret"
    if not secret_file.is_file():
        return ""
    try:
        return normalize_api_key(secret_file.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return ""


def resolve_beatapi_credentials(
    state_dir: Path,
    *,
    cli_api_key: str = "",
    cli_mcp_url: str = "",
    raw_cfg: dict | None = None,
    app_env_path: Path | None = None,
) -> tuple[str, str]:
    del cli_mcp_url
    raw_cfg = raw_cfg if isinstance(raw_cfg, dict) else {}
    target_app_env = app_env_path if app_env_path is not None else resolve_app_env_path()
    app_env = read_env_map(target_app_env)
    state_env = read_env_map(state_dir / ".env")

    cfg_env_items: dict[str, str] = {}
    raw_items = raw_cfg.get("api_keys")
    if isinstance(raw_items, list):
        for item in raw_items:
            if isinstance(item, dict) and item.get("name"):
                cfg_env_items[str(item["name"]).strip()] = str(item.get("value") or "").strip()

    key_candidates = [
        cli_api_key,
        str(raw_cfg.get("token_codex_api_key") or ""),
        str(raw_cfg.get("beatapi_api_key") or ""),
        cfg_env_items.get(API_KEY_ENV, ""),
        app_env.get(API_KEY_ENV, ""),
        state_env.get(API_KEY_ENV, ""),
        os.environ.get(API_KEY_ENV, ""),
        read_member_codex_key(state_dir),
    ]
    resolved_key = ""
    for cand in key_candidates:
        cleaned = normalize_api_key(cand)
        if cleaned:
            resolved_key = cleaned
            break
    return resolved_key, API_BASE


def sync_beatapi_env_files(
    state_dir: Path,
    api_key: str,
    mcp_url: str = API_BASE,
    *,
    app_env_path: Path | None = None,
) -> None:
    del mcp_url
    clean_key = normalize_api_key(api_key)
    state_dotenv = state_dir / ".env"
    target_app_env = app_env_path if app_env_path is not None else resolve_app_env_path()
    remove_legacy = {LEGACY_API_KEY_ENV, LEGACY_MCP_URL_ENV}
    if clean_key:
        upsert_env_vars(state_dotenv, {API_KEY_ENV: clean_key}, remove_keys=remove_legacy)
        upsert_env_vars(target_app_env, {API_KEY_ENV: clean_key}, remove_keys=remove_legacy)
        return
    for env_path in (state_dotenv, target_app_env):
        if not env_path.is_file():
            continue
        cur = read_env_map(env_path)
        drop = {key for key in remove_legacy if key in cur}
        if API_KEY_ENV in cur and not cur[API_KEY_ENV].strip():
            drop.add(API_KEY_ENV)
        if drop:
            upsert_env_vars(env_path, {}, remove_keys=drop)


def _remove_tree(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)


def install_runtime(state_dir: Path, workspace: Path | None = None) -> None:
    source_scripts = module_root() / "scripts"
    source_agents = module_root() / "AGENTS.md"
    if not (source_scripts / "muse_video_client.py").is_file() or not source_agents.is_file():
        raise RuntimeError("Thiếu bộ chạy Muse Video AI cho Token Codex.")

    targets = [state_dir / "workspace-beatapi-video", state_dir / "workspace"]
    if workspace:
        targets.append(workspace)
    seen: set[Path] = set()
    for target_ws in targets:
        resolved = target_ws.expanduser().resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        resolved.mkdir(parents=True, exist_ok=True)
        _remove_tree(resolved / "skills" / APP_ID)
        script_dir = resolved / "scripts"
        script_dir.mkdir(parents=True, exist_ok=True)
        for name in ("muse_video_client.py", "muse_video_policy.py"):
            shutil.copy2(source_scripts / name, script_dir / name)
        agents_path = resolved / "AGENTS.md"
        block = source_agents.read_text(encoding="utf-8").strip() + "\n"
        existing = agents_path.read_text(encoding="utf-8") if agents_path.is_file() else ""
        marker_start = "<!-- emtroly-muse-video:start -->"
        marker_end = "<!-- emtroly-muse-video:end -->"
        wrapped = f"{marker_start}\n{block}{marker_end}\n"
        if marker_start in existing and marker_end in existing:
            before, rest = existing.split(marker_start, 1)
            _, after = rest.split(marker_end, 1)
            text = before.rstrip() + "\n\n" + wrapped + after.lstrip()
        else:
            text = (existing.rstrip() + "\n\n" + wrapped) if existing.strip() else wrapped
        atomic_write_text(agents_path, text)

    _remove_tree(state_dir / "workspace" / "skills" / APP_ID)


def copy_skill(state_dir: Path, workspace: Path | None = None) -> None:
    install_runtime(state_dir, workspace)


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
        "Muse Video AI yêu cầu Bot Telegram riêng. "
        "Hãy nhập Telegram Bot Token riêng trong cửa sổ cấu hình hoặc truyền --bot-token."
    )


def patch_private_account(config: dict, account_id: str, mode: str, result: dict | None = None) -> None:
    if mode != "separate_bot":
        return
    telegram = ((config.get("channels") or {}).get("telegram") or {})
    accounts = telegram.get("accounts") if isinstance(telegram, dict) else None
    account = accounts.get(account_id) if isinstance(accounts, dict) else None
    if not isinstance(account, dict):
        return
    # Private to owner by default so inherited primary EmTroLy groups never spend Video Credit unexpectedly.
    res = result if isinstance(result, dict) else {}
    has_explicit_custom_groups = (res.get("inherit_emtroly_ids") is False) and bool(res.get("group_ids"))
    if not has_explicit_custom_groups:
        account["groupPolicy"] = "allowlist"
        account["groupAllowFrom"] = []
        account["groups"] = {}


def configure_mcp(
    config_path: Path,
    mode: str,
    result: dict,
    *,
    api_key: str = "",
    mcp_url: str = API_BASE,
    app_env_path: Path | None = None,
) -> Path:
    del mcp_url
    original = json.loads(config_path.read_text(encoding="utf-8-sig"))
    if not isinstance(original, dict):
        raise RuntimeError("openclaw.json phải là JSON object.")
    clean_key = normalize_api_key(api_key)
    sync_beatapi_env_files(config_path.parent, clean_key, API_BASE, app_env_path=app_env_path)

    config = copy.deepcopy(original)
    mcp = config.get("mcp")
    if isinstance(mcp, dict):
        servers = mcp.get("servers")
        if isinstance(servers, dict):
            servers.pop(MCP_NAME, None)
    if mode:
        patch_private_account(config, str(result.get("account_id") or ACCOUNT_ID), mode, result)

    backup = config_path.with_name(f"openclaw.json.bak-muse-video-{time.strftime('%Y%m%d-%H%M%S')}")
    shutil.copy2(config_path, backup)
    atomic_write_json(config_path, config)
    return backup


def write_state(
    state_dir: Path,
    result: dict,
    mcp_backup: Path,
    *,
    has_api_key: bool,
    mcp_url: str = API_BASE,
) -> Path:
    marker = state_dir / "module-state" / f"{APP_ID}.json"
    existing: dict = {}
    if marker.is_file():
        try:
            loaded = json.loads(marker.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                existing = loaded
        except (OSError, ValueError):
            existing = {}

    prev_tg = existing.get("telegram") if isinstance(existing.get("telegram"), dict) else {}
    has_explicit_groups = (result.get("inherit_emtroly_ids") is False) and bool(result.get("group_ids"))
    effective_groups = list(result.get("group_ids") or []) if has_explicit_groups else []

    payload = {
        "id": APP_ID,
        "version": "1.0.0",
        "tier": "optional",
        "status": "installed",
        "installed_at": int(existing.get("installed_at") or time.time()),
        "updated_at": int(time.time()),
        "platform": sys.platform,
        "api": {
            "base_url": API_BASE,
            "auth": "bearer-env",
            "api_key_env": API_KEY_ENV,
            "default_capability": DEFAULT_CAPABILITY,
            "enabled": bool(has_api_key),
            "authorization": "api_key_configured" if has_api_key else "pending_api_key",
        },
        "telegram": {
            "account_id": result.get("account_id") or prev_tg.get("account_id") or ACCOUNT_ID,
            "agent_id": AGENT_ID,
            "mode": result.get("mode") or prev_tg.get("mode") or "separate_bot",
            "owner_ids": list(result.get("owner_ids") or prev_tg.get("owner_ids") or []),
            "group_ids": effective_groups,
        },
        "config_backup": str(mcp_backup),
    }
    atomic_write_json(marker, payload)
    return marker


def restart_gateway(state_dir: Path) -> None:
    no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if os.name == "nt":
        inst_ps1 = state_dir / "openclaw-instance.ps1"
        ps_exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        if inst_ps1.is_file() and ps_exe.is_file():
            try:
                subprocess.run(
                    [
                        str(ps_exe),
                        "-NoLogo",
                        "-NoProfile",
                        "-NonInteractive",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-WindowStyle",
                        "Hidden",
                        "-File",
                        str(inst_ps1),
                        "mcp",
                        "reload",
                    ],
                    cwd=str(state_dir),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=30,
                    creationflags=no_win,
                    check=False,
                )
                subprocess.run(
                    [
                        str(ps_exe),
                        "-NoLogo",
                        "-NoProfile",
                        "-NonInteractive",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-WindowStyle",
                        "Hidden",
                        "-File",
                        str(inst_ps1),
                        "gateway",
                        "restart",
                    ],
                    cwd=str(state_dir),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=90,
                    creationflags=no_win,
                    check=False,
                )
                return
            except (OSError, subprocess.SubprocessError):
                pass

    command = os.environ.get("OPENCLAW_CLI_ENTRY", "").strip()
    if not command:
        command = shutil.which("openclaw") or shutil.which("openclaw.cmd") or str(Path.home() / ".local/bin/openclaw")
    if not command or (os.path.sep in command and not Path(command).is_file()):
        print("[Lưu ý] Không tìm thấy OpenClaw CLI để reload Gateway. Cấu hình vẫn đã được lưu.")
        return
    env = dict(os.environ)
    env["OPENCLAW_STATE_DIR"] = str(state_dir)
    env["OPENCLAW_CONFIG_PATH"] = str(state_dir / "openclaw.json")
    try:
        subprocess.run(
            [command, "mcp", "reload"],
            cwd=str(state_dir),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=25,
            creationflags=no_win,
            check=False,
        )
        subprocess.run(
            [command, "gateway", "restart"],
            cwd=str(state_dir),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=60,
            creationflags=no_win,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        print("[Lưu ý] Gateway chưa được reload tự động. Hãy khởi động lại Gateway để nhận cấu hình MCP mới.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Install Muse Video AI through the Token Codex video API")
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--update", action="store_true")
    parser.add_argument("--configure-only", action="store_true")
    parser.add_argument("--sync-env-only", action="store_true")
    parser.add_argument("--telegram-config", default="")
    parser.add_argument("--telegram-mode", default="separate_bot")
    parser.add_argument("--bot-token", default="")
    parser.add_argument("--owner-ids", default="")
    parser.add_argument("--group-ids", default="")
    parser.add_argument("--api-key", "--beatapi-api-key", dest="api_key", default="")
    parser.add_argument("--mcp-url", default="")
    args = parser.parse_args()

    config_path = resolve_config_path()
    if config_path is None:
        if args.sync_env_only:
            return 0
        raise RuntimeError(
            "Không tìm thấy openclaw.json. Hãy cài Em Trợ Lý/OpenClaw trước khi cài Muse Video AI."
        )
    state_dir = config_path.parent
    raw_cfg = extract_raw_telegram_config(args.telegram_config)
    api_key, mcp_url = resolve_beatapi_credentials(
        state_dir,
        cli_api_key=args.api_key,
        cli_mcp_url=args.mcp_url,
        raw_cfg=raw_cfg,
    )

    if args.sync_env_only:
        marker_file = state_dir / "module-state" / f"{APP_ID}.json"
        if not marker_file.is_file():
            return 0
        mcp_backup = configure_mcp(config_path, "", {}, api_key=api_key, mcp_url=mcp_url)
        write_state(state_dir, {}, mcp_backup, has_api_key=bool(api_key), mcp_url=mcp_url)
        install_runtime(state_dir)
        restart_gateway(state_dir)
        return 0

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
    install_runtime(state_dir, Path(raw_workspace) if raw_workspace else None)
    mcp_backup = configure_mcp(
        config_path,
        str(result.get("mode") or ""),
        result,
        api_key=api_key,
        mcp_url=mcp_url,
    )
    marker = write_state(
        state_dir,
        result,
        mcp_backup,
        has_api_key=bool(api_key),
        mcp_url=mcp_url,
    )
    if result.get("active_bot_token"):
        vta.sync_telegram_menu_for_token(result["active_bot_token"])
    restart_gateway(state_dir)

    print(f"Muse Video AI đã cài tại {state_dir}")
    print(f"API: {API_BASE}")
    print(f"Model mặc định: {DEFAULT_CAPABILITY}")
    print(f"Telegram account: {result.get('account_id') or ACCOUNT_ID}")
    print(f"State: {marker}")
    if api_key:
        print("Trạng thái Token Codex API Key: Đã lưu an toàn trong .env.")
    else:
        print(
            "Trạng thái Token Codex API Key: Chưa có khóa. "
            "Hãy kích hoạt Em Trợ Lý hoặc dán TOKEN_CODEX_API_KEY vào mục Cấu hình."
        )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"Muse Video AI lỗi: {exc}", file=sys.stderr)
        raise SystemExit(1)
