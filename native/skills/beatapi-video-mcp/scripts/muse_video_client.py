#!/usr/bin/env python3
"""BeatAPI REST client for Muse Video 2. Reads BEATAPI_API_KEY from the environment only."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import uuid

from muse_video_policy import (
    API_BASE,
    CREATE_PATH,
    MODEL,
    STATUS_PATH,
    build_create_payload,
    default_visual_prompt,
    redact_secrets,
    sha256_file,
)


class MuseVideoError(RuntimeError):
    def __init__(self, message: str, *, status: str = "BLOCKED", retryable: bool = False):
        super().__init__(redact_secrets(message))
        self.status = status
        self.retryable = retryable


def read_api_key() -> str:
    key = (os.environ.get("BEATAPI_API_KEY") or "").strip()
    if not key:
        raise MuseVideoError("Thiếu BEATAPI_API_KEY trong biến bảo mật.", status="BLOCKED")
    return key


def _parse_error_retryable(raw: str) -> bool:
    try:
        parsed = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        return False
    if not isinstance(parsed, dict):
        return False
    error = parsed.get("error") if isinstance(parsed.get("error"), dict) else {}
    if "retryable" in error:
        return bool(error.get("retryable"))
    if "retryable" in parsed:
        return bool(parsed.get("retryable"))
    return False


def _request(method: str, path: str, *, body: dict[str, Any] | None = None, idempotency_key: str | None = None) -> dict[str, Any]:
    headers = {
        "Authorization": f"Bearer {read_api_key()}",
        "Accept": "application/json",
    }
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    req = Request(API_BASE + path, data=data, headers=headers, method=method)
    try:
        with urlopen(req, timeout=60) as resp:
            raw = resp.read().decode("utf-8")
    except HTTPError as exc:
        detail = redact_secrets(exc.read().decode("utf-8", errors="replace")[:500])
        raise MuseVideoError(
            f"BeatAPI HTTP {exc.code}: {detail}",
            status="BLOCKED",
            retryable=_parse_error_retryable(detail),
        ) from None
    except URLError as exc:
        raise MuseVideoError(f"Không kết nối được BeatAPI: {exc.reason}", status="BLOCKED", retryable=False) from None
    try:
        parsed = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        raise MuseVideoError("BeatAPI trả về dữ liệu không phải JSON.", status="BLOCKED") from None
    if not isinstance(parsed, dict):
        raise MuseVideoError("BeatAPI trả về JSON không hợp lệ.", status="BLOCKED")
    return parsed


def media_url_from_task(task: dict[str, Any]) -> str:
    output = task.get("output") if isinstance(task.get("output"), dict) else {}
    media = output.get("media")
    if isinstance(media, list):
        for item in media:
            if isinstance(item, dict) and str(item.get("url") or "").startswith(("http://", "https://")):
                return str(item["url"])
            if isinstance(item, str) and item.startswith(("http://", "https://")):
                return item
    url = str(output.get("url") or "")
    return url if url.startswith(("http://", "https://")) else ""


def create_task(
    prompt: str,
    *,
    duration: int | None = None,
    match_voice_length: bool = False,
    voice_seconds: int | None = None,
    audio_prompt: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    built = build_create_payload(
        prompt,
        duration=duration,
        match_voice_length=match_voice_length,
        voice_seconds=voice_seconds,
        audio_prompt=audio_prompt,
    )
    if not built.get("ok"):
        raise MuseVideoError(str(built.get("error") or "Không tạo được payload Muse."), status="BLOCKED")
    payload = built["payload"]
    if payload.get("model") != MODEL:
        raise MuseVideoError("Chỉ được gọi model muse-video-2.", status="BLOCKED")
    response = _request("POST", CREATE_PATH, body=payload, idempotency_key=idempotency_key or str(uuid.uuid4()))
    data = response.get("data") if isinstance(response.get("data"), dict) else response
    task_id = str(data.get("id") or data.get("task_id") or "").strip()
    if not task_id:
        raise MuseVideoError("BeatAPI không trả mã task.", status="BLOCKED")
    return {
        "ok": True,
        "task_id": task_id,
        "payload": payload,
        "raw": {"id": task_id, "status": data.get("status"), "poll_after_seconds": data.get("poll_after_seconds")},
    }


def get_task(task_id: str) -> dict[str, Any]:
    task_id = (task_id or "").strip()
    if not task_id:
        raise MuseVideoError("Thiếu mã task.", status="BLOCKED")
    response = _request("GET", STATUS_PATH.format(task_id=task_id))
    data = response.get("data") if isinstance(response.get("data"), dict) else response
    error = data.get("error") if isinstance(data.get("error"), dict) else {}
    retryable = data.get("retryable")
    if retryable is None:
        retryable = error.get("retryable")
    return {
        "ok": True,
        "task_id": task_id,
        "status": str(data.get("status") or ""),
        "retryable": bool(retryable),
        "error_code": data.get("error_code") or error.get("code"),
        "error_message": data.get("error_message") or error.get("message"),
        "output": data.get("output") or {},
        "media_url": media_url_from_task(data),
        "poll_after_seconds": data.get("poll_after_seconds"),
        "duration_seconds": data.get("duration") or (data.get("usage") or {}).get("billable_duration_seconds"),
    }


def download_mp4(url: str, dest: Path) -> dict[str, Any]:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = Request(url, method="GET")
    try:
        with urlopen(req, timeout=120) as resp:
            blob = resp.read()
    except (HTTPError, URLError) as exc:
        raise MuseVideoError(f"Không tải được MP4: {exc}", status="BLOCKED") from None
    if len(blob) < 10_000 or blob[4:8] != b"ftyp":
        raise MuseVideoError("Tệp tải về không phải MP4 hợp lệ.", status="BLOCKED")
    dest.write_bytes(blob)
    return {
        "ok": True,
        "path": str(dest),
        "size_bytes": dest.stat().st_size,
        "sha256": sha256_file(dest),
    }


def _print(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Muse Video 2 REST helper. Reads BEATAPI_API_KEY from the environment.")
    sub = parser.add_subparsers(dest="command", required=True)

    create = sub.add_parser("create")
    create.add_argument("--prompt", required=True)
    create.add_argument("--user-request", default="")
    create.add_argument("--approved-dialogue", default="")
    create.add_argument("--duration", type=int)
    create.add_argument("--match-voice-length", action="store_true")
    create.add_argument("--voice-seconds", type=int)
    create.add_argument("--audio-prompt")
    create.add_argument("--idempotency-key")

    status = sub.add_parser("status")
    status.add_argument("--task-id", required=True)

    download = sub.add_parser("download")
    download.add_argument("--url", required=True)
    download.add_argument("--dest", required=True)

    args = parser.parse_args(argv)
    try:
        if args.command == "create":
            prompt = args.prompt
            if args.user_request or args.approved_dialogue:
                prompt = default_visual_prompt(args.user_request or args.prompt, args.approved_dialogue)
            result = create_task(
                prompt,
                duration=args.duration,
                match_voice_length=args.match_voice_length,
                voice_seconds=args.voice_seconds,
                audio_prompt=args.audio_prompt,
                idempotency_key=args.idempotency_key,
            )
            _print(result)
            return 0
        if args.command == "status":
            _print(get_task(args.task_id))
            return 0
        _print(download_mp4(args.url, Path(args.dest)))
        return 0
    except MuseVideoError as exc:
        _print({"ok": False, "status": exc.status, "retryable": exc.retryable, "error": str(exc)})
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
