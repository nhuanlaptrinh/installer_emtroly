#!/usr/bin/env python3
"""Google Sheet driven, idempotent publisher for Facebook, YouTube and TikTok.

The runtime intentionally uses only Python's standard library.  OAuth tokens
are read from the private ``.env`` next to this file and are never printed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import mimetypes
import os
from pathlib import Path
import re
import secrets
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo


APP_ROOT = Path(__file__).resolve().parents[1]
DB_PATH = APP_ROOT / "queue.sqlite3"
ENV_PATH = APP_ROOT / ".env"
LOG_PATH = APP_ROOT / "logs" / "publisher.log"
GRAPH_VERSION = "v27.0"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
SHEETS_BASE = "https://sheets.googleapis.com/v4/spreadsheets"
DEFAULT_TAB = "Lịch đăng"
DEFAULT_TZ = "Asia/Ho_Chi_Minh"
CHANNELS = ("facebook", "youtube", "tiktok")
HEADER_ALIASES = {
    "title": ("tiêu đề", "tieu de", "title", "tiêuđề"),
    "description": ("mô tả", "mo ta", "caption", "nội dung", "noi dung", "ebook"),
    "media": ("file video", "hình ảnh hoặc video", "hinh anh hoac video", "media", "video", "file"),
    "date": ("ngày đăng", "ngay dang", "date", "scheduled date"),
    "time": ("giờ đăng", "gio dang", "time", "scheduled time"),
    "approval": ("trạng thái", "trang thai", "status", "approval", "duyệt"),
    "facebook": ("facebook", "fanpage", "fb"),
    "youtube": ("youtube", "yt", "youtube status"),
    "tiktok": ("tiktok", "tik tok", "top top"),
    "facebook_status": ("facebook trạng thái", "facebook trang thai", "facebook status"),
    "facebook_url": ("facebook url", "facebook link"),
    "facebook_error": ("facebook mã lỗi", "facebook ma loi", "facebook error"),
    "youtube_status": ("youtube trạng thái", "youtube trang thai", "youtube status"),
    "youtube_url": ("youtube url", "youtube link"),
    "youtube_error": ("youtube mã lỗi", "youtube ma loi", "youtube error"),
    "tiktok_status": ("tiktok trạng thái", "tiktok trang thai", "tiktok status"),
    "tiktok_url": ("tiktok url", "tiktok link"),
    "tiktok_error": ("tiktok mã lỗi", "tiktok ma loi", "tiktok error"),
}


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on", "bật", "bat"}


def load_env(path: Path = ENV_PATH) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            try:
                value = json.loads(value) if value[0] == '"' else value[1:-1]
            except ValueError:
                value = value[1:-1]
        values[key.strip()] = value
    return values


def write_env_updates(updates: dict[str, str]) -> None:
    existing = ENV_PATH.read_text(encoding="utf-8") if ENV_PATH.is_file() else ""
    lines = existing.splitlines()
    left = dict(updates)
    result: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in left:
                result.append(f"{key}={left.pop(key)}")
                continue
        result.append(line)
    if left:
        if result and result[-1].strip():
            result.append("")
        result.append("# Publisher runtime settings")
        result.extend(f"{k}={v}" for k, v in left.items())
    tmp = ENV_PATH.with_suffix(".tmp")
    tmp.write_text("\n".join(result).rstrip() + "\n", encoding="utf-8")
    os.replace(tmp, ENV_PATH)
    try:
        os.chmod(ENV_PATH, 0o600)
    except OSError:
        pass


def setup_logging() -> logging.Logger:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("social-publisher")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = logging.FileHandler(LOG_PATH, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
        console = logging.StreamHandler(sys.stderr)
        console.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        logger.addHandler(console)
    return logger


LOGGER = setup_logging()


def redact(text: str) -> str:
    return re.sub(r"(?i)(access_token|refresh_token|client_secret|authorization)([=: ]+)[^,& ]+", r"\1\2[redacted]", text)


def request_json(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    timeout: int = 60,
    expected: tuple[int, ...] = (200, 201, 202, 204),
) -> dict:
    req = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read(32 * 1024 * 1024)
            if response.status not in expected:
                raise RuntimeError(f"HTTP {response.status}")
    except urllib.error.HTTPError as exc:
        raw_error = exc.read(512 * 1024).decode("utf-8", "replace")
        try:
            detail = json.loads(raw_error)
            detail = detail.get("error", detail) if isinstance(detail, dict) else detail
            if isinstance(detail, dict):
                detail = detail.get("message") or detail.get("error_description") or detail
        except ValueError:
            detail = raw_error
        raise RuntimeError(f"HTTP {exc.code}: {redact(str(detail))[:500]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Không kết nối được dịch vụ: {exc.reason}") from exc
    if not raw:
        return {}
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise RuntimeError("Dịch vụ trả về JSON không hợp lệ.") from exc
    return value if isinstance(value, dict) else {}


def form_body(values: dict[str, str]) -> bytes:
    return urllib.parse.urlencode(values).encode("utf-8")


def auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def db_connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    init_db(conn)
    return conn


def init_db(conn: sqlite3.Connection | None = None) -> None:
    own = conn is None
    conn = conn or sqlite3.connect(str(DB_PATH))
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS scheduled_posts (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          sheet_row_id TEXT NOT NULL UNIQUE,
          title TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
          media_path TEXT NOT NULL DEFAULT '', scheduled_at TEXT NOT NULL DEFAULT '',
          approval_state TEXT NOT NULL DEFAULT 'NHAP',
          facebook_enabled INTEGER NOT NULL DEFAULT 0,
          youtube_enabled INTEGER NOT NULL DEFAULT 0,
          tiktok_enabled INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS channel_deliveries (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          post_id INTEGER NOT NULL, channel TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'PENDING', published_url TEXT NOT NULL DEFAULT '',
          error_code TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL,
          UNIQUE(post_id, channel), FOREIGN KEY(post_id) REFERENCES scheduled_posts(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_delivery_status ON channel_deliveries(status, updated_at);
        """
    )
    # Databases created by early releases have the same shape.  Keep migration
    # deliberately additive so an update never loses queued work.
    conn.commit()
    if own:
        conn.close()


def normalize_header(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().lower().replace("đ", "d").replace("Đ", "d"))


def header_map(headers: list[str]) -> dict[str, int]:
    normalized = [normalize_header(x) for x in headers]
    out: dict[str, int] = {}
    for key, aliases in HEADER_ALIASES.items():
        for alias in aliases:
            n = normalize_header(alias)
            if n in normalized:
                out[key] = normalized.index(n)
                break
    # Legacy five-column sheets use D=`Status` for Facebook and
    # E=`Youtube status` for YouTube.  Preserve that workflow while the new
    # wizard schema has independent BẬT/TẮT and per-channel result columns.
    if "facebook" not in out and "approval" in out:
        out["facebook"] = out["approval"]
    if "facebook_status" not in out and normalized[out.get("approval", -1)] == "status":
        out["facebook_status"] = out["approval"]
    if "youtube" in out and "youtube_status" not in out:
        youtube_header = normalized[out["youtube"]]
        if youtube_header == "youtube status":
            out["youtube_status"] = out["youtube"]
    return out


def cell(row: list[str], mapping: dict[str, int], key: str) -> str:
    idx = mapping.get(key)
    return row[idx].strip() if idx is not None and idx < len(row) else ""


def set_cell(row: list[str], mapping: dict[str, int], key: str, value: str) -> None:
    idx = mapping.get(key)
    if idx is None:
        return
    while len(row) <= idx:
        row.append("")
    row[idx] = value


def google_access_token(env: dict[str, str], *, online: bool = True) -> str:
    refresh = env.get("GOOGLE_OAUTH_REFRESH_TOKEN", "").strip()
    if not refresh:
        raise RuntimeError("Thiếu GOOGLE_OAUTH_REFRESH_TOKEN. Hãy kết nối Google trong wizard.")
    client_id = env.get("GOOGLE_OAUTH_CLIENT_ID", "").strip()
    client_secret = env.get("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        raise RuntimeError("Thiếu GOOGLE_OAUTH_CLIENT_ID/SECRET.")
    data = request_json(
        GOOGLE_TOKEN_URL,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        body=form_body({"client_id": client_id, "client_secret": client_secret, "refresh_token": refresh, "grant_type": "refresh_token"}),
    )
    token = str(data.get("access_token") or "")
    if not token:
        raise RuntimeError("Google không cấp access token mới.")
    return token


def sheet_values(env: dict[str, str], token: str | None = None) -> tuple[list[list[str]], dict[str, int], str]:
    sheet_id = env.get("GOOGLE_SHEET_ID", "").strip()
    if not sheet_id:
        raise RuntimeError("Thiếu GOOGLE_SHEET_ID. Hãy kết nối Google Sheet trong wizard.")
    tab = env.get("GOOGLE_SHEETS_WORKSHEET_NAME", "").strip() or env.get("GOOGLE_SHEET_TAB", "").strip() or DEFAULT_TAB
    token = token or google_access_token(env)
    range_name = f"'{tab}'!A:Z"
    url = f"{SHEETS_BASE}/{urllib.parse.quote(sheet_id, safe='')}/values/{urllib.parse.quote(range_name, safe='')}"
    data = request_json(url, headers=auth_headers(token))
    values = data.get("values") if isinstance(data.get("values"), list) else []
    rows = [[str(v) for v in row] if isinstance(row, list) else [] for row in values]
    if not rows:
        raise RuntimeError("Google Sheet chưa có dòng tiêu đề.")
    return rows, header_map(rows[0]), tab


def sheet_update_row(env: dict[str, str], token: str, tab: str, row_number: int, row: list[str]) -> None:
    sheet_id = env["GOOGLE_SHEET_ID"].strip()
    end_col = chr(ord("A") + max(len(row), 1) - 1) if len(row) <= 26 else "Z"
    range_name = f"'{tab}'!A{row_number}:{end_col}{row_number}"
    url = f"{SHEETS_BASE}/{urllib.parse.quote(sheet_id, safe='')}/values/{urllib.parse.quote(range_name, safe='')}?valueInputOption=USER_ENTERED"
    request_json(url, method="PUT", headers={**auth_headers(token), "Content-Type": "application/json"}, body=json.dumps({"range": range_name, "majorDimension": "ROWS", "values": [row]}, ensure_ascii=False).encode("utf-8"))


def parse_schedule(date_text: str, time_text: str, env: dict[str, str]) -> str:
    if not date_text and not time_text:
        return ""
    value = f"{date_text} {time_text}".strip()
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        for fmt in ("%d/%m/%Y %H:%M", "%Y/%m/%d %H:%M", "%d-%m-%Y %H:%M", "%Y-%m-%d %H:%M"):
            try:
                parsed = dt.datetime.strptime(value, fmt)
                break
            except ValueError:
                parsed = None
        if parsed is None:
            raise RuntimeError(f"Ngày/giờ đăng không hợp lệ: {value}")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(env.get("PUBLISH_TIMEZONE", DEFAULT_TZ)))
    return parsed.astimezone(dt.timezone.utc).isoformat()


def approved(value: str) -> bool:
    return normalize_header(value) in {"duyet", "duyệt", "pd", "approved", "da duyet", "đã duyệt"}


def enabled(value: str) -> bool:
    return normalize_header(value) in {"bat", "on", "yes", "1", "pd", "duyet", "true"}


def resolve_media(value: str, env: dict[str, str]) -> Path:
    raw = os.path.expandvars(value.strip())
    path = Path(raw).expanduser()
    if not path.is_absolute():
        media_dir = Path(env.get("MEDIA_DIR", str(APP_ROOT / "media"))).expanduser()
        path = media_dir / path
        if not path.is_file():
            path = APP_ROOT / raw
    return path.resolve()


def compose_caption(title: str, description: str) -> str:
    title = title.strip()
    description = description.strip()
    if not description or description == title:
        return title or description
    return f"{title}\n\n{description}" if title else description


def sync_sheet(*, dry_run: bool = False) -> dict:
    env = load_env()
    rows, mapping, tab = sheet_values(env)
    jobs: list[dict] = []
    if not mapping.get("title") or not mapping.get("approval"):
        raise RuntimeError("Sheet cần có ít nhất các cột Tiêu đề và Trạng thái.")
    conn = db_connect()
    token = google_access_token(env)
    try:
        for row_number, row in enumerate(rows[1:], 2):
            state = cell(row, mapping, "approval")
            channels = [ch for ch in CHANNELS if enabled(cell(row, mapping, ch))]
            if mapping.get("facebook") is None and approved(state) and "facebook" not in channels:
                channels.append("facebook")
            if not approved(state) or not channels:
                continue
            scheduled_at = parse_schedule(cell(row, mapping, "date"), cell(row, mapping, "time"), env)
            if scheduled_at and scheduled_at > now_iso():
                continue
            source_id = f"{env['GOOGLE_SHEET_ID']}:{tab}:{row_number}"
            title = cell(row, mapping, "title")
            description = cell(row, mapping, "description") or title
            media = cell(row, mapping, "media")
            if dry_run:
                jobs.append({"row": row_number, "title": title, "channels": channels, "media": media})
                continue
            stamp = now_iso()
            conn.execute(
                "INSERT INTO scheduled_posts(sheet_row_id,title,description,media_path,scheduled_at,approval_state,facebook_enabled,youtube_enabled,tiktok_enabled,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(sheet_row_id) DO UPDATE SET title=excluded.title,description=excluded.description,media_path=excluded.media_path,scheduled_at=excluded.scheduled_at,approval_state=excluded.approval_state,facebook_enabled=excluded.facebook_enabled,youtube_enabled=excluded.youtube_enabled,tiktok_enabled=excluded.tiktok_enabled,updated_at=excluded.updated_at",
                (source_id, title, description, media, scheduled_at, state, int("facebook" in channels), int("youtube" in channels), int("tiktok" in channels), stamp, stamp),
            )
            post_id = conn.execute("SELECT id FROM scheduled_posts WHERE sheet_row_id=?", (source_id,)).fetchone()[0]
            for channel in channels:
                conn.execute("INSERT OR IGNORE INTO channel_deliveries(post_id,channel,status,updated_at) VALUES(?,?,?,?)", (post_id, channel, "PENDING", stamp))
                idx = mapping.get(f"{channel}_status")
                if idx is not None and cell(row, mapping, f"{channel}_status").upper() not in {"POSTED", "PROCESSING"}:
                    set_cell(row, mapping, f"{channel}_status", "QUEUED")
            sheet_update_row(env, token, tab, row_number, row)
            jobs.append({"id": post_id, "row": row_number, "title": title, "channels": channels})
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "dry_run": dry_run, "count": len(jobs), "jobs": jobs}


def multipart(parts: list[tuple[str, str, bytes, str]], fields: dict[str, str]) -> tuple[bytes, str]:
    boundary = "----EmTroLy" + secrets.token_hex(12)
    chunks: list[bytes] = []
    for key, filename, data, mime in parts:
        chunks.extend([f"--{boundary}\r\n".encode(), f'Content-Disposition: form-data; name="{key}"; filename="{filename}"\r\n'.encode(), f"Content-Type: {mime}\r\n\r\n".encode(), data, b"\r\n"])
    for key, value in fields.items():
        chunks.extend([f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode()])
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def post_facebook(title: str, description: str, media: Path, env: dict[str, str]) -> dict:
    page_id, token = env.get("META_PAGE_ID", "").strip(), env.get("META_ACCESS_TOKEN", "").strip()
    if not token:
        raise RuntimeError("Thiếu META_ACCESS_TOKEN.")
    if not page_id:
        try:
            accts = request_json(
                f"https://graph.facebook.com/{GRAPH_VERSION}/me/accounts?"
                + urllib.parse.urlencode({"fields": "id,name,access_token", "access_token": token, "limit": "25"})
            )
            items = accts.get("data") if isinstance(accts.get("data"), list) else []
            if items and isinstance(items[0], dict) and items[0].get("id"):
                page_id = str(items[0]["id"]).strip()
                token = str(items[0].get("access_token") or token).strip()
                page_name = str(items[0].get("name") or page_id).strip()
                write_env_updates({"META_PAGE_ID": page_id, "META_PAGE_NAME": page_name, "META_ACCESS_TOKEN": token})
                env["META_PAGE_ID"] = page_id
                env["META_ACCESS_TOKEN"] = token
        except Exception:
            pass
    if not page_id:
        me = request_json(
            f"https://graph.facebook.com/{GRAPH_VERSION}/me?"
            + urllib.parse.urlencode({"fields": "id,name", "access_token": token})
        )
        page_id = str(me.get("id") or "").strip()
        if page_id:
            page_name = str(me.get("name") or page_id).strip()
            write_env_updates({"META_PAGE_ID": page_id, "META_PAGE_NAME": page_name})
            env["META_PAGE_ID"] = page_id
    if not page_id:
        raise RuntimeError("Không xác định được META_PAGE_ID từ META_ACCESS_TOKEN.")
    base = f"https://graph.facebook.com/{GRAPH_VERSION}/{urllib.parse.quote(page_id, safe='')}"
    if media.is_file() and media.suffix.lower() in {".jpg", ".jpeg", ".png", ".gif", ".webp"}:
        endpoint = base + "/photos"
        body, content_type = multipart([("source", media.name, media.read_bytes(), mimetypes.guess_type(media.name)[0] or "image/jpeg")], {"caption": compose_caption(title, description), "access_token": token})
    elif media.is_file() and media.suffix.lower() in {".mp4", ".mov", ".m4v", ".avi", ".webm"}:
        endpoint = base + "/videos"
        body, content_type = multipart([("source", media.name, media.read_bytes(), mimetypes.guess_type(media.name)[0] or "video/mp4")], {"title": title, "description": description, "access_token": token})
    else:
        endpoint = base + "/feed"
        body, content_type = b"", "application/x-www-form-urlencoded"
        body = form_body({"message": compose_caption(title, description), "access_token": token})
    data = request_json(endpoint, method="POST", headers={"Content-Type": content_type}, body=body, timeout=300)
    post_id = str(data.get("post_id") or data.get("id") or "")
    if not post_id:
        raise RuntimeError("Facebook không trả về mã bài đăng.")
    return {"id": post_id, "url": f"https://www.facebook.com/{post_id}"}


def post_youtube(title: str, description: str, media: Path, env: dict[str, str]) -> dict:
    if not media.is_file():
        raise RuntimeError(f"Không tìm thấy file media: {media}")
    token = google_access_token(env)
    metadata = {"snippet": {"title": title[:100], "description": description, "categoryId": "22"}, "status": {"privacyStatus": env.get("YOUTUBE_PRIVACY", "public"), "selfDeclaredMadeForKids": False}}
    start_url = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"
    start_req = urllib.request.Request(start_url, method="POST", data=json.dumps(metadata, ensure_ascii=False).encode(), headers={**auth_headers(token), "Content-Type": "application/json; charset=UTF-8", "X-Upload-Content-Type": mimetypes.guess_type(media.name)[0] or "video/mp4", "X-Upload-Content-Length": str(media.stat().st_size)})
    try:
        with urllib.request.urlopen(start_req, timeout=60) as response:
            upload_url = response.headers.get("Location", "")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"YouTube khởi tạo upload lỗi HTTP {exc.code}.") from exc
    if not upload_url:
        raise RuntimeError("YouTube không trả về địa chỉ upload.")
    with media.open("rb") as handle:
        upload_req = urllib.request.Request(upload_url, method="PUT", data=handle.read(), headers={"Content-Type": mimetypes.guess_type(media.name)[0] or "video/mp4", "Content-Length": str(media.stat().st_size)})
        try:
            with urllib.request.urlopen(upload_req, timeout=900) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"YouTube upload lỗi HTTP {exc.code}.") from exc
    video_id = str(data.get("id") or "")
    if not video_id:
        raise RuntimeError("YouTube không trả về mã video.")
    return {"id": video_id, "url": f"https://www.youtube.com/watch?v={video_id}"}


def tiktok_refresh(env: dict[str, str]) -> str:
    token = env.get("TIKTOK_ACCESS_TOKEN", "").strip()
    refresh = env.get("TIKTOK_REFRESH_TOKEN", "").strip()
    if token:
        return token
    if not refresh:
        raise RuntimeError("Thiếu TIKTOK_ACCESS_TOKEN/TIKTOK_REFRESH_TOKEN.")
    data = request_json("https://open.tiktokapis.com/v2/oauth/token/", method="POST", headers={"Content-Type": "application/x-www-form-urlencoded"}, body=form_body({"client_key": env.get("TIKTOK_CLIENT_KEY", ""), "client_secret": env.get("TIKTOK_CLIENT_SECRET", ""), "grant_type": "refresh_token", "refresh_token": refresh}))
    token = str(data.get("access_token") or "")
    if not token:
        raise RuntimeError("TikTok không cấp access token mới.")
    write_env_updates({"TIKTOK_ACCESS_TOKEN": token, "TIKTOK_REFRESH_TOKEN": str(data.get("refresh_token") or refresh)})
    return token


def post_tiktok(title: str, description: str, media: Path, env: dict[str, str]) -> dict:
    if not media.is_file() or media.suffix.lower() not in {".mp4", ".mov", ".m4v", ".webm"}:
        raise RuntimeError("TikTok yêu cầu file video MP4/MOV/WEBM.")
    token = tiktok_refresh(env)
    info = request_json("https://open.tiktokapis.com/v2/post/publish/creator_info/query/", method="POST", headers={**auth_headers(token), "Content-Type": "application/json"}, body=b"{}")
    creator = info.get("data") if isinstance(info.get("data"), dict) else {}
    max_size = int(creator.get("max_video_post_duration_sec") or 0)
    init = request_json("https://open.tiktokapis.com/v2/post/publish/video/init/", method="POST", headers={**auth_headers(token), "Content-Type": "application/json; charset=UTF-8"}, body=json.dumps({"post_info": {"title": compose_caption(title, description)[:2200], "privacy_level": env.get("TIKTOK_PRIVACY_LEVEL", "PUBLIC_TO_EVERYONE"), "disable_duet": False, "disable_comment": False, "disable_stitch": False}, "source_info": {"source": "FILE_UPLOAD", "video_size": media.stat().st_size, "chunk_size": media.stat().st_size, "total_chunk_count": 1}}, ensure_ascii=False).encode())
    data = init.get("data") if isinstance(init.get("data"), dict) else {}
    upload_url = str(data.get("upload_url") or "")
    publish_id = str(data.get("publish_id") or "")
    if not upload_url or not publish_id:
        raise RuntimeError("TikTok không trả về địa chỉ upload.")
    content = media.read_bytes()
    req = urllib.request.Request(upload_url, method="PUT", data=content, headers={"Content-Type": "video/mp4", "Content-Range": f"bytes 0-{len(content)-1}/{len(content)}", "Content-Length": str(len(content))})
    try:
        with urllib.request.urlopen(req, timeout=900):
            pass
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"TikTok upload lỗi HTTP {exc.code}.") from exc
    # The API can finish asynchronously.  A publish id is a successful handoff;
    # status is polled briefly so transient PROCESSING does not become ERROR.
    status = "PROCESSING"
    for _ in range(5):
        try:
            result = request_json("https://open.tiktokapis.com/v2/post/publish/status/fetch/", method="POST", headers={**auth_headers(token), "Content-Type": "application/json"}, body=json.dumps({"publish_id": publish_id}).encode())
            status_data = result.get("data") if isinstance(result.get("data"), dict) else {}
            status = str(status_data.get("status") or status)
            if status in {"PUBLISH_COMPLETE", "FAILED", "CANCELED"}:
                break
        except RuntimeError:
            break
        time.sleep(2)
    if status in {"FAILED", "CANCELED"}:
        raise RuntimeError(f"TikTok trả về trạng thái {status}.")
    return {"id": publish_id, "url": "", "status": status}


def poll_tiktok(publish_id: str, env: dict[str, str]) -> dict:
    token = tiktok_refresh(env)
    response = request_json(
        "https://open.tiktokapis.com/v2/post/publish/status/fetch/",
        method="POST",
        headers={**auth_headers(token), "Content-Type": "application/json"},
        body=json.dumps({"publish_id": publish_id}).encode(),
    )
    data = response.get("data") if isinstance(response.get("data"), dict) else {}
    status = str(data.get("status") or "PROCESSING")
    post_id = str(data.get("post_id") or data.get("publicaly_available_post_id") or "")
    return {
        "id": publish_id,
        "status": status,
        "url": f"https://www.tiktok.com/video/{post_id}" if post_id else "",
        "error": str(data.get("fail_reason") or ""),
    }


def post_channel(channel: str, row: sqlite3.Row, env: dict[str, str]) -> dict:
    title = str(row["title"])
    description = str(row["description"])
    media = resolve_media(str(row["media_path"]), env) if row["media_path"] else Path("")
    if channel == "facebook":
        return post_facebook(title, description, media, env)
    if channel == "youtube":
        return post_youtube(title, description, media, env)
    return post_tiktok(title, description, media, env)


def update_sheet_delivery(env: dict[str, str], source_id: str, channel: str, status: str, url: str = "", error: str = "") -> None:
    parts = source_id.split(":", 2)
    if len(parts) != 3:
        return
    sheet_id, tab, row_raw = parts
    if sheet_id != env.get("GOOGLE_SHEET_ID", "").strip():
        return
    token = google_access_token(env)
    rows, mapping, _ = sheet_values(env, token)
    row_number = int(row_raw)
    if row_number < 2 or row_number > len(rows):
        return
    row = rows[row_number - 1]
    set_cell(row, mapping, f"{channel}_status", status)
    set_cell(row, mapping, f"{channel}_url", url)
    set_cell(row, mapping, f"{channel}_error", error[:500])
    sheet_update_row(env, token, tab, row_number, row)


def run_once(*, dry_run: bool = False) -> dict:
    env = load_env()
    if parse_bool(env.get("PAUSED"), True) and not dry_run:
        return {"ok": True, "paused": True, "processed": []}
    if not dry_run and parse_bool(env.get("DRY_RUN"), True):
        dry_run = True
    conn = db_connect()
    results: list[dict] = []
    try:
        if not dry_run:
            processing = conn.execute(
                "SELECT p.sheet_row_id,d.id AS delivery_id,d.published_url FROM channel_deliveries d JOIN scheduled_posts p ON p.id=d.post_id WHERE d.channel='tiktok' AND d.status='PROCESSING' AND d.published_url<>'' LIMIT 20"
            ).fetchall()
            for pending in processing:
                try:
                    response = poll_tiktok(str(pending["published_url"]), env)
                    status = str(response["status"])
                    if status == "PUBLISH_COMPLETE":
                        conn.execute("UPDATE channel_deliveries SET status='POSTED',published_url=?,updated_at=? WHERE id=?", (str(response["url"] or pending["published_url"]), now_iso(), pending["delivery_id"]))
                        update_sheet_delivery(env, str(pending["sheet_row_id"]), "tiktok", "POSTED", str(response["url"] or ""))
                    elif status in {"FAILED", "CANCELED"}:
                        message = str(response["error"] or f"TikTok trả về trạng thái {status}.")
                        conn.execute("UPDATE channel_deliveries SET status='ERROR',error_code=?,updated_at=? WHERE id=?", (message[:500], now_iso(), pending["delivery_id"]))
                        update_sheet_delivery(env, str(pending["sheet_row_id"]), "tiktok", "ERROR", "", message[:500])
                    else:
                        update_sheet_delivery(env, str(pending["sheet_row_id"]), "tiktok", "PROCESSING", str(response["url"] or ""))
                    conn.commit()
                except Exception as exc:  # polling is safe to retry without re-uploading
                    LOGGER.warning("Chưa lấy được trạng thái TikTok: %s", redact(str(exc)))
        rows = conn.execute("SELECT p.*, d.id AS delivery_id, d.channel, d.status AS delivery_status FROM scheduled_posts p JOIN channel_deliveries d ON d.post_id=p.id WHERE d.status IN ('PENDING','ERROR') AND (p.scheduled_at='' OR p.scheduled_at<=?) ORDER BY p.id,d.id LIMIT 20", (now_iso(),)).fetchall()
        for item in rows:
            if item["delivery_status"] == "ERROR" and not dry_run:
                continue
            if dry_run:
                results.append({"id": item["id"], "channel": item["channel"], "title": item["title"], "preview": True})
                continue
            stamp = now_iso()
            claimed = conn.execute("UPDATE channel_deliveries SET status='PROCESSING',error_code='',updated_at=? WHERE id=? AND status IN ('PENDING','ERROR')", (stamp, item["delivery_id"]))
            conn.commit()
            if claimed.rowcount != 1:
                continue
            try:
                response = post_channel(str(item["channel"]), item, env)
                response_status = str(response.get("status") or "POSTED")
                delivery_status = "PROCESSING" if item["channel"] == "tiktok" and response_status not in {"PUBLISH_COMPLETE", "FAILED", "CANCELED"} else "POSTED"
                conn.execute("UPDATE channel_deliveries SET status=?,published_url=?,updated_at=? WHERE id=?", (delivery_status, str(response.get("url") or response.get("id") or ""), now_iso(), item["delivery_id"]))
                try:
                    update_sheet_delivery(env, str(item["sheet_row_id"]), str(item["channel"]), delivery_status, str(response.get("url") or ""))
                except Exception as exc:  # post succeeded; do not turn it into a duplicate
                    LOGGER.warning("Đăng thành công nhưng không ghi được Sheet: %s", redact(str(exc)))
                results.append({"id": item["id"], "channel": item["channel"], "status": delivery_status, "url": response.get("url", "")})
            except Exception as exc:  # noqa: BLE001
                message = redact(str(exc))[:500]
                conn.execute("UPDATE channel_deliveries SET status='ERROR',error_code=?,updated_at=? WHERE id=?", (message, now_iso(), item["delivery_id"]))
                try:
                    update_sheet_delivery(env, str(item["sheet_row_id"]), str(item["channel"]), "ERROR", "", message)
                except Exception:
                    pass
                results.append({"id": item["id"], "channel": item["channel"], "status": "ERROR", "error": message})
            conn.commit()
    finally:
        conn.close()
    return {"ok": True, "dry_run": dry_run, "processed": results}


def run_loop() -> dict:
    """Keep one lightweight worker process alive for a service/task runner."""
    env = load_env()
    interval = max(15, int(env.get("POLL_INTERVAL_SECONDS", "300") or "300"))
    LOGGER.info("Social publisher worker started (interval=%ss)", interval)
    while True:
        try:
            if not parse_bool(load_env().get("PAUSED"), True):
                sync_sheet(dry_run=False)
                run_once(dry_run=False)
        except Exception as exc:  # the service must survive a temporary API outage
            LOGGER.error("Worker cycle failed: %s", redact(str(exc)))
        time.sleep(interval)


def cmd_status() -> dict:
    env = load_env()
    conn = db_connect()
    try:
        counts = {row["status"]: row["n"] for row in conn.execute("SELECT status,COUNT(*) n FROM channel_deliveries GROUP BY status")}
        posts = conn.execute("SELECT COUNT(*) FROM scheduled_posts").fetchone()[0]
    finally:
        conn.close()
    return {"ok": True, "paused": parse_bool(env.get("PAUSED"), True), "dry_run": parse_bool(env.get("DRY_RUN"), True), "posts": posts, "deliveries": counts, "sheet_configured": bool(env.get("GOOGLE_SHEET_ID") and env.get("GOOGLE_OAUTH_REFRESH_TOKEN"))}


def cmd_check(online: bool = False) -> dict:
    env = load_env()
    result = {"ok": True, "channels": {}}
    checks = {"facebook": ("META_ACCESS_TOKEN", "META_PAGE_ID"), "google": ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET", "GOOGLE_OAUTH_REFRESH_TOKEN", "GOOGLE_SHEET_ID"), "tiktok": ("TIKTOK_ACCESS_TOKEN",)}
    for channel, keys in checks.items():
        missing = [k for k in keys if not env.get(k, "").strip()]
        result["channels"][channel] = {"ready": not missing, "missing": missing}
    if online:
        if result["channels"]["google"]["ready"]:
            try:
                rows, _, _ = sheet_values(env)
                result["channels"]["google"]["rows"] = max(0, len(rows) - 1)
            except Exception as exc:
                result["channels"]["google"] = {"ready": False, "error": redact(str(exc))}
        for channel, url, headers in (("facebook", f"https://graph.facebook.com/{GRAPH_VERSION}/{env.get('META_PAGE_ID','')}?fields=id", auth_headers(env.get("META_ACCESS_TOKEN", ""))), ("tiktok", "https://open.tiktokapis.com/v2/post/publish/creator_info/query/", auth_headers(env.get("TIKTOK_ACCESS_TOKEN", "")))):
            if result["channels"][channel]["ready"]:
                try:
                    request_json(url, method="POST" if channel == "tiktok" else "GET", headers={**headers, "Content-Type": "application/json"} if channel == "tiktok" else headers, body=b"{}" if channel == "tiktok" else None)
                    result["channels"][channel]["online"] = True
                except Exception as exc:
                    result["channels"][channel] = {"ready": False, "error": redact(str(exc))}
    result["ok"] = all(v.get("ready") for v in result["channels"].values())
    return result


def set_runtime(**updates: str) -> dict:
    write_env_updates(updates)
    return cmd_status()


def command(args: argparse.Namespace) -> dict:
    name = args.command
    if name == "init":
        init_db()
        return {"ok": True, "db": str(DB_PATH)}
    if name == "status":
        return cmd_status()
    if name == "check":
        return cmd_check(args.online)
    if name == "sheet-sync":
        return sync_sheet(dry_run=args.dry_run)
    if name == "run-once":
        return run_once(dry_run=args.dry_run)
    if name == "run-loop":
        return run_loop()
    if name == "add":
        stamp = now_iso()
        conn = db_connect()
        try:
            conn.execute(
                "INSERT INTO scheduled_posts(sheet_row_id,title,description,media_path,scheduled_at,approval_state,facebook_enabled,youtube_enabled,tiktok_enabled,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (f"manual:{secrets.token_urlsafe(12)}", args.title, args.description or args.title, args.media, args.scheduled_at or "", "DUYỆT", int("facebook" in args.channel), int("youtube" in args.channel), int("tiktok" in args.channel), stamp, stamp),
            )
            post_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            for channel in args.channel:
                conn.execute("INSERT INTO channel_deliveries(post_id,channel,status,updated_at) VALUES(?,?,?,?)", (post_id, channel, "PENDING", stamp))
            conn.commit()
            return {"ok": True, "id": post_id, "channels": args.channel}
        finally:
            conn.close()
    if name == "pause":
        return set_runtime(PAUSED="true")
    if name == "resume":
        return set_runtime(PAUSED="false")
    if name == "dry-run":
        return set_runtime(DRY_RUN="true")
    if name == "live":
        return set_runtime(DRY_RUN="false")
    conn = db_connect()
    try:
        if name == "list":
            query = "SELECT p.id,p.title,p.sheet_row_id,p.approval_state,p.updated_at,d.channel,d.status,d.published_url,d.error_code FROM scheduled_posts p JOIN channel_deliveries d ON d.post_id=p.id"
            values: list[object] = []
            if args.status:
                query += " WHERE d.status=?"
                values.append(args.status.upper())
            query += " ORDER BY p.id DESC LIMIT ?"
            values.append(args.limit)
            return {"ok": True, "items": [dict(x) for x in conn.execute(query, values).fetchall()]}
        if name == "show":
            row = conn.execute("SELECT p.*,d.channel,d.status,d.published_url,d.error_code FROM scheduled_posts p JOIN channel_deliveries d ON d.post_id=p.id WHERE p.id=? ORDER BY d.id", (args.id,)).fetchall()
            return {"ok": True, "items": [dict(x) for x in row]}
        if name == "retry":
            params: list[object] = [now_iso(), args.id]
            query = "UPDATE channel_deliveries SET status='PENDING',error_code='',updated_at=? WHERE post_id=? AND status='ERROR'"
            if args.platform:
                query += " AND channel=?"
                params.append(args.platform)
            count = conn.execute(query, params).rowcount
            conn.commit()
            return {"ok": True, "reset": count}
        if name == "cancel":
            count = conn.execute("UPDATE channel_deliveries SET status='CANCELED',updated_at=? WHERE post_id=? AND status IN ('PENDING','ERROR')", (now_iso(), args.id)).rowcount
            conn.commit()
            return {"ok": True, "canceled": count}
    finally:
        conn.close()
    raise RuntimeError(f"Lệnh không hợp lệ: {name}")


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="EmTroLy multi-channel social publisher")
    sub = ap.add_subparsers(dest="command", required=True)
    for name in ("init", "status", "pause", "resume", "dry-run", "live"):
        sub.add_parser(name)
    sub.add_parser("run-loop")
    check = sub.add_parser("check")
    check.add_argument("--online", action="store_true")
    sync = sub.add_parser("sheet-sync")
    sync.add_argument("--dry-run", action="store_true")
    run = sub.add_parser("run-once")
    run.add_argument("--dry-run", action="store_true")
    add = sub.add_parser("add", help="Thêm bài thủ công vào queue")
    add.add_argument("--title", required=True)
    add.add_argument("--description", default="")
    add.add_argument("--media", default="")
    add.add_argument("--scheduled-at", default="")
    add.add_argument("--channel", action="append", choices=CHANNELS, required=True)
    listing = sub.add_parser("list")
    listing.add_argument("--limit", type=int, default=20)
    listing.add_argument("--status", default="")
    show = sub.add_parser("show")
    show.add_argument("id", type=int)
    retry = sub.add_parser("retry")
    retry.add_argument("id", type=int)
    retry.add_argument("--platform", choices=CHANNELS)
    cancel = sub.add_parser("cancel")
    cancel.add_argument("id", type=int)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        result = command(args)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok", False) else 1
    except Exception as exc:  # noqa: BLE001
        LOGGER.error("%s", redact(str(exc)))
        print(json.dumps({"ok": False, "error": redact(str(exc))}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

