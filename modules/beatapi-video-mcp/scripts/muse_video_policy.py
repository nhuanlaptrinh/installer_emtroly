#!/usr/bin/env python3
"""Offline policy helpers for Muse Video AI operating rules."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from pathlib import Path
from typing import Any


API_BASE = "https://codex.anhlaptrinh.vn/v1"
CREATE_PATH = "/videos/tasks"
QUOTE_PATH = "/videos/quote"
MODELS_PATH = "/videos/models"
STATUS_PATH = "/videos/tasks/{task_id}"
MODEL = "muse-video-2"
ASPECT_RATIO = "9:16"
RESOLUTION = "720p"
DEFAULT_DURATION = 15
MIN_DURATION = 4
MAX_DURATION = 30
SUPPORTED_ASPECTS = ("16:9", "9:16", "1:1", "21:9", "4:3", "3:4")
TRACK_FIRST_CHECK_SECONDS = 600
TRACK_INTERVAL_SECONDS = 600
MAX_RENDER_ATTEMPTS = 4
SCHEDULE_NO_TASK_CLOSE_SECONDS = 1200
SHEET_TITLE = "Phòng Ban AI - Duyệt Video"
SHEET_TAB = "aid_video"
DEFAULT_CHANNEL_STATUS = "PA"
API_KEY_ENV = "TOKEN_CODEX_API_KEY"

PUBLISH_BOTH_PHRASES = (
    "dang luon video",
    "dang video",
    "dang len",
    "dang lai di e",
    "dang di e",
    "dang luon di video e nha",
)

SECRET_RE = re.compile(
    r"(?i)(bearer\s+)[A-Za-z0-9._\-]+|((?:TOKEN_CODEX_API_KEY|BEATAPI_API_KEY)\s*[=:]\s*)\S+"
)


def fold_vi(text: str) -> str:
    normalized = unicodedata.normalize("NFD", text or "")
    stripped = "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")
    stripped = stripped.replace("đ", "d").replace("Đ", "D")
    return re.sub(r"\s+", " ", stripped).strip().lower()


def redact_secrets(text: str) -> str:
    return SECRET_RE.sub(lambda m: (m.group(1) or m.group(2) or "") + "[REDACTED]", text or "")


def resolve_duration(requested: int | None, *, match_voice_length: bool = False, voice_seconds: int | None = None) -> dict[str, Any]:
    if match_voice_length:
        if voice_seconds is None:
            return {"ok": False, "status": "BLOCKED", "error": "Cần độ dài lời đọc khi người dùng yêu cầu tự khớp."}
        duration = int(voice_seconds)
    elif requested is None:
        duration = DEFAULT_DURATION
    else:
        duration = int(requested)
    if duration < MIN_DURATION or duration > MAX_DURATION:
        return {
            "ok": False,
            "status": "BLOCKED",
            "error": f"Muse Video 2 chỉ nhận {MIN_DURATION}-{MAX_DURATION} giây. Không tự đổi thời lượng.",
            "requested": duration,
        }
    return {"ok": True, "duration": duration, "match_voice_length": bool(match_voice_length)}


def resolve_aspect_ratio(requested: str | None) -> dict[str, Any]:
    aspect = (requested or ASPECT_RATIO).strip()
    if aspect not in SUPPORTED_ASPECTS:
        return {
            "ok": False,
            "status": "BLOCKED",
            "error": "Muse Video 2 chỉ nhận tỷ lệ " + ", ".join(SUPPORTED_ASPECTS) + ".",
            "requested": aspect,
        }
    return {"ok": True, "aspect_ratio": aspect}


def build_create_payload(
    prompt: str,
    *,
    duration: int | None = None,
    match_voice_length: bool = False,
    voice_seconds: int | None = None,
    aspect_ratio: str | None = None,
    audio_prompt: str | None = None,
) -> dict[str, Any]:
    resolved = resolve_duration(duration, match_voice_length=match_voice_length, voice_seconds=voice_seconds)
    if not resolved.get("ok"):
        return resolved
    aspect = resolve_aspect_ratio(aspect_ratio)
    if not aspect.get("ok"):
        return aspect
    payload = {
        "model": MODEL,
        "prompt": prompt,
        "resolution": RESOLUTION,
        "aspect_ratio": aspect["aspect_ratio"],
        "duration": resolved["duration"],
    }
    if audio_prompt:
        payload["prompt"] = prompt.rstrip() + " Âm thanh: " + audio_prompt.strip()
    return {"ok": True, "payload": payload}


def build_quote_payload(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "model": payload.get("model") or MODEL,
        "resolution": payload.get("resolution") or RESOLUTION,
        "aspect_ratio": payload.get("aspect_ratio") or ASPECT_RATIO,
        "duration": payload.get("duration") or DEFAULT_DURATION,
    }


def default_visual_prompt(user_request: str, approved_dialogue: str = "") -> str:
    user_request = (user_request or "").strip()
    approved_dialogue = (approved_dialogue or "").strip()
    visual = (
        "Quay như phim quảng bá bất động sản cao cấp. "
        "Có người Việt trưởng thành trông tự nhiên và có nhà, căn hộ hoặc chung cư rõ. "
        "Ít nhất một cảnh thấy cả người và khối nhà. "
        "Sảnh hoặc hành lang sáng, ánh sáng ban ngày mềm, màu ấm, máy quay chậm. "
        "MC là tùy chọn; không có MC thì vẫn phải có người và nhà. "
        "Không chữ, logo, phụ đề hoặc hiệu ứng mạnh trên hình. "
        "Cảnh AI chỉ là minh họa, không mô tả như hiện trạng, tiến độ hoặc bàn giao thật."
    )
    parts = [visual]
    if user_request:
        parts.append("Yêu cầu riêng của người dùng được ưu tiên: " + user_request)
    if approved_dialogue:
        parts.append("Giữ nguyên lời thoại đã duyệt: " + approved_dialogue)
    return " ".join(parts)


def classify_publish_command(text: str, *, chat_type: str, replied_to_mp4: bool = False, has_group_screenshot: bool = False) -> dict[str, Any]:
    raw = (text or "").strip()
    folded = fold_vi(raw)
    chat = (chat_type or "").strip().lower()
    if not folded:
        return {"publish": False, "reason": "empty"}
    if folded in {"dang", "/dang"}:
        return {"publish": False, "reason": "bare-dang"}
    if any(token in folded for token in ("khong dang", "dung dang", "chua dang", "dung dang bai")):
        return {"publish": False, "reason": "negation"}
    if "?" in raw or folded.startswith(("co dang", "dang khong", "dang chua", "nen dang")):
        return {"publish": False, "reason": "question"}
    if any(token in folded for token in ("vi du", "mo phong", "gia su", "hen gio", "len lich", "schedule")):
        return {"publish": False, "reason": "example-or-schedule"}
    if chat in {"private", "dm"} and has_group_screenshot and not replied_to_mp4:
        return {"publish": False, "reason": "private-screenshot-not-enough"}
    if chat in {"private", "dm"} and not replied_to_mp4:
        return {"publish": False, "reason": "private-needs-mp4-reply"}

    wants_facebook = "facebook" in folded or re.search(r"\bfb\b", folded) is not None
    wants_youtube = "youtube" in folded or re.search(r"\byt\b", folded) is not None
    matched_both = any(phrase in folded for phrase in PUBLISH_BOTH_PHRASES)
    if not matched_both and not ((wants_facebook or wants_youtube) and "dang" in folded):
        return {"publish": False, "reason": "not-a-publish-command"}

    if wants_facebook and not wants_youtube:
        channels = ["facebook"]
    elif wants_youtube and not wants_facebook:
        channels = ["youtube"]
    else:
        channels = ["facebook", "youtube"]
    return {
        "publish": True,
        "channels": channels,
        "use_latest_group_preview": chat in {"group", "supergroup"},
        "require_mp4_reply": chat in {"private", "dm"},
    }


def decide_render_retry(*, attempt: int, muse_failed: bool, retryable: bool, error_kind: str) -> dict[str, Any]:
    kind = (error_kind or "").strip().lower()
    if kind in {"network", "telegram", "download", "sheet", "timeout"}:
        return {"retry": False, "create_new": False, "reason": "non-render-error"}
    if not muse_failed or not retryable:
        return {"retry": False, "create_new": False, "reason": "not-retryable-render-failure"}
    if attempt >= MAX_RENDER_ATTEMPTS:
        return {"retry": False, "create_new": False, "reason": "max-attempts"}
    return {"retry": True, "create_new": True, "keep_same_params": True, "next_attempt": attempt + 1}


def decide_existing_task(task_id: str | None) -> dict[str, Any]:
    task_id = (task_id or "").strip()
    if task_id:
        return {"continue_task_id": task_id, "create_new": False}
    return {"continue_task_id": "", "create_new": True}


def decide_schedule_job(*, task_id: str | None, age_seconds: int, duplicate_of_task_id: str | None = None) -> dict[str, Any]:
    if (duplicate_of_task_id or "").strip():
        return {"close": True, "remind": False, "reason": "duplicate-job-with-task-id"}
    if not (task_id or "").strip() and int(age_seconds) > SCHEDULE_NO_TASK_CLOSE_SECONDS:
        return {"close": True, "remind": False, "reason": "schedule-without-task-id-over-20-min"}
    return {
        "close": False,
        "auto_approve_cost": False,
        "auto_publish": False,
        "continue_task_id": (task_id or "").strip(),
    }


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_sheet_row(
    *,
    filename: str,
    task_id: str,
    sha256: str,
    duration_seconds: int,
    size_bytes: int,
    title: str,
    caption: str,
    content_id: str,
    facebook_status: str = DEFAULT_CHANNEL_STATUS,
    youtube_status: str = DEFAULT_CHANNEL_STATUS,
) -> dict[str, Any]:
    return {
        "filename": filename,
        "task_id": task_id,
        "sha256": sha256,
        "duration_seconds": int(duration_seconds),
        "size_bytes": int(size_bytes),
        "title": title,
        "caption": caption,
        "content_id": content_id,
        "facebook": facebook_status or DEFAULT_CHANNEL_STATUS,
        "youtube": youtube_status or DEFAULT_CHANNEL_STATUS,
        "sheet_title": SHEET_TITLE,
        "tab": SHEET_TAB,
        "publish": False,
    }


def verify_sheet_write(expected: dict[str, Any], reread_row: dict[str, Any] | None, row_number: int | None) -> dict[str, Any]:
    if not reread_row or not row_number or int(row_number) < 1:
        return {"ok": False, "saved": False, "error": "Chưa đọc lại được dòng Sheet."}
    keys = ("filename", "task_id", "sha256", "duration_seconds", "size_bytes", "title", "caption", "content_id", "facebook", "youtube")
    mismatches = [key for key in keys if str(reread_row.get(key, "")) != str(expected.get(key, ""))]
    if mismatches:
        return {"ok": False, "saved": False, "error": "Sheet đọc lại không khớp.", "mismatches": mismatches}
    return {"ok": True, "saved": True, "row_number": int(row_number)}


def publish_success_report(channel_urls: dict[str, str]) -> dict[str, Any]:
    missing = [channel for channel, url in channel_urls.items() if not str(url or "").startswith(("http://", "https://"))]
    if missing or not channel_urls:
        return {"ok": False, "published": False, "reconcile": True, "missing": missing}
    return {"ok": True, "published": True, "urls": dict(channel_urls)}


def _print(payload: dict[str, Any]) -> None:
    import json
    import sys

    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Offline Muse Video AI operating-rule helpers.")
    sub = parser.add_subparsers(dest="command", required=True)

    duration = sub.add_parser("duration")
    duration.add_argument("--requested", type=int)
    duration.add_argument("--match-voice-length", action="store_true")
    duration.add_argument("--voice-seconds", type=int)

    visual = sub.add_parser("visual")
    visual.add_argument("--request", default="")
    visual.add_argument("--dialogue", default="")

    classify = sub.add_parser("classify")
    classify.add_argument("--text", required=True)
    classify.add_argument("--chat-type", required=True)
    classify.add_argument("--replied-to-mp4", action="store_true")
    classify.add_argument("--has-group-screenshot", action="store_true")

    retry = sub.add_parser("retry")
    retry.add_argument("--attempt", type=int, required=True)
    retry.add_argument("--muse-failed", action="store_true")
    retry.add_argument("--retryable", action="store_true")
    retry.add_argument("--error-kind", required=True)

    existing = sub.add_parser("existing-task")
    existing.add_argument("--task-id", default="")

    schedule = sub.add_parser("schedule")
    schedule.add_argument("--task-id", default="")
    schedule.add_argument("--age-seconds", type=int, required=True)
    schedule.add_argument("--duplicate-of-task-id", default="")

    args = parser.parse_args(argv)
    if args.command == "duration":
        _print(resolve_duration(args.requested, match_voice_length=args.match_voice_length, voice_seconds=args.voice_seconds))
    elif args.command == "visual":
        _print({"ok": True, "prompt": default_visual_prompt(args.request, args.dialogue)})
    elif args.command == "classify":
        _print(
            classify_publish_command(
                args.text,
                chat_type=args.chat_type,
                replied_to_mp4=args.replied_to_mp4,
                has_group_screenshot=args.has_group_screenshot,
            )
        )
    elif args.command == "retry":
        _print(
            decide_render_retry(
                attempt=args.attempt,
                muse_failed=args.muse_failed,
                retryable=args.retryable,
                error_kind=args.error_kind,
            )
        )
    elif args.command == "existing-task":
        _print(decide_existing_task(args.task_id))
    else:
        _print(
            decide_schedule_job(
                task_id=args.task_id,
                age_seconds=args.age_seconds,
                duplicate_of_task_id=args.duplicate_of_task_id,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
