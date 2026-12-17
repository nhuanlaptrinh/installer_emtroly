# -*- coding: utf-8 -*-
"""Per-customer daily Markdown/CSV report generator, knowledge-gap detector, and instant Hot Lead Telegram notifier."""

from __future__ import annotations

from collections import Counter
import csv
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
from typing import Any
import urllib.request
import uuid

from .config import AppConfig, discover_telegram_owners
from .database import FanpageDatabase, parse_iso


STOPWORDS = {
    "cho", "hỏi", "mình", "shop", "page", "bên", "này", "bao", "nhiêu", "giá",
    "với", "nhé", "không", "được", "như", "nào", "anh", "chị", "của", "tư", "vấn",
}

PHONE_EXTRACT_RE = re.compile(r"(?<!\d)(?:\+?84|0)(?:[\s.\-]?\d){8,10}(?!\d)")

KNOWLEDGE_GAP_PHRASES = (
    "chưa có thông tin",
    "không có thông tin",
    "chưa thể xác nhận",
    "ngoài phạm vi tài liệu",
    "ngoài kho tri thức",
    "hiện trợ lý đang bận",
    "chưa rõ thông tin",
)


def extract_phone_numbers(text: str) -> list[str]:
    if not text:
        return []
    found: list[str] = []
    for m in PHONE_EXTRACT_RE.finditer(text):
        cleaned = re.sub(r"[\s.\-]+", "", m.group(0))
        if cleaned and cleaned not in found:
            found.append(cleaned)
    return found


def is_knowledge_gap_reply(reply_text: str) -> bool:
    low = (reply_text or "").lower()
    return any(p in low for p in KNOWLEDGE_GAP_PHRASES)


def current_local_dt(tz_offset_hours: float = 7.0) -> datetime:
    return datetime.now(timezone(timedelta(hours=tz_offset_hours)))


def _format_local_time(iso_str: str, tz_offset_hours: float = 7.0) -> str:
    dt = parse_iso(iso_str)
    if not dt:
        return str(iso_str or "")[:19]
    tz = timezone(timedelta(hours=tz_offset_hours))
    return dt.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S")


def send_telegram_text(token: str, owners: list[str], text: str) -> int:
    if not token or not owners or os.environ.get("EMTROLY_DISABLE_TELEGRAM_NOTICE", "").strip() == "1":
        return 0
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    sent = 0
    for oid in owners:
        try:
            body = json.dumps(
                {"chat_id": oid, "text": text[:3900], "disable_web_page_preview": True},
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


def send_telegram_document(token: str, owners: list[str], file_path: Path, caption: str = "") -> int:
    if (
        not token
        or not owners
        or not file_path.is_file()
        or os.environ.get("EMTROLY_DISABLE_TELEGRAM_NOTICE", "").strip() == "1"
    ):
        return 0
    url = f"https://api.telegram.org/bot{token}/sendDocument"
    raw_file = file_path.read_bytes()
    sent = 0
    for oid in owners:
        try:
            boundary = f"----EmTroLyReport{uuid.uuid4().hex}"
            parts: list[bytes] = []
            for k, v in (("chat_id", str(oid)), ("caption", caption[:950])):
                if not v:
                    continue
                parts.append(
                    f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8")
                )
            parts.append(
                (
                    f"--{boundary}\r\n"
                    f"Content-Disposition: form-data; name=\"document\"; filename=\"{file_path.name}\"\r\n"
                    "Content-Type: text/csv; charset=utf-8\r\n\r\n"
                ).encode("utf-8")
                + raw_file
                + f"\r\n--{boundary}--\r\n".encode("utf-8")
            )
            body = b"".join(parts)
            req = urllib.request.Request(
                url,
                data=body,
                headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                resp.read(65536)
            sent += 1
        except Exception:
            pass
    return sent


def send_hot_lead_alert(
    config: AppConfig,
    *,
    channel: str,
    customer_name: str,
    user_hash: str,
    phones: list[str],
    inbound_text: str,
    reply_text: str,
    hidden_comment: bool = False,
) -> bool:
    if not phones or not config.hot_lead_telegram_alert:
        return False
    token, owners = discover_telegram_owners()
    if not token or not owners:
        return False
    ch_label = "Bình luận bài viết" + (" (Đã tự ẩn SĐT chống cướp khách)" if hidden_comment else "") if channel == "comment" else "Hộp thư Messenger"
    cname = (customer_name or "").strip() or "Khách Fanpage"
    msg = (
        f"🔥 KHÁCH NÓNG ĐỂ LẠI SĐT TRÊN FANPAGE!\n"
        f"• Fanpage: {config.brand_name}\n"
        f"• Khách hàng: {cname} ({user_hash})\n"
        f"• Kênh: {ch_label}\n"
        f"• SĐT / Zalo: {', '.join(phones)}\n"
        f"• Khách nhắn: \"{(inbound_text or '').strip()[:280]}\"\n"
        f"• AI đã đáp: \"{(reply_text or '').strip()[:240]}\""
    )
    return send_telegram_text(token, owners, msg) > 0


def send_mood_escalation_alert(
    config: AppConfig,
    *,
    channel: str,
    customer_name: str,
    user_hash: str,
    thread_id: str,
    matched_phrase: str,
    category: str,
    inbound_text: str,
    apology_reply: str,
    known_phones: list[str] | None = None,
) -> bool:
    if not config.mood_guard_enabled:
        return False
    token, owners = discover_telegram_owners()
    if not token or not owners:
        return False
    ch_label = "Bình luận bài viết" if channel == "comment" else "Hộp thư Messenger"
    cname = (customer_name or "").strip() or "Khách Fanpage"
    phone_line = f"• SĐT đã biết: {', '.join(known_phones)}\n" if known_phones else ""
    msg = (
        f"🚨 KHÁCH ĐANG BỨC XÚC / KHIẾU NẠI — CẦN NGƯỜI HỖ TRỢ NGAY!\n"
        f"• Fanpage: {config.brand_name}\n"
        f"• Khách hàng: {cname} ({user_hash})\n"
        f"{phone_line}"
        f"• Kênh: {ch_label} (Mã luồng: {thread_id})\n"
        f"• Tín hiệu cảm xúc: {category} (\"{matched_phrase}\")\n"
        f"• Khách nhắn: \"{(inbound_text or '').strip()[:300]}\"\n"
        f"• Bot đã xin lỗi khéo: \"{(apology_reply or '').strip()[:240]}\"\n"
        f"⏸️ Đã tự động TẠM DỪNG AI {config.human_pause_minutes} phút ở luồng này để Quản lý trực tiếp xử lý."
    )
    return send_telegram_text(token, owners, msg) > 0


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
    mood_escalations = sum(1 for e in events if str(e.get("error") or "").startswith("mood_guard:"))
    failed_count = sum(1 for e in events if e["status"] == "failed")

    keyword_counter: Counter[str] = Counter()
    customers_map: dict[str, dict[str, Any]] = {}
    hot_leads: list[dict[str, str]] = []
    knowledge_gaps: list[dict[str, str]] = []

    for ev in events:
        ch = str(ev.get("channel") or "")
        uhash = str(ev.get("user_hash") or "unknown")
        uname = str(ev.get("user_name") or "").strip()
        inbound = str(ev.get("inbound_text") or "").strip()
        reply = str(ev.get("reply_text") or "").strip()
        local_ts = _format_local_time(str(ev.get("created_at") or ""), config.timezone_offset_hours)

        if ch == "inbox_staff":
            if uhash in customers_map:
                customers_map[uhash]["staff_takeover"] = True
            continue
        if ch not in {"comment", "inbox"}:
            continue

        for tok in re.findall(r"[\w\u00C0-\u1EF9]{3,}", inbound.lower()):
            if tok not in STOPWORDS and not tok.isdigit():
                keyword_counter[tok] += 1

        cust = customers_map.setdefault(
            uhash,
            {
                "user_hash": uhash,
                "customer_name": uname or f"Khách ({uhash})",
                "channels": [],
                "turns": 0,
                "phones": [],
                "staff_takeover": False,
                "mood_escalated": False,
                "interactions": [],
            },
        )
        if str(ev.get("error") or "").startswith("mood_guard:"):
            cust["mood_escalated"] = True
        if uname and (cust["customer_name"].startswith("Khách (") or not cust["customer_name"]):
            cust["customer_name"] = uname
        ch_vi = "Bình luận" if ch == "comment" else "Inbox"
        if ch_vi not in cust["channels"]:
            cust["channels"].append(ch_vi)
        cust["turns"] += 1

        phones = extract_phone_numbers(inbound)
        for ph in phones:
            if ph not in cust["phones"]:
                cust["phones"].append(ph)
                hot_leads.append(
                    {
                        "time": local_ts,
                        "customer_name": cust["customer_name"],
                        "user_hash": uhash,
                        "channel": ch_vi,
                        "phone": ph,
                        "question": inbound[:180],
                    }
                )

        is_gap = is_knowledge_gap_reply(reply)
        if is_gap and inbound:
            knowledge_gaps.append(
                {
                    "time": local_ts,
                    "customer_name": cust["customer_name"],
                    "channel": ch_vi,
                    "question": inbound[:220],
                }
            )

        cust["interactions"].append(
            {
                "time": local_ts,
                "channel": ch_vi,
                "question": inbound,
                "reply": reply,
                "status": str(ev.get("status") or ""),
                "is_gap": is_gap,
            }
        )

    customers_list = list(customers_map.values())
    top_keywords = [{"keyword": k, "count": v} for k, v in keyword_counter.most_common(8)]
    summary = {
        "report_date": target_date,
        "page_name": config.brand_name,
        "page_id": config.meta_page_id,
        "total_events": len(events),
        "unique_customers": len(customers_list),
        "hot_leads_count": len(hot_leads),
        "knowledge_gaps_count": len(knowledge_gaps),
        "comments_replied": comments_replied,
        "comments_dry_run": comments_dry_run,
        "inbox_replied": inbox_replied,
        "inbox_dry_run": inbox_dry_run,
        "inbox_paused": inbox_paused,
        "human_takeovers": human_takeovers,
        "mood_escalations": mood_escalations,
        "failed": failed_count,
        "top_keywords": top_keywords,
        "hot_leads": hot_leads[:20],
        "knowledge_gaps": knowledge_gaps[:20],
    }

    config.reports_dir.mkdir(parents=True, exist_ok=True)
    md_path = config.reports_dir / f"report-{target_date}.md"
    csv_path = config.reports_dir / f"report-{target_date}.csv"

    kw_lines = "\n".join(f"- `{item['keyword']}`: {item['count']} lượt" for item in top_keywords) or "- (Chưa có dữ liệu từ khóa)"

    lead_lines = (
        "\n".join(
            f"- **{ld['customer_name']}** (`{ld['phone']}` · {ld['channel']} lúc {ld['time'][-8:]}): \"{ld['question']}\""
            for ld in hot_leads
        )
        or "- (Chưa có khách để lại SĐT hôm nay)"
    )

    cust_blocks: list[str] = []
    for idx, c in enumerate(customers_list, 1):
        ph_badge = f" · 📞 SĐT: **{', '.join(c['phones'])}**" if c["phones"] else ""
        tk_badge = " · 🤝 Nhân viên đã tiếp quản" if c["staff_takeover"] else ""
        md_badge = " · 🚨 **Cần chăm sóc đặc biệt (Khách bức xúc)**" if c.get("mood_escalated") else ""
        header = (
            f"### {idx}. {c['customer_name']} (`{c['user_hash']}`)\n"
            f"- Kênh: {', '.join(c['channels'])} · Số lượt tương tác: **{c['turns']}**{ph_badge}{tk_badge}{md_badge}"
        )
        turn_lines = [
            f"  - `[{it['time'][-8:]} · {it['channel']}]` **Khách**: {it['question'][:200]}\n"
            f"    ↳ **AI**: {it['reply'][:220]}"
            for it in c["interactions"][:10]
        ]
        cust_blocks.append(header + "\n" + "\n".join(turn_lines))
    customers_section = "\n\n".join(cust_blocks) or "- (Chưa có tương tác khách hàng trong ngày)"

    gap_lines = (
        "\n".join(
            f"- [{g['channel']} · {g['customer_name']}]: **\"{g['question']}\"**"
            for g in knowledge_gaps
        )
        or "- (Tất cả câu hỏi hôm nay đều đã có thông tin trong Kho tri thức)"
    )

    md_text = (
        f"# Báo cáo Chăm Sóc Fanpage AI — {target_date}\n\n"
        f"- **Fanpage**: {config.brand_name} (`{config.meta_page_id or 'chưa gắn ID'}`)\n"
        f"- **Tổng số khách hàng độc lập**: **{len(customers_list)} khách**\n"
        f"- **Khách để lại SĐT / Zalo**: **{len(hot_leads)} lượt**\n"
        f"- **Bình luận đã trả lời**: {comments_replied} (xem trước: {comments_dry_run})\n"
        f"- **Inbox đã trả lời**: {inbox_replied} (xem trước: {inbox_dry_run})\n"
        f"- **Inbox nhường nhân viên (tạm dừng)**: {inbox_paused} · **Nhân viên tiếp quản**: {human_takeovers}\n"
        f"- **Câu hỏi mới chưa có trong Kho tri thức**: {len(knowledge_gaps)} · **Lỗi API**: {failed_count}\n\n"
        f"## 🔥 Khách hàng để lại Số điện thoại hôm nay\n{lead_lines}\n\n"
        f"## 👥 Chi tiết gom theo từng Khách hàng ({len(customers_list)} khách)\n{customers_section}\n\n"
        f"## ❓ Câu hỏi mới chưa có trong Kho tri thức (Gợi ý bổ sung vào Sheet / Workspace)\n{gap_lines}\n\n"
        f"## 🔎 Từ khóa khách quan tâm nhiều\n{kw_lines}\n"
    )
    md_path.write_text(md_text, encoding="utf-8", newline="\n")

    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow([
            "Thời gian (Giờ VN)",
            "Tên khách hàng",
            "Mã khách",
            "Kênh",
            "SĐT khách để lại",
            "Cần bổ sung tri thức",
            "Trạng thái",
            "Nội dung khách hỏi",
            "Phản hồi của AI",
            "Ghi chú / Lỗi",
        ])
        for ev in events:
            ch = str(ev.get("channel") or "")
            inbound = str(ev.get("inbound_text") or "")
            reply = str(ev.get("reply_text") or "")
            phones = ", ".join(extract_phone_numbers(inbound))
            gap_flag = "Cần bổ sung" if ch in {"comment", "inbox"} and is_knowledge_gap_reply(reply) else ""
            uname = str(ev.get("user_name") or "").strip() or f"Khách ({ev.get('user_hash', '')})"
            ch_vi = "Bình luận" if ch == "comment" else ("Inbox" if ch == "inbox" else "Nhân viên tiếp quản")
            writer.writerow([
                _format_local_time(str(ev.get("created_at") or ""), config.timezone_offset_hours),
                uname,
                ev.get("user_hash", ""),
                ch_vi,
                phones,
                gap_flag,
                ev.get("status", ""),
                inbound,
                reply,
                ev.get("error", ""),
            ])

    tg_sent = False
    if send_telegram:
        token, owners = discover_telegram_owners()
        if token and owners:
            kw_short = ", ".join(f"{x['keyword']} ({x['count']})" for x in top_keywords[:5]) or "chưa có"
            cust_lines_tg = []
            for idx, c in enumerate(customers_list[:10], 1):
                ph_str = f" | 📞 {', '.join(c['phones'])}" if c["phones"] else ""
                sample_q = c["interactions"][-1]["question"][:75] if c["interactions"] else ""
                cust_lines_tg.append(f"  {idx}. {c['customer_name']} ({', '.join(c['channels'])}, {c['turns']} câu{ph_str}): \"{sample_q}\"")
            cust_summary_tg = "\n".join(cust_lines_tg) or "  (Chưa có khách tương tác hôm nay)"
            gap_summary_tg = ""
            if knowledge_gaps:
                gap_items = "\n".join(f"  • \"{g['question'][:85]}\"" for g in knowledge_gaps[:5])
                gap_summary_tg = f"\n\n❓ Câu hỏi mới cần bổ sung tri thức ({len(knowledge_gaps)}):\n{gap_items}"

            tg_msg = (
                f"📊 BÁO CÁO FANPAGE THEO KHÁCH HÀNG ({target_date})\n"
                f"• Fanpage: {config.brand_name}\n"
                f"• Tổng khách độc lập: {len(customers_list)} khách (Để lại SĐT: {len(hot_leads)})\n"
                f"• Bình luận đã trả lời: {comments_replied} · Inbox đã trả lời: {inbox_replied}\n"
                f"• Nhân viên tiếp quản: {human_takeovers} lượt · Lỗi: {failed_count}\n"
                f"• Từ khóa nổi bật: {kw_short}\n\n"
                f"👥 Tóm tắt từng khách hàng:\n{cust_summary_tg}"
                f"{gap_summary_tg}"
            )
            tg_sent = send_telegram_text(token, owners, tg_msg) > 0
            if len(events) > 0:
                send_telegram_document(
                    token,
                    owners,
                    csv_path,
                    caption=f"📎 File Excel chi tiết từng khách Fanpage {config.brand_name} ({target_date})",
                )

    db.save_daily_report(
        report_date=target_date,
        summary=summary,
        markdown_path=str(md_path),
        csv_path=str(csv_path),
        sent_telegram=tg_sent,
    )
    return {
        "report_date": target_date,
        "summary": summary,
        "unique_customers": len(customers_list),
        "hot_leads": hot_leads[:20],
        "knowledge_gaps": knowledge_gaps[:20],
        "customers": [
            {
                "customer_name": c["customer_name"],
                "user_hash": c["user_hash"],
                "channels": c["channels"],
                "turns": c["turns"],
                "phones": c["phones"],
                "last_question": c["interactions"][-1]["question"][:120] if c["interactions"] else "",
            }
            for c in customers_list[:15]
        ],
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
