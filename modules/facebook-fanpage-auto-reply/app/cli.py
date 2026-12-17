# -*- coding: utf-8 -*-
"""CLI entry point for Chăm Sóc Fanpage AI."""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path

if __package__ in (None, ""):
    _pkg_parent = str(Path(__file__).resolve().parents[1])
    if _pkg_parent not in sys.path:
        sys.path.insert(0, _pkg_parent)
    __package__ = "app"

from . import APP_VERSION
from .config import AppConfig, ensure_initialized_env, update_env_file
from .dashboard import create_dashboard_server
from .database import FanpageDatabase
from .doc_importer import extract_document_to_markdown
from .engine import FanpageEngine
from .graph_api import MetaGraphClient
from .knowledge import (
    ROLE_PRESETS,
    ensure_default_knowledge,
    list_knowledge_files,
    read_knowledge_file,
    resolve_role_preset,
    save_knowledge_file,
    save_page_profile,
)
from .reporter import generate_daily_report, maybe_send_scheduled_report
from .sheet_sync import fetch_remote_knowledge
from .web_crawler import crawl_website_knowledge
from .webhook_server import create_webhook_server
from .worker_manager import (
    acquire_worker_lock,
    ensure_worker_running,
    get_worker_status,
    release_worker_lock,
    stop_worker,
    write_heartbeat,
)


for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass


def cmd_init(app_root: Path | None) -> int:
    env_path = ensure_initialized_env(app_root)
    cfg = AppConfig.load(app_root)
    FanpageDatabase(cfg.db_path)
    ensure_default_knowledge(cfg.knowledge_dir)
    cfg.history_dir.mkdir(parents=True, exist_ok=True)
    cfg.reports_dir.mkdir(parents=True, exist_ok=True)
    print(f"Đã khởi tạo Chăm Sóc Fanpage AI tại {cfg.app_root} (.env: {env_path})")
    return 0


def cmd_status(app_root: Path | None) -> int:
    cfg = AppConfig.load(app_root)
    db = FanpageDatabase(cfg.db_path)
    vn_tz = timezone(timedelta(hours=cfg.timezone_offset_hours))
    today_str = datetime.now(vn_tz).strftime("%Y-%m-%d")
    events_today = db.get_events_for_date(today_str, tz_offset_hours=cfg.timezone_offset_hours)
    active_pauses = db.list_pauses(active_only=True)
    out = {
        "version": APP_VERSION,
        "app_root": str(cfg.app_root),
        "page_id": cfg.meta_page_id,
        "page_name": cfg.meta_page_name or cfg.brand_name,
        "has_meta_token": bool(cfg.meta_access_token),
        "has_ai_key": bool(cfg.ai_reply_api_key),
        "paused": cfg.paused,
        "dry_run": cfg.dry_run,
        "auto_reply_comments": cfg.auto_reply_comments,
        "auto_like_comments": cfg.auto_like_comments,
        "auto_reply_inbox": cfg.auto_reply_inbox,
        "hide_phone_comments": cfg.hide_phone_comments,
        "hot_lead_telegram_alert": cfg.hot_lead_telegram_alert,
        "returning_customer_memory": cfg.returning_customer_memory,
        "mood_guard_enabled": cfg.mood_guard_enabled,
        "mood_apology_reply": cfg.mood_apology_reply,
        "webhook_enabled": cfg.webhook_enabled,
        "webhook_url": f"http://{cfg.webhook_host}:{cfg.webhook_port}/webhook/facebook",
        "dashboard_url": f"http://{cfg.dashboard_host}:{cfg.dashboard_port}",
        "active_pauses": len(active_pauses),
        "paused_threads": [
            {
                "thread_id": str(p.get("thread_id") or ""),
                "paused_until": str(p.get("paused_until") or ""),
                "permanent": bool(p.get("permanent")),
                "reason": str(p.get("reason") or ""),
            }
            for p in active_pauses[:10]
        ],
        "knowledge_files": len(list_knowledge_files(cfg.knowledge_dir)),
        "knowledge_dir": str(cfg.knowledge_dir),
        "in_openclaw_workspace": bool(cfg.workspace_knowledge_dir),
        "role_preset": cfg.role_preset,
        "role_label": ROLE_PRESETS.get(cfg.role_preset, {}).get("label", cfg.role_preset),
        "knowledge_sheet_url": cfg.knowledge_sheet_url,
        "last_sheet_sync_at": cfg.last_sheet_sync_at,
        "today": {
            "date": today_str,
            "total": len(events_today),
            "comments": sum(1 for e in events_today if e.get("channel") == "comment"),
            "messages": sum(1 for e in events_today if e.get("channel") == "inbox"),
            "replied": sum(1 for e in events_today if (e.get("status") or e.get("action_taken")) == "replied"),
            "dry_run_drafts": sum(1 for e in events_today if (e.get("status") or e.get("action_taken")) == "dry_run"),
        },
        "worker": get_worker_status(cfg.app_root),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_connect_token(app_root: Path | None, *, token: str, page_id: str) -> int:
    env_path = ensure_initialized_env(app_root)
    cfg = AppConfig.load(app_root)
    raw_tok = (token or os.environ.get("FANPAGE_CONNECT_TOKEN", "") or cfg.meta_access_token).strip()
    if not raw_tok:
        print(json.dumps({"ok": False, "error": "Chưa có mã META_ACCESS_TOKEN để kết nối."}, ensure_ascii=False))
        return 1
    client = MetaGraphClient(
        graph_base_url=cfg.meta_graph_base_url,
        graph_version=cfg.meta_graph_version,
    )
    want_page = page_id.strip()
    if want_page.isdigit() and len(want_page) <= 2 and raw_tok:
        # Allow selecting by 1-based index (e.g. /fanpage chon 1 or /fanpage token EAA... 1) when user has multiple pages
        try:
            managed = client.fetch_managed_pages(raw_tok)
            idx = int(want_page) - 1
            if 0 <= idx < len(managed):
                want_page = managed[idx]["page_id"]
        except Exception:
            pass

    res = client.resolve_smart_token(
        raw_tok,
        preferred_page_id=want_page,
        app_id=cfg.meta_app_id,
        app_secret=cfg.meta_app_secret,
    )
    safe_pages = [
        {"index": i + 1, "page_id": p["page_id"], "page_name": p["page_name"]}
        for i, p in enumerate(res.get("pages") or [])
    ]
    if res.get("mode") == "connected" and isinstance(res.get("page"), dict):
        page = res["page"]
        updates = {
            "META_ACCESS_TOKEN": page["access_token"],
            "META_PAGE_ID": page["page_id"],
            "META_PAGE_NAME": page["page_name"],
        }
        if not cfg.brand_name or cfg.brand_name == "Fanpage":
            updates["BRAND_NAME"] = page["page_name"]
        update_env_file(env_path, updates)
        db = FanpageDatabase(cfg.db_path)
        db.log_activity("INFO", "token_connected_cli", f"Đã kết nối Fanpage {page['page_name']} ({page['page_id']})")
        print(
            json.dumps(
                {
                    "ok": True,
                    "mode": "connected",
                    "page_id": page["page_id"],
                    "page_name": page["page_name"],
                    "pages": safe_pages,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    # Multiple pages available: store upgraded user token so user can pick by index/ID next
    saved_user_token = str(res.get("upgraded_token") or raw_tok).strip() or raw_tok
    update_env_file(env_path, {"META_ACCESS_TOKEN": saved_user_token})
    print(
        json.dumps(
            {
                "ok": True,
                "mode": "choose_page",
                "pages": safe_pages,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_add_knowledge(app_root: Path | None, *, title: str, content: str, filename: str) -> int:
    ensure_initialized_env(app_root)
    cfg = AppConfig.load(app_root)
    ensure_default_knowledge(cfg.knowledge_dir, mirror_dirs=cfg.mirror_dirs)
    clean_title = (title or "Bổ sung kiến thức").strip()
    clean_body = (content or "").strip()
    if not clean_body:
        print(json.dumps({"ok": False, "error": "Nội dung tri thức không được để trống."}, ensure_ascii=False))
        return 1
    target_name = (filename or "02_bo_sung_qua_bot.md").strip()
    existing = ""
    try:
        existing = read_knowledge_file(cfg.knowledge_dir, target_name).rstrip()
    except FileNotFoundError:
        existing = "# Tri thức Fanpage bổ sung qua Trợ lý AI"
    stamp = datetime.now(timezone(timedelta(hours=cfg.timezone_offset_hours))).strftime("%Y-%m-%d %H:%M")
    block = f"\n\n## {clean_title} ({stamp})\n{clean_body}\n"
    saved = save_knowledge_file(cfg.knowledge_dir, target_name, existing + block, mirror_dirs=cfg.mirror_dirs)
    db = FanpageDatabase(cfg.db_path)
    db.log_activity("INFO", "knowledge_added_bot", f"{saved}: {clean_title}")
    print(
        json.dumps(
            {
                "ok": True,
                "file": saved.name,
                "saved_path": str(saved.resolve()),
                "knowledge_dir": str(cfg.knowledge_dir),
                "in_openclaw_workspace": bool(cfg.workspace_knowledge_dir),
                "title": clean_title,
                "knowledge_files": len(list_knowledge_files(cfg.knowledge_dir)),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_import_file(app_root: Path | None, *, file_path: str, orig_name: str = "") -> int:
    ensure_initialized_env(app_root)
    cfg = AppConfig.load(app_root)
    ensure_default_knowledge(cfg.knowledge_dir, mirror_dirs=cfg.mirror_dirs)
    src = Path(file_path).expanduser()
    if not src.is_file():
        print(json.dumps({"ok": False, "error": f"Không tìm thấy tệp: {file_path}"}, ensure_ascii=False))
        return 1
    raw = src.read_bytes()
    display_name = (orig_name or src.name).strip()
    target_name, md_text = extract_document_to_markdown(display_name, raw)
    saved = save_knowledge_file(cfg.knowledge_dir, target_name, md_text, mirror_dirs=cfg.mirror_dirs)
    db = FanpageDatabase(cfg.db_path)
    db.log_activity("INFO", "knowledge_file_imported", f"{display_name} -> {saved}")
    print(
        json.dumps(
            {
                "ok": True,
                "source_file": display_name,
                "file": saved.name,
                "saved_path": str(saved.resolve()),
                "knowledge_dir": str(cfg.knowledge_dir),
                "in_openclaw_workspace": bool(cfg.workspace_knowledge_dir),
                "chars": len(md_text),
                "knowledge_files": len(list_knowledge_files(cfg.knowledge_dir)),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_sync_sheet(app_root: Path | None, *, sheet_url: str) -> int:
    ensure_initialized_env(app_root)
    cfg = AppConfig.load(app_root)
    ensure_default_knowledge(cfg.knowledge_dir, mirror_dirs=cfg.mirror_dirs)
    eff_url = (sheet_url or cfg.knowledge_sheet_url).strip()
    if not eff_url:
        print(json.dumps({"ok": False, "error": "Chưa có Link Google Docs để đồng bộ."}, ensure_ascii=False))
        return 1
    fetched = fetch_remote_knowledge(eff_url, tz_offset_hours=cfg.timezone_offset_hours)
    saved = save_knowledge_file(
        cfg.knowledge_dir,
        fetched["filename"],
        fetched["markdown"],
        mirror_dirs=cfg.mirror_dirs,
    )
    now_iso = datetime.now(timezone.utc).isoformat()
    prof_updates: dict[str, str] = {
        "page_id": cfg.meta_page_id,
        "page_name": cfg.meta_page_name or cfg.brand_name,
        "knowledge_sheet_url": eff_url,
        "last_sheet_sync_at": now_iso,
    }
    if fetched.get("extracted_role"):
        prof_updates["system_prompt"] = str(fetched["extracted_role"])
        prof_updates["role_preset"] = "custom"
    save_page_profile(cfg.knowledge_dir, prof_updates, mirror_dirs=cfg.mirror_dirs)
    db = FanpageDatabase(cfg.db_path)
    db.log_activity("INFO", "knowledge_doc_synced", f"{eff_url} -> {saved}")
    print(
        json.dumps(
            {
                "ok": True,
                "kind": fetched["kind"],
                "url": eff_url,
                "file": saved.name,
                "saved_path": str(saved.resolve()),
                "knowledge_dir": str(cfg.knowledge_dir),
                "in_openclaw_workspace": bool(cfg.workspace_knowledge_dir),
                "rows_count": fetched["rows_count"],
                "extracted_role": bool(fetched.get("extracted_role")),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_crawl_web(app_root: Path | None, *, web_url: str, max_pages: int = 6) -> int:
    ensure_initialized_env(app_root)
    cfg = AppConfig.load(app_root)
    ensure_default_knowledge(cfg.knowledge_dir, mirror_dirs=cfg.mirror_dirs)
    clean_url = (web_url or "").strip()
    if not clean_url:
        print(json.dumps({"ok": False, "error": "Vui lòng nhập đường dẫn Website cần hút tri thức (VD: https://tenmien.com)."}, ensure_ascii=False))
        return 1
    crawled = crawl_website_knowledge(
        clean_url,
        max_pages=max_pages,
        tz_offset_hours=cfg.timezone_offset_hours,
    )
    saved = save_knowledge_file(
        cfg.knowledge_dir,
        crawled["filename"],
        crawled["markdown"],
        mirror_dirs=cfg.mirror_dirs,
    )
    now_iso = datetime.now(timezone.utc).isoformat()
    save_page_profile(
        cfg.knowledge_dir,
        {
            "page_id": cfg.meta_page_id,
            "page_name": cfg.meta_page_name or cfg.brand_name,
            "last_web_crawl_url": crawled["seed_url"],
            "last_web_crawl_at": now_iso,
        },
        mirror_dirs=cfg.mirror_dirs,
    )
    db = FanpageDatabase(cfg.db_path)
    db.log_activity("INFO", "knowledge_web_crawled", f"{crawled['seed_url']} ({crawled['pages_crawled']} pages) -> {saved}")
    print(
        json.dumps(
            {
                "ok": True,
                "seed_url": crawled["seed_url"],
                "file": saved.name,
                "saved_path": str(saved.resolve()),
                "knowledge_dir": str(cfg.knowledge_dir),
                "in_openclaw_workspace": bool(cfg.workspace_knowledge_dir),
                "pages_crawled": crawled["pages_crawled"],
                "urls": crawled["urls"],
                "chars": crawled["chars"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_set_role(app_root: Path | None, *, role_spec: str) -> int:
    ensure_initialized_env(app_root)
    cfg = AppConfig.load(app_root)
    clean = (role_spec or "").strip()
    if not clean:
        print(json.dumps({"ok": False, "error": "Vui lòng nhập tên mẫu vai trò hoặc mô tả chức năng Fanpage."}, ensure_ascii=False))
        return 1
    preset = resolve_role_preset(clean)
    if preset and preset[0] != "custom":
        preset_key, prompt_txt = preset
    else:
        preset_key, prompt_txt = "custom", clean
    prof = save_page_profile(
        cfg.knowledge_dir,
        {
            "page_id": cfg.meta_page_id,
            "page_name": cfg.meta_page_name or cfg.brand_name,
            "role_preset": preset_key,
            "system_prompt": prompt_txt,
        },
        mirror_dirs=cfg.mirror_dirs,
    )
    db = FanpageDatabase(cfg.db_path)
    db.log_activity("INFO", "page_role_updated", f"{cfg.meta_page_id or 'default'}: {preset_key}")
    print(
        json.dumps(
            {
                "ok": True,
                "page_id": cfg.meta_page_id,
                "page_name": cfg.meta_page_name or cfg.brand_name,
                "role_preset": preset_key,
                "role_label": ROLE_PRESETS.get(preset_key, {}).get("label", preset_key),
                "system_prompt": prof.get("system_prompt", ""),
                "knowledge_dir": str(cfg.knowledge_dir),
                "in_openclaw_workspace": bool(cfg.workspace_knowledge_dir),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_list_knowledge(app_root: Path | None) -> int:
    cfg = AppConfig.load(app_root)
    files = list_knowledge_files(cfg.knowledge_dir)
    print(
        json.dumps(
            {
                "ok": True,
                "page_id": cfg.meta_page_id,
                "page_name": cfg.meta_page_name or cfg.brand_name,
                "knowledge_dir": str(cfg.knowledge_dir),
                "in_openclaw_workspace": bool(cfg.workspace_knowledge_dir),
                "role_preset": cfg.role_preset,
                "role_label": ROLE_PRESETS.get(cfg.role_preset, {}).get("label", cfg.role_preset),
                "system_prompt": cfg.system_prompt,
                "knowledge_sheet_url": cfg.knowledge_sheet_url,
                "files": files,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_check(app_root: Path | None) -> int:
    env_path = ensure_initialized_env(app_root)
    cfg = AppConfig.load(app_root)
    if not cfg.meta_access_token:
        print("Thiếu META_ACCESS_TOKEN trong .env", file=sys.stderr)
        return 1
    client = MetaGraphClient(
        graph_base_url=cfg.meta_graph_base_url,
        graph_version=cfg.meta_graph_version,
    )
    resolved = client.resolve_smart_token(
        cfg.meta_access_token,
        preferred_page_id=cfg.meta_page_id,
        app_id=cfg.meta_app_id,
        app_secret=cfg.meta_app_secret,
    )
    if resolved.get("mode") == "connected" and isinstance(resolved.get("page"), dict):
        page = resolved["page"]
        updates: dict[str, str] = {}
        if page["access_token"] != cfg.meta_access_token:
            updates["META_ACCESS_TOKEN"] = page["access_token"]
        if page["page_id"] != cfg.meta_page_id:
            updates["META_PAGE_ID"] = page["page_id"]
        if page["page_name"] and page["page_name"] != cfg.meta_page_name:
            updates["META_PAGE_NAME"] = page["page_name"]
            if not cfg.brand_name or cfg.brand_name in {"Fanpage", cfg.meta_page_name}:
                updates["BRAND_NAME"] = page["page_name"]
        if updates:
            update_env_file(env_path, updates)
        print(json.dumps({"ok": True, "page_id": page["page_id"], "page_name": page["page_name"]}, ensure_ascii=False, indent=2))
        return 0
    pages = [{"page_id": p["page_id"], "page_name": p["page_name"]} for p in (resolved.get("pages") or [])]
    print(json.dumps({"ok": True, "mode": "choose_page", "pages": pages}, ensure_ascii=False, indent=2))
    return 0


def cmd_run_once(app_root: Path | None, *, dry_run: bool | None, force: bool) -> int:
    cfg = AppConfig.load(app_root)
    db = FanpageDatabase(cfg.db_path)
    engine = FanpageEngine(cfg, db)
    res = engine.process_poll_cycle(dry_run_override=dry_run, force=force)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def cmd_run_loop(app_root: Path | None) -> int:
    ensure_initialized_env(app_root)
    cfg = AppConfig.load(app_root)
    if not acquire_worker_lock(cfg.app_root):
        print("Worker chạy nền đã hoạt động sẵn, bỏ qua tiến trình trùng.", flush=True)
        return 0

    db = FanpageDatabase(cfg.db_path)
    ensure_default_knowledge(cfg.knowledge_dir)
    webhook_srv = None
    last_comment_poll_ts = 0.0

    try:
        while True:
            cur_cfg = AppConfig.load(app_root)
            cur_db = FanpageDatabase(cur_cfg.db_path)
            if cur_cfg.webhook_enabled and webhook_srv is None:
                try:
                    wh_engine = FanpageEngine(cur_cfg, cur_db)
                    webhook_srv = create_webhook_server(cur_cfg, cur_db, wh_engine)
                    threading.Thread(target=webhook_srv.serve_forever, daemon=True).start()
                    cur_db.log_activity("INFO", "webhook_started", f"http://{cur_cfg.webhook_host}:{cur_cfg.webhook_port}/webhook/facebook")
                except OSError as exc:
                    cur_db.log_activity("WARN", "webhook_bind_error", str(exc))
            elif not cur_cfg.webhook_enabled and webhook_srv is not None:
                webhook_srv.shutdown()
                webhook_srv.server_close()
                webhook_srv = None

            now_mono = time.monotonic()
            comment_interval = max(15.0, float(cur_cfg.poll_interval_seconds))
            should_poll_comments = (now_mono - last_comment_poll_ts) >= comment_interval
            if should_poll_comments:
                last_comment_poll_ts = now_mono

            engine = FanpageEngine(cur_cfg, cur_db)
            cycle_res = {}
            try:
                cycle_res = engine.process_poll_cycle(include_comments=should_poll_comments)
                maybe_send_scheduled_report(cur_cfg, cur_db)
            except Exception as exc:
                cur_db.log_activity("ERROR", "run_loop_error", str(exc))
                cycle_res = {"error": str(exc)}
            write_heartbeat(cur_cfg.app_root, cycle_res)
            time.sleep(max(3, cur_cfg.poll_interval_seconds))
    except KeyboardInterrupt:
        return 0
    finally:
        if webhook_srv is not None:
            webhook_srv.shutdown()
            webhook_srv.server_close()
        release_worker_lock(cfg.app_root)


def cmd_webhook(app_root: Path | None, host: str | None, port: int | None) -> int:
    ensure_initialized_env(app_root)
    cfg = AppConfig.load(app_root)
    db = FanpageDatabase(cfg.db_path)
    engine = FanpageEngine(cfg, db)
    srv = create_webhook_server(cfg, db, engine, host=host, port=port)
    print(f"Webhook server đang chạy tại http://{srv.server_address[0]}:{srv.server_address[1]}/webhook/facebook", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        return 0
    finally:
        srv.shutdown()
        srv.server_close()
    return 0


def cmd_dashboard(app_root: Path | None, host: str | None, port: int | None) -> int:
    ensure_initialized_env(app_root)
    srv = create_dashboard_server(app_root, host=host, port=port)
    print(f"Dashboard đang chạy tại http://{srv.server_address[0]}:{srv.server_address[1]}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        return 0
    finally:
        srv.shutdown()
        srv.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chăm Sóc Fanpage AI CLI")
    parser.add_argument("--app-root", default=None, help="Thư mục dữ liệu ứng dụng")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init")
    sub.add_parser("status")
    sub.add_parser("check")

    p_once = sub.add_parser("run-once")
    p_once.add_argument("--dry-run", action="store_true", default=None)
    p_once.add_argument("--live", action="store_true", default=False)
    p_once.add_argument("--force", action="store_true", default=True)

    sub.add_parser("run-loop")

    p_wh = sub.add_parser("webhook")
    p_wh.add_argument("--host", default=None)
    p_wh.add_argument("--port", type=int, default=None)

    p_db = sub.add_parser("dashboard")
    p_db.add_argument("--host", default=None)
    p_db.add_argument("--port", type=int, default=None)

    p_rep = sub.add_parser("report")
    p_rep.add_argument("--date", default=None)
    p_rep.add_argument("--telegram", action="store_true")

    sub.add_parser("pause")
    sub.add_parser("resume")
    sub.add_parser("dry-run")
    sub.add_parser("live")
    sub.add_parser("activate")
    sub.add_parser("start-worker")
    sub.add_parser("stop-worker")

    p_conn = sub.add_parser("connect-token")
    p_conn.add_argument("--token", default="")
    p_conn.add_argument("--page-id", default="")

    p_kn = sub.add_parser("add-knowledge")
    p_kn.add_argument("--title", default="Thông tin bổ sung")
    p_kn.add_argument("--content", required=True)
    p_kn.add_argument("--file", default="02_bo_sung_qua_bot.md")

    p_imp = sub.add_parser("import-file")
    p_imp.add_argument("--path", required=True)
    p_imp.add_argument("--name", default="")

    p_sh = sub.add_parser("sync-sheet")
    p_sh.add_argument("--url", default="")

    p_doc = sub.add_parser("sync-doc")
    p_doc.add_argument("--url", default="")

    p_web = sub.add_parser("crawl-web")
    p_web.add_argument("--url", required=True)
    p_web.add_argument("--max-pages", type=int, default=6)

    p_role = sub.add_parser("set-role")
    p_role.add_argument("--role", required=True)

    sub.add_parser("list-knowledge")

    p_cfg = sub.add_parser("configure")
    p_cfg.add_argument("--auto-like", default="")
    p_cfg.add_argument("--hot-lead", default="")
    p_cfg.add_argument("--hide-phone", default="")
    p_cfg.add_argument("--memory", default="")
    p_cfg.add_argument("--mood-guard", default="")
    p_cfg.add_argument("--apology", default="")
    p_cfg.add_argument("--report-time", default="")
    p_cfg.add_argument("--pause-minutes", default="")

    p_pt = sub.add_parser("pause-thread")
    p_pt.add_argument("thread_id")
    p_pt.add_argument("--permanent", action="store_true")

    p_ut = sub.add_parser("unpause-thread")
    p_ut.add_argument("thread_id")

    p_logs = sub.add_parser("logs")
    p_logs.add_argument("--limit", type=int, default=30)

    args = parser.parse_args(argv)
    root = Path(args.app_root).expanduser().resolve() if args.app_root else None

    if args.command == "init":
        return cmd_init(root)
    if args.command == "status":
        return cmd_status(root)
    if args.command == "check":
        return cmd_check(root)
    if args.command == "run-once":
        dr = False if args.live else (True if args.dry_run else None)
        return cmd_run_once(root, dry_run=dr, force=bool(args.force))
    if args.command == "run-loop":
        return cmd_run_loop(root)
    if args.command == "webhook":
        return cmd_webhook(root, args.host, args.port)
    if args.command == "dashboard":
        return cmd_dashboard(root, args.host, args.port)
    if args.command == "report":
        cfg = AppConfig.load(root)
        db = FanpageDatabase(cfg.db_path)
        res = generate_daily_report(cfg, db, report_date=args.date, send_telegram=bool(args.telegram))
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if args.command == "activate":
        env_path = ensure_initialized_env(root)
        update_env_file(env_path, {"DRY_RUN": "false", "PAUSED": "false"})
        cfg = AppConfig.load(root)
        st = ensure_worker_running(cfg.app_root)
        print(
            json.dumps(
                {
                    "ok": True,
                    "dry_run": False,
                    "paused": False,
                    "page_id": cfg.meta_page_id,
                    "page_name": cfg.meta_page_name or cfg.brand_name,
                    "worker": st,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    if args.command == "connect-token":
        return cmd_connect_token(root, token=args.token, page_id=args.page_id)
    if args.command == "add-knowledge":
        return cmd_add_knowledge(root, title=args.title, content=args.content, filename=args.file)
    if args.command == "import-file":
        return cmd_import_file(root, file_path=args.path, orig_name=args.name)
    if args.command in {"sync-sheet", "sync-doc"}:
        return cmd_sync_sheet(root, sheet_url=args.url)
    if args.command == "crawl-web":
        return cmd_crawl_web(root, web_url=args.url, max_pages=args.max_pages)
    if args.command == "set-role":
        return cmd_set_role(root, role_spec=args.role)
    if args.command == "list-knowledge":
        return cmd_list_knowledge(root)
    if args.command == "configure":
        env_path = ensure_initialized_env(root)
        bool_map = {
            "AUTO_LIKE_COMMENTS": args.auto_like,
            "HOT_LEAD_TELEGRAM_ALERT": args.hot_lead,
            "HIDE_PHONE_COMMENTS": args.hide_phone,
            "RETURNING_CUSTOMER_MEMORY": args.memory,
            "MOOD_GUARD_ENABLED": args.mood_guard,
        }
        updates: dict[str, str] = {}
        for env_key, raw_val in bool_map.items():
            v = str(raw_val or "").strip().lower()
            if not v:
                continue
            updates[env_key] = "true" if v in {"1", "true", "on", "yes", "bat", "bật"} else "false"
        if str(args.apology or "").strip():
            updates["MOOD_APOLOGY_REPLY"] = str(args.apology).strip()
        if str(args.report_time or "").strip():
            updates["DAILY_REPORT_TIME"] = str(args.report_time).strip()
        if str(args.pause_minutes or "").strip().isdigit():
            updates["HUMAN_PAUSE_MINUTES"] = str(int(args.pause_minutes))
        if updates:
            update_env_file(env_path, updates)
        cfg = AppConfig.load(root)
        print(
            json.dumps(
                {
                    "ok": True,
                    "updated": updates,
                    "auto_like_comments": cfg.auto_like_comments,
                    "hot_lead_telegram_alert": cfg.hot_lead_telegram_alert,
                    "hide_phone_comments": cfg.hide_phone_comments,
                    "returning_customer_memory": cfg.returning_customer_memory,
                    "mood_guard_enabled": cfg.mood_guard_enabled,
                    "mood_apology_reply": cfg.mood_apology_reply,
                    "daily_report_time": cfg.daily_report_time,
                    "human_pause_minutes": cfg.human_pause_minutes,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    if args.command in {"pause", "resume", "dry-run", "live"}:
        env_path = ensure_initialized_env(root)
        key = "PAUSED" if args.command in {"pause", "resume"} else "DRY_RUN"
        val = "true" if args.command in {"pause", "dry-run"} else "false"
        update_env_file(env_path, {key: val})
        if args.command == "resume":
            cfg = AppConfig.load(root)
            ensure_worker_running(cfg.app_root)
        print(f"Đã cập nhật {key}={val}")
        return 0
    if args.command == "start-worker":
        cfg = AppConfig.load(root)
        st = ensure_worker_running(cfg.app_root)
        print(json.dumps(st, ensure_ascii=False, indent=2))
        return 0
    if args.command == "stop-worker":
        cfg = AppConfig.load(root)
        stopped = stop_worker(cfg.app_root)
        print(json.dumps({"stopped": stopped}, ensure_ascii=False))
        return 0
    if args.command == "pause-thread":
        cfg = AppConfig.load(root)
        db = FanpageDatabase(cfg.db_path)
        if args.permanent:
            db.set_permanent_pause(args.thread_id, permanent=True, reason="cli_manual")
        else:
            db.set_timed_pause(args.thread_id, minutes=cfg.human_pause_minutes, reason="cli_manual")
        print(f"Đã tạm dừng hội thoại {args.thread_id}")
        return 0
    if args.command == "unpause-thread":
        cfg = AppConfig.load(root)
        db = FanpageDatabase(cfg.db_path)
        db.clear_pause(args.thread_id)
        print(f"Đã gỡ tạm dừng hội thoại {args.thread_id}")
        return 0
    if args.command == "logs":
        cfg = AppConfig.load(root)
        db = FanpageDatabase(cfg.db_path)
        print(json.dumps(db.get_recent_logs(limit=args.limit), ensure_ascii=False, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
