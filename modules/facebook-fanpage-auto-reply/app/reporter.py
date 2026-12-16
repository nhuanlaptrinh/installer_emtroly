# -*- coding: utf-8 -*-
"""Daily Markdown/CSV report generator and Telegram Owner notifier."""

from __future__ import annotations

import csv
import json
import re
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import AppConfig, discover_telegram_owners
from .database import FanpageDatabase


STOPWORDS = {
    "cho", "hỏi", "mình", "shop", "page", "bên", "này", "bao", "nhiêu", "giá",
    "với", "nhé", "không", "được", "như", "nào", "anh", "chị", "của", "tư", "vấn",
}


def current_local_dt(tz_offset_hours: float = 7.0) -> datetime:
    return datetime.now(timezone(timedelta(hours=tz_offset_hours)))


def send_telegram_text(token: str, owners: list[str], text: str) -> int:
    if not token or not owners:
        return 0
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    sent = 0
    for oid in owners:
        try:
            body = json.dumps(
                {"chat_id": oid, "text": text, "disable_web_page_preview": True},
                ensure_ascii=False,
            ).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=body,
                headers={"Content-Type": "application/json; charset=utf-8"},
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                resp.read(65536)
            sent += 1
        except Exception:
            pass
    return sent


def generate_daily_report(
    config: AppConfig,
    db: FanpageDatabase,
    *,
    report_date: str | None = None,
    send_telegram: bool = False,
) -> dict[str, Any]:
    local_now = current_local_dt(config.timezone_offset_hours)
    target_date = report_date or local_now.strftime("%Y-%m-%d")
    events = db.get_events_for_date(target_date, config.timezone_offset_hours)

    comments_replied = sum(1 for e in events if e["channel"] == "comment" and e["status"] == "replied")
    comments_dry_run = sum(1 for e in events if e["channel"] == "comment" and e["status"] == "dry_run")
    inbox_replied = sum(1 for e in events if e["channel"] == "inbox" and e["status"] == "replied")
    inbox_dry_run = sum(1 for e in events if e["channel"] == "inbox" and e["status"] == "dry_run")
    inbox_paused = sum(1 for e in events if e["channel"] == "inbox" and e["status"] == "paused")
    human_takeovers = sum(1 for e in events if e["channel"] == "inbox_staff")
    failed_count = sum(1 for e in events if e["status"] == "failed")

    keyword_counter: Counter[str] = Counter()
    for ev in events:
        if ev["channel"] not in {"comment", "inbox"}:
            continue
        for tok in re.findall(r"[\w\u00C0-\u1EF9]{3,}", str(ev.get("inbound_text") or "").lower()):
            if tok not in STOPWORDS and not tok.isdigit():
                keyword_counter[tok] += 1

    top_keywords = [{"keyword": k, "count": v} for k, v in keyword_counter.most_common(8)]
    summary = {
        "report_date": target_date,
        "page_name": config.brand_name,
        "page_id": config.meta_page_id,
        "total_events": len(events),
        "comments_replied": comments_replied,
        "comments_dry_run": comments_dry_run,
        "inbox_replied": inbox_replied,
        "inbox_dry_run": inbox_dry_run,
        "inbox_paused": inbox_paused,
        "human_takeovers": human_takeovers,
        "failed": failed_count,
        "top_keywords": top_keywords,
    }

    config.reports_dir.mkdir(parents=True, exist_ok=True)
    md_path = config.reports_dir / f"report-{target_date}.md"
    csv_path = config.reports_dir / f"report-{target_date}.csv"

    kw_lines = "\n".join(f"- `{item['keyword']}`: {item['count']} lượt" for item in top_keywords) or "- (Chưa có dữ liệu từ khóa)"
    md_text = (
        f"# Báo cáo Chăm Sóc Fanpage AI — {target_date}\n\n"
        f"- **Fanpage**: {config.brand_name} (`{config.meta_page_id or 'chưa gắn ID'}`)\n"
        f"- **Bình luận đã trả lời**: {comments_replied} (xem trước: {comments_dry_run})\n"
        f"- **Inbox đã trả lời**: {inbox_replied} (xem trước: {inbox_dry_run})\n"
        f"- **Inbox nhường nhân viên (tạm dừng)**: {inbox_paused}\n"
        f"- **Số lần nhân viên tiếp quản**: {human_takeovers}\n"
        f"- **Lỗi gửi API**: {failed_count}\n\n"
        f"## Từ khóa khách quan tâm nhiều\n{kw_lines}\n"
    )
    md_path.write_text(md_text, encoding="utf-8", newline="\n")

    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["Thời gian (UTC)", "Kênh", "Mã khách ẩn danh", "Trạng thái", "Chế độ thử", "Nội dung khách", "Phản hồi AI", "Lỗi"])
        for ev in events:
            writer.writerow([
                ev.get("created_at", ""),
                ev.get("channel", ""),
                ev.get("user_hash", ""),
                ev.get("status", ""),
                "Có" if ev.get("dry_run") else "Không",
                ev.get("inbound_text", ""),
                ev.get("reply_text", ""),
                ev.get("error", ""),
            ])

    tg_sent = False
    if send_telegram:
        token, owners = discover_telegram_owners()
        if token and owners:
            kw_short = ", ".join(f"{x['keyword']} ({x['count']})" for x in top_keywords[:5]) or "chưa có"
            tg_msg = (
                f"📊 Báo cáo Chăm Sóc Fanpage AI ({target_date})\n"
                f"• Fanpage: {config.brand_name}\n"
                f"• Bình luận: {comments_replied} đã trả lời (thử: {comments_dry_run})\n"
                f"• Inbox: {inbox_replied} đã trả lời (thử: {inbox_dry_run}, nhường nhân viên: {inbox_paused})\n"
                f"• Nhân viên tiếp quản: {human_takeovers} lượt | Lỗi: {failed_count}\n"
                f"• Chủ đề nổi bật: {kw_short}"
            )
            tg_sent = send_telegram_text(token, owners, tg_msg) > 0

    db.save_daily_report(
        report_date=target_date,
        summary=summary,
        markdown_path=str(md_path),
        csv_path=str(csv_path),
        sent_telegram=tg_sent,
    )
    return {
        "summary": summary,
        "markdown_path": str(md_path),
        "csv_path": str(csv_path),
        "sent_telegram": tg_sent,
    }


def maybe_send_scheduled_report(config: AppConfig, db: FanpageDatabase) -> bool:
    if not config.daily_report_telegram:
        return False
    local_now = current_local_dt(config.timezone_offset_hours)
    today_str = local_now.strftime("%Y-%m-%d")
    existing = db.get_daily_report(today_str)
    if existing and existing.get("sent_telegram"):
        return False
    try:
        hh_str, mm_str = (config.daily_report_time or "21:00").split(":", 1)
        target_minutes = int(hh_str) * 60 + int(mm_str)
    except ValueError:
        target_minutes = 21 * 60
    now_minutes = local_now.hour * 60 + local_now.minute
    if now_minutes < target_minutes:
        return False
    res = generate_daily_report(config, db, report_date=today_str, send_telegram=True)
    return bool(res.get("sent_telegram"))
