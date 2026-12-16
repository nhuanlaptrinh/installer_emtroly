# -*- coding: utf-8 -*-
"""CLI entry point for Chăm Sóc Fanpage AI."""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

from . import APP_VERSION
from .config import AppConfig, ensure_initialized_env, update_env_file
from .dashboard import create_dashboard_server
from .database import FanpageDatabase
from .engine import FanpageEngine
from .graph_api import MetaGraphClient
from .knowledge import ensure_default_knowledge
from .reporter import generate_daily_report, maybe_send_scheduled_report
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
        "auto_reply_inbox": cfg.auto_reply_inbox,
        "webhook_enabled": cfg.webhook_enabled,
        "webhook_url": f"http://{cfg.webhook_host}:{cfg.webhook_port}/webhook/facebook",
        "dashboard_url": f"http://{cfg.dashboard_host}:{cfg.dashboard_port}",
        "active_pauses": len(db.list_pauses(active_only=True)),
        "worker": get_worker_status(cfg.app_root),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_check(app_root: Path | None) -> int:
    cfg = AppConfig.load(app_root)
    if not cfg.meta_access_token:
        print("Thiếu META_ACCESS_TOKEN trong .env", file=sys.stderr)
        return 1
    client = MetaGraphClient(
        graph_base_url=cfg.meta_graph_base_url,
        graph_version=cfg.meta_graph_version,
    )
    info = client.verify_page_token(cfg.meta_access_token, cfg.meta_page_id)
    print(json.dumps({"ok": True, **info}, ensure_ascii=False, indent=2))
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

            engine = FanpageEngine(cur_cfg, cur_db)
            cycle_res = {}
            try:
                cycle_res = engine.process_poll_cycle()
                maybe_send_scheduled_report(cur_cfg, cur_db)
            except Exception as exc:
                cur_db.log_activity("ERROR", "run_loop_error", str(exc))
                cycle_res = {"error": str(exc)}
            write_heartbeat(cur_cfg.app_root, cycle_res)
            time.sleep(max(5, cur_cfg.poll_interval_seconds))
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
    sub.add_parser("start-worker")
    sub.add_parser("stop-worker")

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
