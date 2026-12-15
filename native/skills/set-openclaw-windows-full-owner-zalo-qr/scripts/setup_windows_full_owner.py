#!/usr/bin/env python3
"""Thiết lập trọn gói OpenClaw trên Windows: Đa Chủ Sở Hữu (Telegram + Zalo) Full Control + Telegram Zalo QR Login + E2E Simulation."""

from __future__ import annotations

import argparse
import datetime
import json
import os
import pathlib
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

BASE_DIR = pathlib.Path(__file__).resolve().parent
SKILL_DIR = BASE_DIR.parent
PLUGIN_ASSET = SKILL_DIR / "assets" / "owner-zalo-qr-plugin.mjs"
PLUGIN_ID = "telegram-zalo-owner-login"

NON_OWNER_DENY = [
    "group:runtime",
    "group:fs",
    "group:memory",
    "group:ui",
    "group:automation",
    "group:messaging",
    "group:nodes",
    "group:agents",
    "group:plugins",
    "sessions_list",
    "sessions_history",
    "sessions_send",
    "sessions_spawn",
    "sessions_yield",
    "subagents",
    "skill_workshop",
]


def load_env_file(env_path: pathlib.Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        values[k.strip()] = v.strip().strip('"').strip("'")
    return values


def parse_owner_id_list(raw: str) -> list[str]:
    ids: list[str] = []
    for part in re.split(r"[,;\s]+", str(raw or "")):
        tok = part.strip()
        if not tok or tok == "Nhap_Gia_Tri_Cua_Ban":
            continue
        tok = re.sub(r"^(?:telegram|zalouser|zalo|tg|id):", "", tok, flags=re.I).strip()
        if not re.fullmatch(r"[1-9]\d{4,24}", tok):
            raise SystemExit(f"ID chủ sở hữu không hợp lệ (phải là dãy số dương): {part}")
        if tok not in ids:
            ids.append(tok)
    return ids


def resolve_openclaw_root(explicit_root: str | None) -> pathlib.Path:
    if explicit_root:
        candidate = pathlib.Path(os.path.expandvars(explicit_root)).expanduser().resolve()
        if (candidate / "openclaw.json").is_file():
            return candidate
        raise SystemExit(f"Không tìm thấy openclaw.json tại: {candidate}")
    home = pathlib.Path.home()
    for folder in ("openclaw", ".openclaw"):
        candidate = (home / folder).resolve()
        if (candidate / "openclaw.json").is_file():
            return candidate
    raise SystemExit("Không tự động tìm thấy thư mục OpenClaw (%USERPROFILE%\\openclaw hoặc .openclaw). Hãy truyền --openclaw-root.")


def resolve_runtime_binaries(root: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    inst_file = root / "installer-instance.json"
    if inst_file.is_file():
        inst = json.loads(inst_file.read_text(encoding="utf-8"))
        node_p = pathlib.Path(inst.get("node", ""))
        cli_p = pathlib.Path(inst.get("cli_entry", ""))
        if node_p.is_file() and cli_p.is_file():
            return node_p.resolve(), cli_p.resolve()
    node_which = shutil.which("node.exe") or shutil.which("node")
    if not node_which:
        raise SystemExit("Không tìm thấy node.exe trên hệ thống.")
    runtimes = sorted((root / "runtime").glob("*/node_modules/openclaw/openclaw.mjs"))
    if not runtimes:
        raise SystemExit(f"Không tìm thấy openclaw.mjs trong {root / 'runtime'}")
    return pathlib.Path(node_which).resolve(), runtimes[-1].resolve()


def build_oc_env(root: pathlib.Path, cli_entry: pathlib.Path) -> dict[str, str]:
    env = dict(os.environ)
    for k in ("OPENCLAW_HOME", "OPENCLAW_PROFILE", "OPENCLAW_GATEWAY_TOKEN", "OPENCLAW_GATEWAY_PASSWORD"):
        env.pop(k, None)
    env["HOME"] = str(pathlib.Path.home().resolve())
    env["OPENCLAW_ROOT"] = str(root)
    env["OPENCLAW_STATE_DIR"] = str(root)
    env["OPENCLAW_CONFIG_PATH"] = str(root / "openclaw.json")
    env["OPENCLAW_WORKSPACE_DIR"] = str(root / "workspace")
    env["OPENCLAW_CLI_ENTRY"] = str(cli_entry)
    return env


def run_oc(node: pathlib.Path, cli_entry: pathlib.Path, root: pathlib.Path, args: list[str], timeout: int = 180, check: bool = True) -> subprocess.CompletedProcess:
    res = subprocess.run(
        [str(node), str(cli_entry), *args],
        env=build_oc_env(root, cli_entry),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if check and res.returncode != 0:
        raise RuntimeError(f"Lệnh openclaw {' '.join(args)} thất bại (mã {res.returncode}).")
    return res


def verify_telegram_bot_and_owners(bot_token: str, owner_ids: list[str]) -> str:
    if not re.fullmatch(r"[1-9]\d{5,}:[A-Za-z0-9_-]{20,}", bot_token):
        raise SystemExit("TELEGRAM_BOT_TOKEN chưa hợp lệ hoặc còn đang để placeholder Nhap_API_Cua_Ban.")
    if not owner_ids:
        raise SystemExit("Cần ít nhất một TELEGRAM_OWNER_ID hợp lệ (có thể truyền nhiều ID cách nhau dấu phẩy).")
    try:
        with urllib.request.urlopen(f"https://api.telegram.org/bot{bot_token}/getMe", timeout=15) as r:
            me = json.loads(r.read().decode("utf-8"))
        username = me.get("result", {}).get("username", "unknown")
    except Exception as exc:
        raise SystemExit(f"Không xác thực được TELEGRAM_BOT_TOKEN qua getMe: {type(exc).__name__}") from exc

    # Kiểm tra chắc chắn ít nhất Owner đầu tiên đã mở chat riêng với Bot; các co-owner khác chỉ cảnh báo nếu chưa bấm /start
    primary_owner = owner_ids[0]
    try:
        with urllib.request.urlopen(f"https://api.telegram.org/bot{bot_token}/getChat?chat_id={primary_owner}", timeout=15) as r:
            chat = json.loads(r.read().decode("utf-8"))
            if not chat.get("ok"):
                raise SystemExit("Bot chưa truy cập được chat riêng của Owner chính. Hãy mở Bot bấm /start trước.")
    except urllib.error.HTTPError as exc:
        raise SystemExit(
            f"Telegram trả HTTP {exc.code} khi kiểm tra chat của Owner {primary_owner}. "
            "Chủ sở hữu cần mở Bot trên Telegram và bấm START (/start) trước."
        ) from exc
    return username


def update_sqlite_full_approvals(root: pathlib.Path, agent_id: str) -> None:
    db_path = root / "state" / "openclaw.sqlite"
    if not db_path.is_file():
        return
    with sqlite3.connect(str(db_path), timeout=10) as con:
        cols = {r[1] for r in con.execute("PRAGMA table_info(exec_approvals_config)").fetchall()}
        if not {"config_key", "raw_json"}.issubset(cols):
            return
        row = con.execute("SELECT raw_json FROM exec_approvals_config WHERE config_key = 'current'").fetchone()
        existing = json.loads(row[0]) if row and row[0] else {"version": 1}
        doc = {
            "version": 1,
            "defaults": {
                "security": "allowlist",
                "ask": "on-miss",
                "askFallback": "deny",
                "autoAllowSkills": False,
            },
            "agents": dict(existing.get("agents") or {}),
        }
        if isinstance(existing.get("socket"), dict):
            doc["socket"] = dict(existing["socket"])
        doc["agents"][agent_id] = {
            "security": "full",
            "ask": "off",
            "askFallback": "full",
            "autoAllowSkills": True,
            "allowlist": [],
        }
        raw_out = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
        con.execute(
            "UPDATE exec_approvals_config SET raw_json = ?, updated_at_ms = ? WHERE config_key = 'current'",
            (raw_out, int(time.time() * 1000)),
        )
        con.commit()


def upsert_block(content: str, start_marker: str, end_marker: str, body: str) -> str:
    full = f"{start_marker}\n{body.strip()}\n{end_marker}"
    if start_marker in content and end_marker in content:
        return re.sub(re.escape(start_marker) + r".*?" + re.escape(end_marker), lambda _: full, content, flags=re.S)
    return (content.rstrip() + "\n\n" if content.strip() else "") + full + "\n"


def restart_gateway_windows(root: pathlib.Path, node: pathlib.Path, cli_entry: pathlib.Path) -> None:
    inst_ps1 = root / "openclaw-instance.ps1"
    if inst_ps1.is_file():
        subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(inst_ps1), "gateway", "stop"],
            check=False,
        )
    time.sleep(2)
    ensure_vbs = root / "user-gateway-ensure.vbs"
    if ensure_vbs.is_file():
        subprocess.run(["wscript.exe", "//B", "//NoLogo", str(ensure_vbs)], check=True)
    elif inst_ps1.is_file():
        subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", str(inst_ps1), "gateway", "start"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    for _ in range(30):
        time.sleep(3)
        res = run_oc(node, cli_entry, root, ["gateway", "health", "--json"], timeout=20, check=False)
        if res.returncode == 0 and "{" in res.stdout:
            data = json.loads(res.stdout[res.stdout.find("{"):])
            if data.get("ok") and data.get("coreReady"):
                return


def apply_setup(
    root: pathlib.Path,
    node: pathlib.Path,
    cli_entry: pathlib.Path,
    bot_token: str,
    owner_ids: list[str],
    zalo_owner_ids: list[str],
    tg_account: str,
    zalo_account: str,
    agent_id: str,
    replace_owners: bool = False,
) -> None:
    cfg_path = root / "openclaw.json"
    existing_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    if not replace_owners:
        for item in existing_cfg.get("commands", {}).get("ownerAllowFrom", []):
            m_tg = re.fullmatch(r"(?:telegram:)?([1-9]\d*)", str(item))
            m_zu = re.fullmatch(r"zalouser:([1-9]\d*)", str(item))
            if m_tg and m_tg.group(1) not in owner_ids:
                owner_ids.append(m_tg.group(1))
            elif m_zu and m_zu.group(1) not in zalo_owner_ids:
                zalo_owner_ids.append(m_zu.group(1))

    if not bot_token and (root / "telegram.token").is_file():
        bot_token = (root / "telegram.token").read_text(encoding="utf-8").strip()

    bot_username = verify_telegram_bot_and_owners(bot_token, owner_ids)
    ver_out = run_oc(node, cli_entry, root, ["--version"]).stdout.strip()
    m = re.search(r"(\d{4}\.\d+\.\d+)", ver_out)
    oc_version = m.group(1) if m else "2026.12.12"

    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_dir = root / "backups" / f"full-owner-zalo-{ts}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    for rel in ("openclaw.json", "telegram.token", "workspace/AGENTS.md"):
        src = root / rel
        if src.is_file():
            dst = backup_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)

    inst_ps1 = root / "openclaw-instance.ps1"
    if inst_ps1.is_file():
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(inst_ps1), "gateway", "stop"], check=False)
        time.sleep(2)

    if (root / "state" / "openclaw.sqlite").is_file():
        with sqlite3.connect(f"file:{root / 'state' / 'openclaw.sqlite'}?mode=ro", uri=True) as s_con:
            with sqlite3.connect(backup_dir / "openclaw.sqlite") as b_con:
                s_con.backup(b_con)

    (root / "telegram.token").write_text(bot_token + "\n", encoding="utf-8")

    plist = run_oc(node, cli_entry, root, ["plugins", "list", "--json"], check=False)
    if '"zalouser"' not in plist.stdout:
        run_oc(
            node, cli_entry, root,
            ["plugins", "install", f"npm:@openclaw/zalouser@{oc_version}", "--pin", "--force", "--accept-capabilities", "--acknowledge-install-policy-warning"],
            timeout=300,
        )

    plugin_dir = root / "tools" / PLUGIN_ID
    plugin_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(PLUGIN_ASSET, plugin_dir / "index.mjs")
    (plugin_dir / "settings.json").write_text(json.dumps({
        "pluginId": PLUGIN_ID,
        "runtimeRoot": str(root),
        "runtimeHome": str(pathlib.Path.home().resolve()),
        "agentId": agent_id,
        "telegramAccount": tg_account,
        "zaloAccount": zalo_account,
        "cliCommand": str(node),
        "cliPrefix": [str(cli_entry)],
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (plugin_dir / "package.json").write_text(json.dumps({
        "name": PLUGIN_ID,
        "version": "1.3.1",
        "type": "module",
        "files": ["index.mjs", "settings.json", "openclaw.plugin.json"],
        "openclaw": {
            "extensions": ["./index.mjs"],
            "compat": {"pluginApi": f">=2026.9.9 <={oc_version}", "minGatewayVersion": "2026.9.9"},
        },
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (plugin_dir / "openclaw.plugin.json").write_text(json.dumps({
        "id": PLUGIN_ID,
        "name": "Telegram Owner Zalo QR Login",
        "description": "Tạo & gửi riêng mã QR Zalo và đồng bộ đủ 5 lớp toàn quyền cho mọi Chủ sở hữu Telegram & Zalo.",
        "categories": ["other"],
        "commandAliases": [
            {"name": "zaloqr", "kind": "runtime-slash"},
            {"name": "zalostatus", "kind": "runtime-slash"},
            {"name": "zalopair", "kind": "runtime-slash"},
            {"name": "addowner", "kind": "runtime-slash"},
        ],
        "activation": {"onStartup": True},
        "contracts": {"tools": ["telegram_zalo_login_qr", "emtroly_owner_grant"]},
        "configSchema": {"type": "object", "additionalProperties": False, "properties": {}},
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    cfg = existing_cfg
    cfg.setdefault("commands", {})["ownerAllowFrom"] = (
        [f"telegram:{oid}" for oid in owner_ids]
        + [f"zalouser:{zid}" for zid in zalo_owner_ids]
    )

    tools = cfg.setdefault("tools", {})
    tools["profile"] = "full"
    tools.setdefault("fs", {})["workspaceOnly"] = False
    tools["exec"] = {"host": "gateway", "mode": "full", "strictInlineEval": False}
    elev_allow: dict[str, list[str]] = {"telegram": list(owner_ids)}
    if zalo_owner_ids:
        elev_allow["zalouser"] = list(zalo_owner_ids)
    tools["elevated"] = {"enabled": True, "allowFrom": elev_allow}

    channels = cfg.setdefault("channels", {})
    tg = channels.setdefault("telegram", {})
    tg.update({
        "enabled": True,
        "defaultAccount": tg_account,
        "dmPolicy": "allowlist",
        "allowFrom": list(owner_ids),
        "groupPolicy": "allowlist",
        "groupAllowFrom": list(owner_ids),
        "mediaMaxMb": 50,
        "execApprovals": {"enabled": "auto", "approvers": list(owner_ids), "target": "dm"},
    })
    tg_acc = tg.setdefault("accounts", {}).setdefault(tg_account, {})
    tg_acc.update({
        "enabled": True,
        "tokenFile": str(root / "telegram.token"),
        "dmPolicy": "allowlist",
        "allowFrom": list(owner_ids),
        "groupPolicy": "allowlist",
        "groupAllowFrom": list(owner_ids),
        "mediaMaxMb": 50,
        "execApprovals": {"enabled": "auto", "approvers": list(owner_ids), "target": "dm"},
    })

    default_zalo_groups = {"*": {"enabled": True, "requireMention": True}}
    zu = channels.setdefault("zalouser", {})
    existing_zu_groups = dict(zu.get("groups") or {})
    existing_zu_groups["*"] = {"enabled": True, "requireMention": True}
    zu_acc_prev = (zu.get("accounts") or {}).get(zalo_account) or {}
    existing_acc_groups = dict(zu_acc_prev.get("groups") or default_zalo_groups)
    existing_acc_groups["*"] = {"enabled": True, "requireMention": True}
    zu_acc_cfg: dict = {
        "enabled": True,
        "dmPolicy": "pairing",
        "groupPolicy": "open",
        "groups": existing_acc_groups,
    }
    if zalo_owner_ids:
        zu_acc_cfg["allowFrom"] = list(zalo_owner_ids)
    zu.update({
        "enabled": True,
        "dmPolicy": "pairing",
        "groupPolicy": "open",
        "groups": existing_zu_groups,
        **({"allowFrom": list(zalo_owner_ids)} if zalo_owner_ids else {}),
        "accounts": {zalo_account: zu_acc_cfg},
    })

    cfg["bindings"] = [
        {"agentId": agent_id, "match": {"channel": "telegram", "accountId": tg_account}},
        {"agentId": agent_id, "match": {"channel": "zalouser", "accountId": zalo_account}},
    ]

    workspace = root / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    cfg.setdefault("agents", {}).setdefault("defaults", {})["workspace"] = str(workspace)
    main_entry = cfg["agents"].setdefault("entries", {}).setdefault(agent_id, {})
    main_entry["workspace"] = str(workspace)
    main_tools = main_entry.setdefault("tools", {})
    main_tools["profile"] = "full"
    main_tools["exec"] = {"host": "gateway", "mode": "full", "strictInlineEval": False}
    sender_map: dict = {"*": {"deny": NON_OWNER_DENY}}
    for oid in owner_ids:
        sender_map[f"id:{oid}"] = {}
        sender_map[f"channel:telegram:{oid}"] = {}
    for zid in zalo_owner_ids:
        sender_map[f"id:{zid}"] = {}
        sender_map[f"channel:zalouser:{zid}"] = {}
    main_tools["toolsBySender"] = sender_map

    tg_targets = [{"channel": "telegram", "to": oid, "accountId": tg_account} for oid in owner_ids]
    cfg["approvals"] = {
        "exec": {"enabled": True, "mode": "targets", "agentFilter": [agent_id], "targets": list(tg_targets)},
        "plugin": {"enabled": True, "mode": "targets", "agentFilter": [agent_id], "targets": list(tg_targets)},
    }

    plugins = cfg.setdefault("plugins", {})
    load_paths = plugins.setdefault("load", {}).setdefault("paths", [])
    if plugin_dir.as_posix() not in load_paths and str(plugin_dir) not in load_paths:
        load_paths.append(plugin_dir.as_posix())
    entries = plugins.setdefault("entries", {})
    entries["zalouser"] = {"enabled": True}
    entries[PLUGIN_ID] = {"enabled": True}

    cfg_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    update_sqlite_full_approvals(root, agent_id)

    rt_skill = workspace / "skills" / PLUGIN_ID / "SKILL.md"
    rt_skill.parent.mkdir(parents=True, exist_ok=True)
    rt_skill.write_text(
        "---\nname: telegram-zalo-owner-login\n"
        "description: Tạo và gửi mã QR đăng nhập Zalo cá nhân cho mọi Telegram Owner, và đồng bộ đủ 5 lớp toàn quyền cho Owner/Co-owner Telegram & Zalo.\n---\n\n"
        "1. Khi bất kỳ Telegram Owner / Co-owner nào yêu cầu kết nối/đăng nhập Zalo cá nhân trong chat riêng (DM), gọi ngay công cụ `telegram_zalo_login_qr` với `confirm: true` (hoặc dùng `/zaloqr`). Không dùng `exec` chạy `channels login`.\n"
        "2. Kênh Zalo Personal mặc định dùng `dmPolicy: \"pairing\"` (chat riêng với Zalo bot cần xác thực ID / duyệt mã pairing qua `/zalopair <MÃ>` hoặc `openclaw pairing approve --notify zalouser <MÃ>`) và `groupPolicy: \"open\"` với `groups[\"*\"].requireMention = true` (bất kỳ group nào ai tag tên bot thì bot trả lời).\n"
        "3. Khi Chủ sở hữu trên Telegram DM hoặc Zalo DM yêu cầu thêm/bổ sung ID Chủ sở hữu / Đồng sở hữu mới (Telegram hoặc Zalo), gọi ngay công cụ `emtroly_owner_grant` (hoặc `/addowner <ID>` / `/addowner zalo:<ID>`) để tự động cấp đủ 5 lớp quyền.\n",
        encoding="utf-8",
    )

    agents_md_p = workspace / "AGENTS.md"
    agents_md = agents_md_p.read_text(encoding="utf-8") if agents_md_p.is_file() else ""
    agents_md = upsert_block(
        agents_md,
        "<!-- telegram-zalo-owner-login:start -->",
        "<!-- telegram-zalo-owner-login:end -->",
        "## Telegram Zalo Owner QR Login & Cross-Channel Full Owner Access\n\n"
        "Mọi Chủ sở hữu / Đồng sở hữu đã xác minh (cả Telegram và Zalo Personal) đều có toàn quyền 5 lớp (`ownerAllowFrom`, `allowFrom`, `toolsBySender`, `elevated`, `approvals`). "
        "Kênh Zalo Personal (`zalouser`) vận hành theo chính sách: chat riêng (DM) đặt `dmPolicy: \"pairing\"` (người nhắn riêng cần xác thực ID qua mã pairing `/zalopair <MÃ>` hoặc `openclaw pairing approve --notify zalouser <MÃ>`), còn nhóm đặt `groupPolicy: \"open\"` kèm `groups[\"*\"].requireMention = true` (mở mọi group, ai tag tên thì trả lời). "
        "Khi bất kỳ Telegram Owner nào trong chat riêng (DM) yêu cầu tạo mã QR đăng nhập Zalo cá nhân (`zalouser`), bắt buộc gọi công cụ `telegram_zalo_login_qr` với `confirm: true` (hoặc `/zaloqr`). "
        "Khi Chủ sở hữu trên Telegram DM hoặc Zalo DM yêu cầu thêm/bổ sung ID Chủ sở hữu hoặc Đồng sở hữu mới (Telegram hoặc Zalo), gọi ngay công cụ `emtroly_owner_grant` (hoặc `/addowner <ID>` / `/addowner zalo:<ID>`) để đồng bộ đủ 5 lớp quyền — không sửa lẻ `allowFrom`. "
        "Không gọi `channels login` qua `exec` và không bảo người dùng tự mở dashboard.",
    )
    agents_md_p.write_text(agents_md, encoding="utf-8")

    run_oc(node, cli_entry, root, ["config", "validate", "--json"])
    restart_gateway_windows(root, node, cli_entry)
    print(f"APPLY_OK: Bot=@{bot_username} | TelegramOwners={','.join(owner_ids)} | ZaloOwners={','.join(zalo_owner_ids) or 'auto-on-qr'} | Backup={backup_dir}")


def check_setup(root: pathlib.Path, node: pathlib.Path, cli_entry: pathlib.Path, tg_account: str) -> None:
    val = run_oc(node, cli_entry, root, ["config", "validate", "--json"]).stdout
    if '"valid":true' not in val.replace(" ", ""):
        raise SystemExit("Config validate chưa hợp lệ.")
    insp = run_oc(node, cli_entry, root, ["plugins", "inspect", PLUGIN_ID, "--runtime", "--json"]).stdout
    if '"telegram_zalo_login_qr"' not in insp or '"emtroly_owner_grant"' not in insp or '"status": "loaded"' not in insp:
        raise SystemExit("Plugin telegram-zalo-owner-login chưa ở trạng thái loaded đầy đủ công cụ.")
    probe = run_oc(node, cli_entry, root, ["channels", "status", "--probe"]).stdout
    if f"Telegram {tg_account}: enabled, configured, running, connected" not in probe:
        raise SystemExit("Kênh Telegram chưa connected.")
    print("CHECK_OK: Config hợp lệ, Telegram connected, Full Exec active, Plugin QR + Multi-Owner Grant loaded.")


def run_simulation(root: pathlib.Path, node: pathlib.Path, cli_entry: pathlib.Path, owner_id: str, tg_account: str, agent_id: str) -> None:
    print("[SIM] 1/3 Gỡ sạch kết nối Zalo User cũ trước khi test...")
    run_oc(node, cli_entry, root, ["gateway", "call", "channels.logout", "--params", '{"channel":"zalouser","accountId":"default"}', "--json"], timeout=30, check=False)
    for target in (
        root / "credentials" / "zalouser",
        root / "state" / "emtroly-zalo-status.json",
        root / "state" / "last-zalo-qr-verification.json",
        root / "locks" / "telegram-zalo-owner-login",
        root / "tmp" / "telegram-zalo-login",
        pathlib.Path(tempfile.gettempdir()) / "openclaw",
    ):
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
        elif target.is_file():
            target.unlink(missing_ok=True)

    print("[SIM] 2/3 Mô phỏng Telegram Owner điều khiển máy tính (PowerShell không hỏi duyệt)...")
    sim1 = run_oc(node, cli_entry, root, [
        "agent", "--agent", agent_id,
        "--session-key", f"agent:{agent_id}:telegram:{tg_account}:direct:{owner_id}:sim-pc-{int(time.time())}",
        "--channel", "telegram", "--to", owner_id,
        "--reply-channel", "telegram", "--reply-account", tg_account, "--reply-to", owner_id,
        "--message", "Chạy PowerShell lấy tên máy ($env:COMPUTERNAME) và dung lượng trống ổ C: theo GB, trả lời ngắn gọn.",
        "--json",
    ], timeout=150)
    if '"exec"' not in sim1.stdout:
        raise SystemExit("Mô phỏng Full Exec chưa gọi công cụ exec thành công.")
    print("  -> PASS Full PC Control!")

    print("[SIM] 3/3 Mô phỏng Telegram Owner yêu cầu tạo & gửi mã QR Zalo User...")
    run_oc(node, cli_entry, root, [
        "agent", "--agent", agent_id,
        "--session-key", f"agent:{agent_id}:telegram:{tg_account}:direct:{owner_id}:sim-qr-{int(time.time())}",
        "--channel", "telegram", "--to", owner_id,
        "--reply-channel", "telegram", "--reply-account", tg_account, "--reply-to", owner_id,
        "--message", "Tạo mã QR đăng nhập Zalo cá nhân (zalouser) và gửi qua Telegram cho anh ngay nhé.",
        "--json",
    ], timeout=240)
    verify_path = root / "state" / "last-zalo-qr-verification.json"
    if not verify_path.is_file():
        raise SystemExit("Không tìm thấy biên nhận xác thực QR (last-zalo-qr-verification.json).")
    receipt = json.loads(verify_path.read_text(encoding="utf-8"))
    verify_path.unlink(missing_ok=True)
    shutil.rmtree(root / "tmp" / "telegram-zalo-login", ignore_errors=True)
    if not (receipt.get("validPngHeader") and receipt.get("qrDeliveredToTelegram") and receipt.get("telegramMessageId")):
        raise SystemExit(f"Kiểm tra QR chưa đạt: {receipt}")
    print(f"  -> PASS Zalo QR Delivery! Kích thước={receipt['width']}x{receipt['height']} ({receipt['pngBytes']} bytes) | Telegram messageId={receipt['telegramMessageId']}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Thiết lập Đa Chủ Sở Hữu (Telegram + Zalo) & Zalo QR cho OpenClaw trên Windows.")
    parser.add_argument("--env-file", default=str(SKILL_DIR / ".env"))
    parser.add_argument("--openclaw-root")
    parser.add_argument("--bot-token")
    parser.add_argument("--owner-id", help="Một hoặc nhiều Telegram Owner ID (cách nhau dấu phẩy).")
    parser.add_argument("--zalo-owner-id", default="", help="Một hoặc nhiều Zalo Personal Owner ID (cách nhau dấu phẩy).")
    parser.add_argument("--replace-owners", action="store_true", help="Ghi đè danh sách Owner thay vì giữ lại các Owner đã cấu hình.")
    parser.add_argument("--telegram-account")
    parser.add_argument("--zalo-account")
    parser.add_argument("--agent")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--simulate", action="store_true")
    args = parser.parse_args()

    env_vals = load_env_file(pathlib.Path(args.env_file))
    root = resolve_openclaw_root(args.openclaw_root or env_vals.get("OPENCLAW_ROOT") or None)
    node, cli_entry = resolve_runtime_binaries(root)
    bot_token = args.bot_token or env_vals.get("TELEGRAM_BOT_TOKEN") or ""
    owner_raw = args.owner_id or env_vals.get("TELEGRAM_OWNER_ID") or ""
    zalo_owner_raw = args.zalo_owner_id or env_vals.get("ZALO_OWNER_ID") or ""
    owner_ids = parse_owner_id_list(owner_raw)
    zalo_owner_ids = parse_owner_id_list(zalo_owner_raw)
    tg_account = args.telegram_account or env_vals.get("TELEGRAM_ACCOUNT_ID") or "emtroly"
    zalo_account = args.zalo_account or env_vals.get("ZALO_ACCOUNT_ID") or "default"
    agent_id = args.agent or env_vals.get("OPENCLAW_AGENT_ID") or "main"

    if args.dry_run:
        if bot_token and bot_token != "Nhap_API_Cua_Ban" and owner_ids:
            bot_user = verify_telegram_bot_and_owners(bot_token, owner_ids)
            print(f"DRY_RUN_OK: root={root} | node={node} | bot=@{bot_user} | owners={','.join(owner_ids)} | tg_account={tg_account} | agent={agent_id}")
        else:
            print(f"DRY_RUN_STRUCTURE_OK: root={root} | node={node} | (Chưa truyền token/owner thật)")
        return 0
    if args.apply:
        apply_setup(root, node, cli_entry, bot_token, owner_ids, zalo_owner_ids, tg_account, zalo_account, agent_id, replace_owners=args.replace_owners)
        return 0
    if args.check:
        check_setup(root, node, cli_entry, tg_account)
        return 0
    if args.simulate:
        sim_owner = owner_ids[0] if owner_ids else ""
        if not sim_owner:
            cfg = json.loads((root / "openclaw.json").read_text(encoding="utf-8"))
            for item in cfg.get("commands", {}).get("ownerAllowFrom", []):
                m = re.fullmatch(r"(?:telegram:)?([1-9]\d*)", str(item))
                if m:
                    sim_owner = m.group(1)
                    break
        run_simulation(root, node, cli_entry, sim_owner, tg_account, agent_id)
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
