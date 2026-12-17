#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Install and configure Chăm Sóc Fanpage AI runtime, skills, and Windows Scheduled Task."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
import webbrowser


for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass


MODULE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = Path(__file__).resolve().parents[3]
if str(MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(MODULE_DIR))

from app import APP_ID, APP_VERSION  # noqa: E402
from app.config import (  # noqa: E402
    AppConfig,
    ensure_initialized_env,
    get_app_root,
    resolve_openclaw_roots,
    resolve_runtime_python,
    restrict_private_path,
)
from app.database import FanpageDatabase  # noqa: E402
from app.knowledge import ensure_default_knowledge  # noqa: E402


DEFAULT_SKILLS = [
    "fanpage-auto-reply-windows",
    "core-social-messaging",
    "facebook-messenger-human-pause",
    "messenger-customer-history-archive",
]


def _load_shared_telegram_access():
    mod_name = "_emtroly_video_telegram_access"
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    cand = REPO_ROOT / "modules" / "video_telegram_access.py"
    if cand.is_file():
        spec = importlib.util.spec_from_file_location(mod_name, str(cand))
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = mod
            spec.loader.exec_module(mod)
            return mod
    return None


def resolve_skills_source(oc_root: Path) -> Path | None:
    for cand in (
        REPO_ROOT / "native" / "skills",
        MODULE_DIR / "skills",
        oc_root / "module-catalog" / "skills",
    ):
        if cand.is_dir():
            return cand
    return None


def _load_internal_excluded_skills(oc_root: Path) -> set[str]:
    for pack_path in (
        REPO_ROOT / "profiles" / "customer-skill-packs.json",
        oc_root / "module-catalog" / "profiles" / "customer-skill-packs.json",
        oc_root / "profiles" / "customer-skill-packs.json",
    ):
        if pack_path.is_file():
            try:
                doc = json.loads(pack_path.read_text(encoding="utf-8-sig"))
                return {str(x).strip() for x in (doc.get("internal_exclude") or []) if str(x).strip()}
            except (OSError, ValueError):
                pass
    return set()


def resolve_skill_names(oc_root: Path) -> list[str]:
    excluded = _load_internal_excluded_skills(oc_root)
    for map_path in (
        REPO_ROOT / "native" / "module-skills.json",
        oc_root / "module-catalog" / "module-skills.json",
    ):
        if map_path.is_file():
            try:
                data = json.loads(map_path.read_text(encoding="utf-8"))
                names = [
                    str(s).strip()
                    for s in (data.get("facebook-fanpage-auto-reply") or [])
                    if str(s).strip() and str(s).strip() not in excluded
                ]
                if names:
                    return names
            except (OSError, ValueError):
                pass
    return [s for s in DEFAULT_SKILLS if s not in excluded]


def copy_runtime_tree(target: Path) -> dict[str, Path]:
    target.mkdir(parents=True, exist_ok=True)
    app_src = MODULE_DIR / "app"
    app_dst = target / "app"
    if app_dst.exists():
        shutil.rmtree(app_dst, ignore_errors=True)
    shutil.copytree(app_src, app_dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

    plugin_src = MODULE_DIR / "openclaw-plugin"
    plugin_dst = target / "openclaw-plugin"
    if plugin_src.is_dir():
        if plugin_dst.exists():
            shutil.rmtree(plugin_dst, ignore_errors=True)
        shutil.copytree(plugin_src, plugin_dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

    inst_dst = target / "installer"
    inst_dst.mkdir(parents=True, exist_ok=True)
    shutil.copy2(MODULE_DIR / "installer" / "connect_fanpage.py", inst_dst / "connect_fanpage.py")
    for oauth_src in (
        MODULE_DIR / "installer" / "app_oauth_config.json",
        REPO_ROOT / "modules" / "video-factory-member" / "installer" / "app_oauth_config.json",
    ):
        if oauth_src.is_file():
            oauth_dst = inst_dst / "app_oauth_config.json"
            shutil.copy2(oauth_src, oauth_dst)
            restrict_private_path(oauth_dst)
            break

    copied_files: dict[str, Path] = {"app_dir": app_dst, "connector": inst_dst / "connect_fanpage.py"}
    if plugin_dst.is_dir():
        copied_files["openclaw_plugin"] = plugin_dst
    for fname in (
        "launch-fanpage-connector.ps1",
        "launch-dashboard.ps1",
        "manage.ps1",
        "setup_and_start.ps1",
        "README.md",
    ):
        src = MODULE_DIR / fname
        if src.is_file():
            dst = target / fname
            shutil.copy2(src, dst)
            copied_files[fname] = dst
    return copied_files


def register_windows_task(target: Path) -> bool:
    if os.name != "nt" or os.environ.get("EMTROLY_SKIP_TASK_REGISTER", "").strip() == "1":
        return False
    setup_ps1 = target / "setup_and_start.ps1"
    if not setup_ps1.is_file():
        return False
    ps_exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    if not ps_exe.is_file():
        return False
    try:
        res = subprocess.run(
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
                str(setup_ps1),
            ],
            cwd=str(target),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=45,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def sync_instance_skills(oc_root: Path, target: Path, env_file: Path) -> list[str]:
    vta = _load_shared_telegram_access()
    skill_names = resolve_skill_names(oc_root)
    src_primary = resolve_skills_source(oc_root)
    src_fallback = MODULE_DIR / "skills"

    ws_skills = oc_root / "workspace" / "skills"
    ws_skills.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    for name in skill_names:
        src = None
        for root_cand in (src_primary, src_fallback):
            if root_cand and (root_cand / name / "SKILL.md").is_file():
                src = root_cand / name
                break
        if src is None:
            continue
        dst = ws_skills / name
        if dst.exists():
            shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        copied.append(name)

    state_dir = oc_root / "module-state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "facebook-fanpage-auto-reply.json").write_text(
        json.dumps(
            {
                "id": "facebook-fanpage-auto-reply",
                "catalog_id": APP_ID,
                "version": APP_VERSION,
                "tier": "optional",
                "status": "installed",
                "installed_at": datetime.now(timezone.utc).isoformat(),
                "platform": sys.platform,
                "skills": copied,
                "app_root": str(target),
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    marker_block = (
        "\n<!-- emtroly-fanpage-auto-reply:start -->\n"
        "## Chăm Sóc Fanpage AI (Bình luận, Inbox Messenger, Hút Tri Thức Website & Đồng Bộ Google Docs)\n"
        "- Lệnh tắt nhanh trên Telegram/Zalo: `/fanpage`, `/fanpagedoc`, `/fanpageweb`, `/cskh` → ưu tiên đọc `skills/fanpage-auto-reply-windows/SKILL.md`.\n"
        f"- **Kho tri thức lưu trực tiếp trong OpenClaw Workspace (tách riêng từng Fanpage)**: `{(oc_root / 'workspace' / 'fanpage-knowledge').as_posix()}/<page_id>/`.\n"
        f"- **QUY TẮC BẮT BUỘC KHI NGƯỜI DÙNG GỬI TRI THỨC / FILE / LINK WEBSITE / LINK GOOGLE DOCS**: Không bao giờ chỉ đáp 'Đã nhớ' bằng miệng trong chat! Bắt buộc chạy lệnh CLI tại `{target.as_posix()}` (`python -X utf8 -m app.cli crawl-web --url ...`, `sync-doc --url ...`, `import-file --path ...`, `add-knowledge ...`, hoặc `set-role --role ...`) để **ghi vật lý tệp vào `workspace/fanpage-knowledge/<page_id>/`** và trả lời kèm đường dẫn tệp đã lưu trong `workspace`!\n"
        f"- Tệp cấu hình `.env`: `{env_file.as_posix()}` (chỉ cần 1 mã `META_ACCESS_TOKEN` duy nhất — tự nâng cấp sang Page Token & tự kế thừa khóa AI Codex/Em Trợ Lý).\n"
        "- Cơ chế an toàn: mặc định `DRY_RUN=true` và `PAUSED=true`; tự tạm dừng bot 60 phút khi nhân viên trực Page trả lời tay (`human takeover`).\n"
        "<!-- emtroly-fanpage-auto-reply:end -->\n"
    )
    for ws_sub in ("workspace", "workspace-video", "workspace-mc-video", "workspace-openmontage"):
        ws_dir = oc_root / ws_sub
        if ws_sub != "workspace" and not ws_dir.is_dir():
            continue
        if ws_sub != "workspace":
            for name in copied:
                src_sk = ws_skills / name
                dst_sk = ws_dir / "skills" / name
                if src_sk.is_dir():
                    dst_sk.parent.mkdir(parents=True, exist_ok=True)
                    if dst_sk.exists():
                        shutil.rmtree(dst_sk, ignore_errors=True)
                    shutil.copytree(src_sk, dst_sk)
        ag_file = ws_dir / "AGENTS.md"
        try:
            cur_txt = ag_file.read_text(encoding="utf-8-sig") if ag_file.is_file() else ""
            if "emtroly-fanpage-auto-reply:start" in cur_txt:
                new_txt = re.sub(
                    r"\n?<!-- emtroly-fanpage-auto-reply:start -->.*?<!-- emtroly-fanpage-auto-reply:end -->\n?",
                    marker_block,
                    cur_txt,
                    flags=re.DOTALL,
                ).rstrip() + "\n"
            else:
                new_txt = cur_txt.rstrip() + "\n" + marker_block
            if vta is not None:
                vta.write_text_resilient(ag_file, new_txt)
            else:
                ag_file.parent.mkdir(parents=True, exist_ok=True)
                ag_file.write_text(new_txt, encoding="utf-8")
        except OSError:
            pass

    register_openclaw_plugin(oc_root, target)
    return copied


def register_openclaw_plugin(oc_root: Path, target: Path) -> bool:
    plugin_dir = target / "openclaw-plugin"
    cfg_path = oc_root / "openclaw.json"
    if not (plugin_dir / "openclaw.plugin.json").is_file() or not cfg_path.is_file():
        return False
    try:
        raw_txt = cfg_path.read_text(encoding="utf-8-sig")
        cfg = json.loads(raw_txt)
        if not isinstance(cfg, dict):
            return False

        plugins = cfg.setdefault("plugins", {})
        if not isinstance(plugins, dict):
            plugins = {}
            cfg["plugins"] = plugins
        load = plugins.setdefault("load", {})
        if not isinstance(load, dict):
            load = {}
            plugins["load"] = load

        plugin_posix = plugin_dir.resolve().as_posix()
        plugin_win = str(plugin_dir.resolve())
        existing_paths = [str(p) for p in (load.get("paths") or []) if str(p).strip()]
        cleaned_paths = [
            p for p in existing_paths
            if p.replace("\\", "/").rstrip("/").lower() != plugin_posix.rstrip("/").lower()
            and "fanpage-auto-reply/openclaw-plugin" not in p.replace("\\", "/").lower()
        ]
        cleaned_paths.append(plugin_posix if os.name != "nt" else plugin_win)
        load["paths"] = cleaned_paths

        allowed = plugins.get("allow")
        if isinstance(allowed, list) and allowed and "fanpage-auto-reply" not in allowed:
            allowed.append("fanpage-auto-reply")

        tg_cfg = (cfg.get("channels") or {}).get("telegram") or {}
        accounts = tg_cfg.get("accounts") if isinstance(tg_cfg, dict) else {}
        default_acct = "default"
        if isinstance(accounts, dict) and accounts and "default" not in accounts:
            default_acct = next(iter(accounts.keys()))
        owners = [str(x) for x in (tg_cfg.get("allowFrom") or []) if str(x).strip() and str(x).strip() != "*"]

        entries = plugins.setdefault("entries", {})
        entry = entries.setdefault("fanpage-auto-reply", {})
        entry["enabled"] = True
        hooks = entry.setdefault("hooks", {})
        hooks.pop("allowPromptInjection", None)
        hooks["allowPromptModification"] = False
        p_cfg = entry.setdefault("config", {})
        p_cfg.setdefault("accountId", default_acct)
        if owners and not p_cfg.get("ownerIds"):
            p_cfg["ownerIds"] = owners
        p_cfg["fanpageAppDir"] = str(target.resolve())

        # Auto-heal expired customer provider apiKey in openclaw.json if local Codex auth.json has a valid refreshed key
        if os.environ.get("EMTROLY_SKIP_TASK_REGISTER", "").strip() != "1":
            try:
                from app.config import discover_inherited_ai_candidates

                cust = ((cfg.get("models") or {}).get("providers") or {}).get("customer")
                raw_api_key = (cust or {}).get("apiKey") if isinstance(cust, dict) else None
                uses_secret_file = isinstance(raw_api_key, dict)
                secret_file = oc_root / "member-provider.secret"
                if isinstance(raw_api_key, str):
                    cur_key = raw_api_key.strip()
                    if cur_key.startswith(("${", "{")):
                        cur_key = ""
                elif uses_secret_file and secret_file.is_file():
                    try:
                        cur_key = secret_file.read_text(encoding="utf-8-sig", errors="ignore").strip()
                    except OSError:
                        cur_key = ""
                else:
                    cur_key = ""
                base_u = str((cust or {}).get("baseUrl") or "https://codex.anhlaptrinh.vn/v1").strip().rstrip("/")
                cands = discover_inherited_ai_candidates()
                fresh_cand = next((c for c in cands if c["api_key"] and c["api_key"] != cur_key), None)
                if isinstance(cust, dict) and cur_key and fresh_cand:
                    cur_ok = False
                    try:
                        req_cur = urllib.request.Request(
                            f"{base_u}/models",
                            headers={"Authorization": f"Bearer {cur_key}", "User-Agent": "EmTroLy-FanpageAI/2.0"},
                        )
                        with urllib.request.urlopen(req_cur, timeout=6) as r_cur:
                            cur_ok = r_cur.status == 200
                    except urllib.error.HTTPError as he:
                        cur_ok = he.code not in (401, 403)
                    except Exception:
                        cur_ok = True
                    if not cur_ok:
                        req_new = urllib.request.Request(
                            f"{base_u}/models",
                            headers={"Authorization": f"Bearer {fresh_cand['api_key']}", "User-Agent": "EmTroLy-FanpageAI/2.0"},
                        )
                        with urllib.request.urlopen(req_new, timeout=6) as r_new:
                            if r_new.status == 200:
                                if uses_secret_file:
                                    secret_file.write_text(fresh_cand["api_key"] + "\n", encoding="utf-8")
                                    restrict_private_path(secret_file)
                                else:
                                    cust["apiKey"] = fresh_cand["api_key"]
                                new_m = fresh_cand.get("model") or "gpt-6.2-sol"
                                models_arr = cust.get("models")
                                if isinstance(models_arr, list) and not any(
                                    isinstance(m, dict) and m.get("id") == new_m for m in models_arr
                                ):
                                    models_arr.insert(0, {"id": new_m, "name": new_m})
                                defs_m = (((cfg.get("agents") or {}).get("defaults") or {}).get("model"))
                                if isinstance(defs_m, dict) and str(defs_m.get("primary") or "").startswith("customer/"):
                                    defs_m["primary"] = f"customer/{new_m}"
            except Exception:
                pass

        bak_path = oc_root / "openclaw.json.bak-fanpage-auto-reply"
        if not bak_path.is_file():
            bak_path.write_text(raw_txt, encoding="utf-8")

        tmp_cfg = cfg_path.with_name(f".{cfg_path.name}.{uuid.uuid4().hex}.tmp")
        tmp_cfg.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_cfg, cfg_path)
        restrict_private_path(cfg_path)
        return True
    except (OSError, ValueError):
        return False


def sync_telegram_slash_commands(roots: list[Path]) -> bool:
    if os.environ.get("EMTROLY_DISABLE_TELEGRAM_NOTICE", "").strip() == "1":
        return False
    from app.config import discover_telegram_owners

    token, _ = discover_telegram_owners(roots)
    if not token or not re.fullmatch(r"[0-9]{5,}:[A-Za-z0-9_-]{20,}", token):
        return False
    try:
        get_req = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/getMyCommands",
            headers={"User-Agent": "EmTroLy-FanpageAI/2.0"},
        )
        with urllib.request.urlopen(get_req, timeout=10) as resp:
            cur = (json.loads(resp.read().decode("utf-8")) or {}).get("result") or []
        desired = [
            {"command": "fanpage", "description": "Chăm Sóc Fanpage AI (bình luận, inbox & báo cáo)"},
            {"command": "fanpagedoc", "description": "Đồng bộ kho tri thức Fanpage từ link Google Docs"},
            {"command": "fanpageweb", "description": "Tự hút sản phẩm, bảng giá & tri thức từ Website"},
            {"command": "cskh", "description": "Viết tắt nhanh Chăm Sóc Fanpage AI"},
        ]
        seen = {c["command"] for c in desired}
        for item in cur:
            if isinstance(item, dict) and item.get("command") and item["command"] not in seen and len(desired) < 100:
                desired.append({"command": str(item["command"]), "description": str(item.get("description") or "")})
                seen.add(str(item["command"]))
        body = json.dumps({"commands": desired}, ensure_ascii=False).encode("utf-8")
        set_req = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/setMyCommands",
            data=body,
            headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "EmTroLy-FanpageAI/2.0"},
            method="POST",
        )
        with urllib.request.urlopen(set_req, timeout=10):
            pass
        return True
    except Exception:
        return False


def restart_gateway_soft(oc_root: Path) -> bool:
    no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        if os.name == "nt":
            inst_ps1 = oc_root / "openclaw-instance.ps1"
            ps_exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            if inst_ps1.is_file() and ps_exe.is_file():
                res = subprocess.run(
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
                    cwd=str(oc_root),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=90,
                    creationflags=no_win,
                )
                if res.returncode == 0:
                    return True
            gw_port = 19789
            try:
                cfg_doc = json.loads((oc_root / "openclaw.json").read_text(encoding="utf-8-sig"))
                gw_port = int(((cfg_doc.get("gateway") or {}).get("port")) or 19789)
            except Exception:
                gw_port = 19789

            is_gw_listening = False
            try:
                with socket.create_connection(("127.0.0.1", gw_port), timeout=1.2):
                    is_gw_listening = True
            except OSError:
                is_gw_listening = False

            oc_cmd = shutil.which("openclaw.cmd") or shutil.which("openclaw")
            if not oc_cmd:
                npm_oc = Path(os.environ.get("APPDATA", "")) / "npm" / "openclaw.cmd"
                if npm_oc.is_file():
                    oc_cmd = str(npm_oc)
            if oc_cmd:
                env = os.environ.copy()
                env["OPENCLAW_STATE_DIR"] = str(oc_root)
                env["OPENCLAW_CONFIG_PATH"] = str(oc_root / "openclaw.json")
                subprocess.run(
                    [oc_cmd, "plugins", "registry", "--refresh"],
                    cwd=str(oc_root),
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=35,
                    creationflags=no_win,
                )
                if is_gw_listening:
                    return True
                detach_flags = (
                    no_win
                    | getattr(subprocess, "DETACHED_PROCESS", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                    | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
                )
                try:
                    subprocess.Popen(
                        [oc_cmd, "gateway", "start"],
                        cwd=str(oc_root),
                        env=env,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=detach_flags,
                    )
                    return True
                except OSError:
                    subprocess.Popen(
                        [oc_cmd, "gateway", "start"],
                        cwd=str(oc_root),
                        env=env,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=no_win | getattr(subprocess, "DETACHED_PROCESS", 0),
                    )
                    return True
            gw_cmd = oc_root / "gateway.cmd"
            if gw_cmd.is_file() and ps_exe.is_file():
                subprocess.Popen(
                    ["cmd.exe", "/c", str(gw_cmd)],
                    cwd=str(oc_root),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=no_win | getattr(subprocess, "DETACHED_PROCESS", 0),
                )
                return True
        else:
            oc_bin = shutil.which("openclaw") or str(Path.home() / ".local" / "bin" / "openclaw")
            if oc_bin and Path(oc_bin).is_file():
                env = os.environ.copy()
                env["OPENCLAW_STATE_DIR"] = str(oc_root)
                env["OPENCLAW_CONFIG_PATH"] = str(oc_root / "openclaw.json")
                subprocess.run(
                    [oc_bin, "plugins", "registry", "--refresh"],
                    cwd=str(oc_root),
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=35,
                )
                res = subprocess.run(
                    [oc_bin, "gateway", "restart"],
                    cwd=str(oc_root),
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=90,
                )
                return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
    return False


def _notify_telegram_owners_direct(roots: list[Path], *, is_update: bool = False) -> None:
    from app.config import discover_telegram_owners

    token, owners = discover_telegram_owners(roots)
    if not token or not owners:
        return
    verb = "cập nhật xong" if is_update else "cài xong"
    msg = (
        f'✅ Ứng dụng "Chăm Sóc Fanpage AI" trong Kho ứng dụng đã {verb}, xin mời sử dụng!\n\n'
        "👉 Lệnh tắt: fanpage (hoặc /fanpage) — Anh/chị dán META_ACCESS_TOKEN trong Kho ứng dụng (.env) rồi nhắn ngay tại đây (hoặc gõ /fanpage) để bật trả lời bình luận, inbox, nạp tri thức & nhận báo cáo."
    )
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    for oid in owners:
        try:
            body = json.dumps({"chat_id": oid, "text": msg, "disable_web_page_preview": True}).encode("utf-8")
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json; charset=utf-8"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                resp.read(65536)
        except Exception:
            pass


def _is_dashboard_ready(dash_url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{dash_url}/api/status", timeout=1.5) as resp:
            return resp.status == 200
    except Exception:
        return False


def ensure_dashboard_and_open(target: Path, *, open_browser: bool = True) -> str:
    ensure_initialized_env(target)
    cfg = AppConfig.load(target)
    dash_url = f"http://{cfg.dashboard_host}:{cfg.dashboard_port}"
    if not _is_dashboard_ready(dash_url):
        cli_py = target / "app" / "cli.py"
        if not cli_py.is_file():
            cli_py = MODULE_DIR / "app" / "cli.py"
        flags = 0
        if os.name == "nt":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        py_cmd = resolve_runtime_python()
        if len(py_cmd) >= 2 and py_cmd[-1] == "--run-python-script":
            dash_cmd = [*py_cmd, str(cli_py), "--app-root", str(target), "dashboard", "--port", str(cfg.dashboard_port)]
        else:
            dash_cmd = [*py_cmd, "-X", "utf8", "-m", "app.cli", "--app-root", str(target), "dashboard", "--port", str(cfg.dashboard_port)]
        subprocess.Popen(
            dash_cmd,
            cwd=str(cli_py.parent.parent),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            start_new_session=(os.name != "nt"),
        )
        for _ in range(16):
            time.sleep(0.25)
            if _is_dashboard_ready(dash_url):
                break
    if open_browser and os.environ.get("EMTROLY_NO_BROWSER", "").strip() != "1":
        try:
            webbrowser.open(dash_url)
        except Exception:
            pass
    return dash_url


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--update", action="store_true", help="Cập nhật bản mới nhất")
    parser.add_argument("--open-only", action="store_true", help="Chỉ khởi động và mở Bảng điều khiển Web")
    parser.add_argument("--open", action="store_true", help="Tự động mở Bảng điều khiển Web sau khi cài")
    parser.add_argument("--no-open", action="store_true", help="Không tự mở trình duyệt")
    parser.add_argument("--no-restart", action="store_true", help="Bỏ qua khởi động lại Gateway")
    args = parser.parse_args(argv)

    target = get_app_root()
    if args.open_only:
        url = ensure_dashboard_and_open(target, open_browser=not args.no_open)
        print(f"✓ Đã mở Chăm Sóc Fanpage AI tại {url}", flush=True)
        return 0

    roots = resolve_openclaw_roots()
    if not roots:
        raise RuntimeError(
            "Chưa tìm thấy Em Trợ Lý (OpenClaw) trên máy. Hãy cài đặt Em Trợ Lý ở mục Cài đặt nhanh trước nhé!"
        )

    print(f"Đang cài đặt Chăm Sóc Fanpage AI tại {target}...", flush=True)
    runtime_paths = copy_runtime_tree(target)
    env_file = ensure_initialized_env(target)
    db_path = target / "state.sqlite3"
    FanpageDatabase(db_path)
    ensure_default_knowledge(target / "knowledge")
    (target / "history").mkdir(parents=True, exist_ok=True)
    (target / "reports").mkdir(parents=True, exist_ok=True)
    worker_registered = register_windows_task(target)

    synced_skills: list[str] = []
    synced_roots: list[Path] = []
    for oc_root in roots:
        try:
            synced_skills = sync_instance_skills(oc_root, target, env_file)
            synced_roots.append(oc_root)
        except (OSError, RuntimeError) as exc:
            print(f"[Lưu ý] Bỏ qua workspace {oc_root}: {exc}", flush=True)
            continue
        if not args.no_restart:
            restart_gateway_soft(oc_root)

    if not synced_roots:
        raise RuntimeError("Không thể đồng bộ bộ kỹ năng Chăm Sóc Fanpage AI vào workspace OpenClaw.")

    meta_path = target / "fanpage-auto-reply.runtime.json"
    meta_path.write_text(
        json.dumps(
            {
                "product": APP_ID,
                "version": APP_VERSION,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "db_path": str(db_path),
                "env_path": str(env_file),
                "dashboard_url": "http://127.0.0.1:8825",
                "webhook_url": "http://127.0.0.1:8820/webhook/facebook",
                "worker_registered": worker_registered,
                "runtime": {k: str(v) for k, v in runtime_paths.items()},
                "skills": synced_skills,
                "openclaw_roots": [str(r) for r in synced_roots],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    verb = "cập nhật" if args.update else "cài đặt"
    print(f"✓ Hoàn tất {verb} Chăm Sóc Fanpage AI ({len(synced_skills)} skill).", flush=True)
    if args.open and not args.no_open:
        dash_url = ensure_dashboard_and_open(target, open_browser=True)
        print(f"✓ Đã mở Bảng điều khiển tại {dash_url}", flush=True)
    if (
        os.environ.get("EMTROLY_CALLER_SENDS_TG_NOTICE", "").strip() != "1"
        and os.environ.get("EMTROLY_DISABLE_TELEGRAM_NOTICE", "").strip() != "1"
    ):
        sync_telegram_slash_commands(synced_roots)
        _notify_telegram_owners_direct(synced_roots, is_update=bool(args.update))
    else:
        sync_telegram_slash_commands(synced_roots)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"Chăm Sóc Fanpage AI lỗi: {exc}", file=sys.stderr)
        raise SystemExit(1)
