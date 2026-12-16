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
import subprocess
import sys
import time
import urllib.request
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


def resolve_skill_names(oc_root: Path) -> list[str]:
    for map_path in (
        REPO_ROOT / "native" / "module-skills.json",
        oc_root / "module-catalog" / "module-skills.json",
    ):
        if map_path.is_file():
            try:
                data = json.loads(map_path.read_text(encoding="utf-8"))
                names = [str(s).strip() for s in (data.get("facebook-fanpage-auto-reply") or []) if str(s).strip()]
                if names:
                    return names
            except (OSError, ValueError):
                pass
    return list(DEFAULT_SKILLS)


def copy_runtime_tree(target: Path) -> dict[str, Path]:
    target.mkdir(parents=True, exist_ok=True)
    app_src = MODULE_DIR / "app"
    app_dst = target / "app"
    if app_dst.exists():
        shutil.rmtree(app_dst, ignore_errors=True)
    shutil.copytree(app_src, app_dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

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
        "## Chăm Sóc Fanpage AI (Bình luận, Inbox Messenger & Báo cáo hằng ngày)\n"
        f"- Thư mục ứng dụng & SQLite: `{target.as_posix()}` (`state.sqlite3`).\n"
        f"- Tệp cấu hình `.env`: `{env_file.as_posix()}` (Meta Page Token, AI Key, Webhook Verify Token).\n"
        f"- Bảng điều khiển Web cục bộ: `http://127.0.0.1:8825` (mở qua `{ (target / 'launch-dashboard.ps1').as_posix() }`).\n"
        "- Cơ chế an toàn: mặc định `DRY_RUN=true` và `PAUSED=true`; tự tạm dừng bot 60 phút khi nhân viên trực Page trả lời tay (`human takeover`), lưu lịch sử ẩn danh hash PSID và xuất báo cáo Markdown/CSV.\n"
        "<!-- emtroly-fanpage-auto-reply:end -->\n"
    )
    ag_file = oc_root / "workspace" / "AGENTS.md"
    try:
        cur_txt = ag_file.read_text(encoding="utf-8") if ag_file.is_file() else ""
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

    return copied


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
        "👉 Lệnh tắt: fanpage (hoặc /fanpage) — Anh/chị kết nối Fanpage trong Kho ứng dụng (.env) rồi mở Bảng điều khiển tại http://127.0.0.1:8825 để bật trả lời bình luận, inbox & báo cáo."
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
        subprocess.Popen(
            [
                sys.executable,
                "-X",
                "utf8",
                str(cli_py),
                "--app-root",
                str(target),
                "dashboard",
                "--port",
                str(cfg.dashboard_port),
            ],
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
        _notify_telegram_owners_direct(synced_roots, is_update=bool(args.update))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"Chăm Sóc Fanpage AI lỗi: {exc}", file=sys.stderr)
        raise SystemExit(1)
