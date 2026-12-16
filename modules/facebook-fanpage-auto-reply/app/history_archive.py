# -*- coding: utf-8 -*-
"""Anonymized Markdown conversation archive (never stores raw Facebook PSIDs)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path


def _local_now(tz_offset_hours: float = 7.0) -> datetime:
    return datetime.now(timezone(timedelta(hours=tz_offset_hours)))


def append_conversation_turn(
    history_dir: Path,
    *,
    channel: str,
    user_hash: str,
    role_label: str,
    text: str,
    tz_offset_hours: float = 7.0,
    note: str = "",
) -> Path:
    history_dir.mkdir(parents=True, exist_ok=True)
    now = _local_now(tz_offset_hours)
    day_str = now.strftime("%Y-%m-%d")
    time_str = now.strftime("%H:%M:%S")
    target = history_dir / f"{day_str}.md"

    clean_text = " ".join(str(text or "").splitlines()).strip()
    if not clean_text:
        clean_text = "(tin nhắn không có nội dung văn bản)"

    header_needed = not target.is_file()
    lines: list[str] = []
    if header_needed:
        lines.append(f"# Lịch sử hội thoại Fanpage ({day_str})\n")
    suffix = f" _[{note}]_" if note else ""
    lines.append(f"- `{time_str}` · **{channel}** · `{user_hash}` · **{role_label}**: {clean_text}{suffix}\n")

    with target.open("a", encoding="utf-8", newline="\n") as fh:
        fh.writelines(lines)
    return target
