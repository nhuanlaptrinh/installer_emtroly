# -*- coding: utf-8 -*-
"""Returning Customer Memory & Mood Guard (empathetic escalation for upset customers)."""

from __future__ import annotations

from datetime import timedelta, timezone
import re
from typing import Any

from .database import parse_iso


NEGATIVE_MOOD_PHRASES: tuple[tuple[str, str], ...] = (
    ("lừa đảo", "Cáo buộc lừa đảo"),
    ("lua dao", "Cáo buộc lừa đảo"),
    ("lùa gà", "Bức xúc uy tín"),
    ("bịp bợm", "Cáo buộc uy tín"),
    ("treo đầu dê", "Khiếu nại chất lượng"),
    ("bóc phốt", "Đe dọa bóc phốt"),
    ("boc phot", "Đe dọa bóc phốt"),
    ("báo công an", "Khiếu nại nghiêm trọng"),
    ("tố cáo", "Khiếu nại nghiêm trọng"),
    ("khiếu nại", "Khiếu nại dịch vụ"),
    ("khieu nai", "Khiếu nại dịch vụ"),
    ("đòi lại tiền", "Yêu cầu hoàn tiền"),
    ("doi lai tien", "Yêu cầu hoàn tiền"),
    ("trả lại tiền", "Yêu cầu hoàn tiền"),
    ("tra lai tien", "Yêu cầu hoàn tiền"),
    ("trả tiền lại", "Yêu cầu hoàn tiền"),
    ("hoàn tiền ngay", "Yêu cầu hoàn tiền gấp"),
    ("yêu cầu hoàn tiền", "Yêu cầu hoàn tiền"),
    ("đòi hoàn tiền", "Yêu cầu hoàn tiền"),
    ("làm ăn kiểu gì", "Bức xúc cách phục vụ"),
    ("lam an kieu gi", "Bức xúc cách phục vụ"),
    ("làm ăn sống nhăn", "Bức xúc cách phục vụ"),
    ("làm ăn chộp giật", "Bức xúc cách phục vụ"),
    ("vô trách nhiệm", "Bức xúc trách nhiệm"),
    ("vo trach nhiem", "Bức xúc trách nhiệm"),
    ("coi thường khách", "Bức xúc thái độ"),
    ("bực mình", "Khách đang bực mình"),
    ("buc minh", "Khách đang bực mình"),
    ("bực cả mình", "Khách đang bực mình"),
    ("tức quá", "Khách đang tức giận"),
    ("điên tiết", "Khách đang tức giận"),
    ("ức chế", "Khách đang ức chế"),
    ("tệ quá", "Chê chất lượng / dịch vụ tệ"),
    ("quá tệ", "Chê chất lượng / dịch vụ tệ"),
    ("dịch vụ tệ", "Chê dịch vụ tệ"),
    ("dở tệ", "Chê chất lượng tệ"),
    ("thất vọng quá", "Khách thất vọng"),
    ("quá thất vọng", "Khách thất vọng"),
    ("thất vọng thật sự", "Khách thất vọng"),
    ("cạch mặt", "Khách thất vọng bỏ đi"),
    ("nhắn mãi không trả lời", "Phàn nàn phản hồi chậm"),
    ("nhắn không thèm trả lời", "Phàn nàn phản hồi chậm"),
    ("gọi mãi không nghe", "Phàn nàn không liên lạc được"),
    ("gọi không nghe máy", "Phàn nàn không liên lạc được"),
    ("thu tiền xong bỏ mặc", "Khiếu nại sau bán hàng"),
    ("chốt đơn xong mất tích", "Khiếu nại sau bán hàng"),
)

_COMPILED_MOOD_PATTERNS: list[tuple[re.Pattern[str], str, str]] = [
    (
        re.compile(rf"(?<!\w){re.escape(phrase)}(?!\w)", re.IGNORECASE | re.UNICODE),
        phrase,
        category,
    )
    for phrase, category in NEGATIVE_MOOD_PHRASES
]


def detect_negative_mood(text: str) -> dict[str, Any]:
    """Detect genuine customer anger, complaint, or escalation signals without false-triggering on polite inquiries."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return {"triggered": False, "matched_phrase": "", "category": ""}

    for pattern, phrase, category in _COMPILED_MOOD_PATTERNS:
        if pattern.search(cleaned):
            return {
                "triggered": True,
                "matched_phrase": phrase,
                "category": category,
            }
    return {"triggered": False, "matched_phrase": "", "category": ""}


def format_apology_reply(template: str, customer_name: str = "") -> str:
    raw_name = (customer_name or "").strip()
    if not raw_name or raw_name.lower().startswith("khách ("):
        honorific = "anh/chị"
    elif re.match(r"(?i)^(anh|chị|chi|bạn|ban|cô|chú|bác)\b", raw_name):
        honorific = raw_name
    else:
        honorific = f"anh/chị {raw_name}"

    base = (template or "").strip()
    if not base:
        base = (
            "Dạ em thành thật xin lỗi {name} vì trải nghiệm chưa tốt này ạ. "
            "Em đã chuyển ngay phản ánh của mình lên Quản lý Fanpage để kiểm tra và trực tiếp liên hệ hỗ trợ mình sớm nhất. "
            "Mong mình thông cảm chờ bên em ít phút nhé ạ!"
        )
    if "{name}" in base:
        return base.replace("{name}", honorific)
    return base


def _fmt_local(iso_str: str, tz_offset_hours: float = 7.0) -> str:
    dt = parse_iso(iso_str)
    if not dt:
        return str(iso_str or "")[:16]
    tz = timezone(timedelta(hours=tz_offset_hours))
    return dt.astimezone(tz).strftime("%d/%m/%Y %H:%M")


def build_returning_customer_prompt(
    memory: dict[str, Any],
    *,
    current_channel: str = "inbox",
    recent_turns: list[dict[str, str]] | None = None,
    tz_offset_hours: float = 7.0,
) -> str:
    """Build compact, natural context block so AI greets returning customers warmly & remembers prior context."""
    if not memory or not memory.get("is_returning"):
        return ""

    known_name = str(memory.get("known_name") or "").strip()
    total_turns = int(memory.get("total_prior_turns") or 0)
    prior_channels = list(memory.get("prior_channels") or [])
    known_phones = list(memory.get("known_phones") or [])
    last_seen = _fmt_local(str(memory.get("last_seen_at") or ""), tz_offset_hours)

    recent_user_texts = {
        str(t.get("content") or "").strip().lower()
        for t in (recent_turns or [])
        if t.get("role") == "user" and str(t.get("content") or "").strip()
    }

    older_pairs: list[str] = []
    for item in memory.get("recent_history") or []:
        q = str(item.get("inbound_text") or "").strip()
        a = str(item.get("reply_text") or "").strip()
        ch = "Bình luận" if item.get("channel") == "comment" else "Inbox"
        ts = _fmt_local(str(item.get("created_at") or ""), tz_offset_hours)
        if not q or q.lower() in recent_user_texts:
            continue
        snippet = f"- [{ts} · {ch}] Khách hỏi: \"{q[:140]}\""
        if a:
            snippet += f" -> AI đã tư vấn: \"{a[:140]}\""
        older_pairs.append(snippet)

    # If every prior message is already in recent_turns AND there are no saved phones or cross-channel turns, skip redundant prompt
    cur_ch_vi = "Bình luận" if current_channel == "comment" else "Inbox"
    has_cross_channel = any(c != cur_ch_vi for c in prior_channels)
    if not older_pairs and not known_phones and not has_cross_channel:
        return ""

    lines = [
        "HỒ SƠ TRÍ NHỚ KHÁCH QUEN (Khách cũ quay lại tương tác):",
        f"- Khách hàng: {known_name or 'Khách quen'} · Đã từng tương tác {total_turns} lượt qua {', '.join(prior_channels) or cur_ch_vi} (lần gần nhất: {last_seen}).",
    ]
    if known_phones:
        lines.append(
            f"- SĐT / Zalo khách ĐÃ ĐỂ LẠI từ lần trước: {', '.join(known_phones)}. "
            "QUY TẮC BẮT BUỘC: TUYỆT ĐỐI KHÔNG xin lại số điện thoại của khách nữa; nếu cần liên hệ hãy nhắc nhẹ bên mình đã ghi nhận số này."
        )
    if older_pairs:
        lines.append("- Nội dung khách từng quan tâm trước đây:")
        lines.extend(older_pairs[-3:])
    lines.append(
        "- Hướng dẫn ứng xử tinh tế: Hãy phản hồi tự nhiên, thân thiện như nhận ra khách quen (nối tiếp mạch chủ đề khách từng hỏi nếu liên quan), tránh chào hỏi máy móc rập khuôn như người lạ."
    )
    return "\n".join(lines)
