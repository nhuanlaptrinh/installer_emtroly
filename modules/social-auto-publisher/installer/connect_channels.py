#!/usr/bin/env python3
"""Giao diện kết nối Fanpage, Google/YouTube và TikTok cho Đăng Bài Đa Kênh.

Wizard mở trang đăng nhập chính thức của từng nền tảng. Sau khi khách hàng cấp
quyền, token được lưu vào cấu hình riêng của ứng dụng. Mã nguồn chỉ dùng thư
viện chuẩn của Python để không phát sinh thêm gói cài đặt.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import html
import http.server
import json
import os
import queue
import secrets
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


APP_ID = "social-auto-publisher"
CALLBACK_PORT = 18765
CALLBACK_PATH = "/callback"
OAUTH_RELAY_URL = "https://workanhlaptrinh123.github.io/openclaw-video-factory/oauth-callback.html"
GOOGLE_REDIRECT_URI = f"http://127.0.0.1:{CALLBACK_PORT}{CALLBACK_PATH}"
GRAPH_VERSION = "v27.0"
REQUEST_TIMEOUT = 35
OAUTH_TIMEOUT = 240

GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/youtube.upload",
]
FACEBOOK_SCOPES = [
    "pages_show_list",
    "pages_read_engagement",
    "pages_manage_posts",
]
TIKTOK_SCOPES = "user.info.basic,video.publish,video.upload"

CHANNEL_CONFIGS = {
    "facebook": {
        "label": "Facebook",
        "oauth_keys": ("META_APP_ID", "META_APP_SECRET"),
        "runtime_key_groups": (("META_ACCESS_TOKEN",),),
    },
    "google": {
        "label": "Google Sheet & YouTube",
        "oauth_keys": ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET"),
        "runtime_key_groups": (
            (
                "GOOGLE_OAUTH_CLIENT_ID",
                "GOOGLE_OAUTH_CLIENT_SECRET",
                "GOOGLE_OAUTH_REFRESH_TOKEN",
            ),
        ),
    },
    "tiktok": {
        "label": "TikTok",
        "oauth_keys": ("TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET"),
        "runtime_key_groups": (
            (
                "TIKTOK_CLIENT_KEY",
                "TIKTOK_CLIENT_SECRET",
                "TIKTOK_ACCESS_TOKEN",
                "TIKTOK_REFRESH_TOKEN",
                "TIKTOK_OPEN_ID",
            ),
        ),
    },
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def default_app_root() -> Path:
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if os.name == "nt" and local_app:
        return Path(local_app) / "EmTroLy" / "Apps" / APP_ID
    return Path.home() / ".local" / "share" / "installer_emtroly" / "apps" / APP_ID


def parse_env_text(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[key] = value
    return values


def update_env_file(env_path: Path, updates: dict[str, str]) -> None:
    env_path.parent.mkdir(parents=True, exist_ok=True)
    existing = env_path.read_text(encoding="utf-8") if env_path.is_file() else ""
    lines = existing.splitlines()
    pending = dict(updates)
    output: list[str] = []
    for raw_line in lines:
        stripped = raw_line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in pending:
                output.append(f"{key}={sanitize_env_value(pending.pop(key))}")
                continue
        output.append(raw_line)
    if pending:
        if output and output[-1].strip():
            output.append("")
        output.append("# Token do wizard kết nối kênh tự cập nhật")
        for key, value in pending.items():
            output.append(f"{key}={sanitize_env_value(value)}")
    content = "\n".join(output).rstrip() + "\n"
    temp_path = env_path.with_suffix(env_path.suffix + ".tmp")
    temp_path.write_text(content, encoding="utf-8", newline="\n")
    os.replace(temp_path, env_path)
    restrict_private_path(env_path)


def sanitize_env_value(value: Any) -> str:
    text = str(value or "").replace("\r", " ").replace("\n", " ").strip()
    if any(ch.isspace() for ch in text) or "#" in text:
        return json.dumps(text, ensure_ascii=False)
    return text


def restrict_private_path(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    if os.name != "nt":
        return
    try:
        import subprocess

        username = os.environ.get("USERNAME", "").strip()
        domain = os.environ.get("USERDOMAIN", "").strip()
        user = f"{domain}\\{username}" if domain and username else username
        if not user:
            return
        subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(F)"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=12,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def load_env(env_path: Path) -> dict[str, str]:
    if not env_path.is_file():
        return {}
    return parse_env_text(env_path.read_text(encoding="utf-8"))


def has_env_values(env: dict[str, str], keys: tuple[str, ...]) -> bool:
    return all(env.get(key, "").strip() for key in keys)


def missing_channel_oauth_keys(env: dict[str, str], channel: str) -> list[str]:
    config = CHANNEL_CONFIGS[channel]
    return [key for key in config["oauth_keys"] if not env.get(key, "").strip()]


def channel_readiness(env: dict[str, str]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for channel, config in CHANNEL_CONFIGS.items():
        oauth_missing = missing_channel_oauth_keys(env, channel)
        runtime_groups = list(config["runtime_key_groups"])
        matching_group: tuple[str, ...] | None = None
        partial_group: tuple[str, ...] | None = None
        for group in runtime_groups:
            if has_env_values(env, group):
                matching_group = group
                break
            if any(env.get(key, "").strip() for key in group):
                partial_group = group
                break
        oauth_ready = not oauth_missing
        runtime_ready = matching_group is not None
        active_group = matching_group or partial_group
        if oauth_ready:
            mode = "oauth"
            missing: list[str] = []
        elif runtime_ready:
            mode = "token"
            missing = []
        else:
            mode = "incomplete"
            missing = (
                [key for key in active_group if not env.get(key, "").strip()]
                if active_group
                else oauth_missing
            )
        result[channel] = {
            "label": str(config["label"]),
            "ready": oauth_ready or runtime_ready,
            "mode": mode,
            "missing": missing,
        }
    return result


def json_request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    form: dict[str, Any] | None = None,
    timeout: int = REQUEST_TIMEOUT,
) -> dict[str, Any]:
    body: bytes | None = None
    request_headers = dict(headers or {})
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request_headers.setdefault("Content-Type", "application/json; charset=utf-8")
    elif form is not None:
        body = urllib.parse.urlencode(form).encode("utf-8")
        request_headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
    req = urllib.request.Request(url, data=body, headers=request_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read(2 * 1024 * 1024)
    except urllib.error.HTTPError as exc:
        raw_error = exc.read(256 * 1024).decode("utf-8", "replace")
        detail = raw_error.strip()
        try:
            data = json.loads(raw_error)
            error = data.get("error")
            if isinstance(error, dict):
                detail = str(error.get("message") or error.get("code") or detail)
            elif isinstance(error, str):
                detail = error
            elif data.get("error_description"):
                detail = str(data["error_description"])
        except (TypeError, ValueError):
            pass
        raise RuntimeError(f"Dịch vụ trả về HTTP {exc.code}: {detail[:400]}") from exc
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise RuntimeError("Dịch vụ trả về dữ liệu không hợp lệ.") from exc
    if not isinstance(data, dict):
        raise RuntimeError("Dịch vụ trả về dữ liệu không đúng định dạng.")
    return data


@dataclass
class OAuthCallback:
    values: dict[str, str]


class CallbackServer:
    def __init__(self, expected_state: str, callback_path: str = CALLBACK_PATH):
        self.expected_state = expected_state
        self.callback_path = callback_path
        self.result: queue.Queue[OAuthCallback | RuntimeError] = queue.Queue(maxsize=1)
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - HTTP handler API
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path != outer.callback_path:
                    self.send_error(404)
                    return
                params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
                values = {key: vals[0] for key, vals in params.items() if vals}
                if values.get("error"):
                    detail = values.get("error_description") or values.get("error") or "Bị từ chối"
                    outer._put(RuntimeError(f"Không nhận được quyền truy cập: {detail}"))
                    self._send_page("Không thể kết nối", detail, success=False)
                    return
                received_state = values.get("state", "")
                if not secrets.compare_digest(received_state, outer.expected_state):
                    outer._put(RuntimeError("Phiên đăng nhập không hợp lệ hoặc đã hết hạn."))
                    self._send_page(
                        "Phiên đăng nhập không hợp lệ",
                        "Hãy đóng cửa sổ này và bấm kết nối lại trong Em Trợ Lý.",
                        success=False,
                    )
                    return
                if not values.get("code"):
                    outer._put(RuntimeError("Nền tảng không trả về mã đăng nhập."))
                    self._send_page("Thiếu mã đăng nhập", "Hãy bấm kết nối lại.", success=False)
                    return
                outer._put(OAuthCallback(values=values))
                self._send_page(
                    "Đã nhận quyền truy cập",
                    "Bạn có thể đóng cửa sổ này và quay lại cửa sổ Em Trợ Lý.",
                    success=True,
                )

            def log_message(self, _format: str, *args: Any) -> None:
                return

            def _send_page(self, title: str, message: str, *, success: bool) -> None:
                color = "#15803D" if success else "#B91C1C"
                body = (
                    "<!doctype html><html lang='vi'><meta charset='utf-8'>"
                    "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                    f"<title>{html.escape(title)}</title>"
                    "<style>body{font-family:Segoe UI,sans-serif;background:#f8fafc;color:#0f172a;"
                    "display:grid;place-items:center;min-height:90vh;margin:0}.card{background:#fff;"
                    "border:1px solid #e2e8f0;border-radius:16px;padding:32px;max-width:520px;"
                    "text-align:center;box-shadow:0 16px 48px #0f172a14}h1{font-size:22px;margin:0 0 12px}"
                    "p{color:#475569;line-height:1.55;margin:0}</style><div class='card'>"
                    f"<h1 style='color:{color}'>{html.escape(title)}</h1>"
                    f"<p>{html.escape(message)}</p></div></html>"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", CALLBACK_PORT), Handler)
        self._server.daemon_threads = True

    def _put(self, value: OAuthCallback | RuntimeError) -> None:
        try:
            self.result.put_nowait(value)
        except queue.Full:
            pass

    def start(self) -> None:
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        try:
            self._server.shutdown()
        finally:
            self._server.server_close()

    def wait(self, timeout: int = OAUTH_TIMEOUT) -> dict[str, str]:
        try:
            result = self.result.get(timeout=timeout)
        except queue.Empty as exc:
            raise TimeoutError("Hết thời gian chờ đăng nhập. Hãy bấm kết nối lại.") from exc
        if isinstance(result, Exception):
            raise result
        return result.values


def run_oauth_authorization(url: str, state: str) -> dict[str, str]:
    try:
        server = CallbackServer(state)
    except OSError as exc:
        raise RuntimeError(
            "Không mở được cổng nhận đăng nhập 18765. Hãy đóng cửa sổ kết nối đang mở rồi thử lại."
        ) from exc
    server.start()
    try:
        if not webbrowser.open(url, new=1, autoraise=True):
            raise RuntimeError("Không mở được trình duyệt. Hãy kiểm tra trình duyệt mặc định của máy.")
        return server.wait()
    finally:
        server.stop()


def google_config(env: dict[str, str]) -> tuple[str, str]:
    client_id = env.get("GOOGLE_OAUTH_CLIENT_ID", "").strip()
    client_secret = env.get("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        raise RuntimeError(
            "Chưa có Google OAuth Client ID/Secret. Quản trị viên cần điền trong phần Cấu hình kết nối."
        )
    return client_id, client_secret


def facebook_config(env: dict[str, str]) -> tuple[str, str]:
    app_id = env.get("META_APP_ID", "").strip()
    app_secret = env.get("META_APP_SECRET", "").strip()
    if not app_id or not app_secret:
        raise RuntimeError(
            "Chưa có Meta App ID/Secret. Quản trị viên cần điền trong phần Cấu hình kết nối."
        )
    return app_id, app_secret


def tiktok_config(env: dict[str, str]) -> tuple[str, str]:
    client_key = env.get("TIKTOK_CLIENT_KEY", "").strip()
    client_secret = env.get("TIKTOK_CLIENT_SECRET", "").strip()
    if not client_key or not client_secret:
        raise RuntimeError(
            "Chưa có TikTok Client Key/Secret. Quản trị viên cần điền trong phần Cấu hình kết nối."
        )
    return client_key, client_secret


def connect_google(env: dict[str, str]) -> dict[str, Any]:
    client_id, client_secret = google_config(env)
    state = secrets.token_urlsafe(32)
    query = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": GOOGLE_REDIRECT_URI,
            "response_type": "code",
            "scope": " ".join(GOOGLE_SCOPES),
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
    )
    callback = run_oauth_authorization(f"https://accounts.google.com/o/oauth2/v2/auth?{query}", state)
    tokens = json_request(
        "https://oauth2.googleapis.com/token",
        method="POST",
        form={
            "code": callback["code"],
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": GOOGLE_REDIRECT_URI,
            "grant_type": "authorization_code",
        },
    )
    access_token = str(tokens.get("access_token") or "")
    refresh_token = str(tokens.get("refresh_token") or "")
    if not access_token:
        raise RuntimeError("Google không trả về access token.")

    sheet = create_google_sheet(access_token, env.get("GOOGLE_SHEET_ID", "").strip())
    channels = get_youtube_channels(access_token)
    return {
        "ok": True,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "expires_in": int(tokens.get("expires_in") or 0),
        "sheet": sheet,
        "channels": channels,
        "connected_at": now_iso(),
    }


def create_google_sheet(access_token: str, existing_sheet_id: str = "") -> dict[str, str]:
    created: dict[str, Any] = {}
    if existing_sheet_id:
        try:
            created = json_request(
                "https://sheets.googleapis.com/v4/spreadsheets/"
                + urllib.parse.quote(existing_sheet_id, safe=""),
                headers={"Authorization": f"Bearer {access_token}"},
            )
        except RuntimeError:
            created = {}
    if not created:
        payload = {
            "properties": {"title": "Lịch Đăng Bài Đa Kênh - Em Trợ Lý"},
            "sheets": [{"properties": {"title": "Lịch đăng"}}],
        }
        created = json_request(
            "https://sheets.googleapis.com/v4/spreadsheets",
            method="POST",
            headers={"Authorization": f"Bearer {access_token}"},
            payload=payload,
        )
    spreadsheet_id = str(created.get("spreadsheetId") or "")
    if not spreadsheet_id and existing_sheet_id and created:
        spreadsheet_id = existing_sheet_id
    properties = created.get("properties") if isinstance(created.get("properties"), dict) else {}
    sheet_entries = created.get("sheets") if isinstance(created.get("sheets"), list) else []
    first_sheet = sheet_entries[0] if sheet_entries and isinstance(sheet_entries[0], dict) else {}
    sheet_properties = first_sheet.get("properties") if isinstance(first_sheet.get("properties"), dict) else {}
    worksheet_title = str(sheet_properties.get("title") or "Lịch đăng")
    numeric_sheet_id = sheet_properties.get("sheetId")
    spreadsheet_url = str(created.get("spreadsheetUrl") or "")
    if not spreadsheet_id:
        raise RuntimeError("Không tạo được Google Sheet lịch đăng bài.")
    headers = [
        "Tiêu đề",
        "Mô tả",
        "File video",
        "Ngày đăng",
        "Giờ đăng",
        "Trạng thái",
        "Facebook",
        "YouTube",
        "TikTok",
        "Facebook trạng thái",
        "Facebook URL",
        "Facebook mã lỗi",
        "YouTube trạng thái",
        "YouTube URL",
        "YouTube mã lỗi",
        "TikTok trạng thái",
        "TikTok URL",
        "TikTok mã lỗi",
    ]
    header_range = f"'{worksheet_title}'!A1:R1"
    json_request(
        "https://sheets.googleapis.com/v4/spreadsheets/"
        + urllib.parse.quote(spreadsheet_id, safe="")
        + "/values/"
        + urllib.parse.quote(header_range, safe="")
        + "?valueInputOption=RAW",
        method="PUT",
        headers={"Authorization": f"Bearer {access_token}"},
        payload={"range": header_range, "majorDimension": "ROWS", "values": [headers]},
    )
    if isinstance(numeric_sheet_id, int):
        try:
            format_google_sheet(access_token, spreadsheet_id, numeric_sheet_id)
        except RuntimeError:
            pass
    return {
        "id": spreadsheet_id,
        "url": spreadsheet_url or f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit",
        "title": str(properties.get("title") or "Lịch Đăng Bài Đa Kênh - Em Trợ Lý"),
    }


def format_google_sheet(access_token: str, spreadsheet_id: str, sheet_id: int) -> None:
    json_request(
        "https://sheets.googleapis.com/v4/spreadsheets/"
        + urllib.parse.quote(spreadsheet_id, safe="")
        + ":batchUpdate",
        method="POST",
        headers={"Authorization": f"Bearer {access_token}"},
        payload={
            "requests": [
                {"updateSheetProperties": {
                    "properties": {"sheetId": sheet_id, "gridProperties": {"frozenRowCount": 1}},
                    "fields": "gridProperties.frozenRowCount",
                }},
                {"repeatCell": {
                    "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 1, "startColumnIndex": 0, "endColumnIndex": 18},
                    "cell": {"userEnteredFormat": {
                        "backgroundColor": {"red": 0.145, "green": 0.388, "blue": 0.922},
                        "textFormat": {"foregroundColor": {"red": 1, "green": 1, "blue": 1}, "bold": True},
                        "horizontalAlignment": "CENTER",
                    }},
                    "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment)",
                }},
                {"setDataValidation": {
                    "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": 1000, "startColumnIndex": 5, "endColumnIndex": 6},
                    "rule": {"condition": {"type": "ONE_OF_LIST", "values": [
                        {"userEnteredValue": "NHÁP"}, {"userEnteredValue": "DUYỆT"}, {"userEnteredValue": "TẠM DỪNG"}
                    ]}, "showCustomUi": True, "strict": True},
                }},
                {"setDataValidation": {
                    "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": 1000, "startColumnIndex": 6, "endColumnIndex": 9},
                    "rule": {"condition": {"type": "ONE_OF_LIST", "values": [
                        {"userEnteredValue": "BẬT"}, {"userEnteredValue": "TẮT"}
                    ]}, "showCustomUi": True, "strict": True},
                }},
                {"autoResizeDimensions": {
                    "dimensions": {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": 0, "endIndex": 18}
                }},
            ]
        },
    )


def get_youtube_channels(access_token: str) -> list[dict[str, str]]:
    query = urllib.parse.urlencode({"part": "snippet", "mine": "true", "maxResults": "50"})
    data = json_request(
        f"https://www.googleapis.com/youtube/v3/channels?{query}",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    items = data.get("items")
    if not isinstance(items, list):
        return []
    channels: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        channel_id = str(item.get("id") or "")
        snippet = item.get("snippet") if isinstance(item.get("snippet"), dict) else {}
        if channel_id:
            channels.append(
                {
                    "id": channel_id,
                    "name": str(snippet.get("title") or channel_id),
                    "url": f"https://www.youtube.com/channel/{channel_id}",
                }
            )
    return channels


def connect_facebook_with_page_token(env: dict[str, str]) -> dict[str, Any]:
    page_id = env.get("META_PAGE_ID", "").strip()
    page_token = env.get("META_ACCESS_TOKEN", "").strip()
    if not page_token:
        raise RuntimeError("Hãy điền META_ACCESS_TOKEN (Generate Access Token) để kết nối Fanpage.")

    # Support User Access Token (auto-list all managed Fanpages & their Page Tokens)
    try:
        pages_qs = urllib.parse.urlencode(
            {"access_token": page_token, "fields": "id,name,access_token,tasks", "limit": "100"}
        )
        pages_data = json_request(f"https://graph.facebook.com/{GRAPH_VERSION}/me/accounts?{pages_qs}")
        raw_pages = pages_data.get("data")
        pages: list[dict[str, Any]] = []
        if isinstance(raw_pages, list):
            for item in raw_pages:
                if not isinstance(item, dict):
                    continue
                pid = str(item.get("id") or "").strip()
                ptok = str(item.get("access_token") or "").strip()
                if pid and ptok:
                    pages.append(
                        {
                            "id": pid,
                            "name": str(item.get("name") or pid),
                            "access_token": ptok,
                            "url": f"https://www.facebook.com/{pid}",
                        }
                    )
        if pages:
            if page_id:
                matched = [p for p in pages if p["id"] == page_id]
                if matched:
                    pages = matched
            return {
                "ok": True,
                "user_access_token": page_token,
                "pages": pages,
                "connected_at": now_iso(),
            }
    except RuntimeError:
        pass

    # Otherwise treat as direct Page Access Token (auto-discover Page ID via /me if blank)
    target = urllib.parse.quote(page_id, safe="") if page_id else "me"
    query = urllib.parse.urlencode({"fields": "id,name", "access_token": page_token})
    page = json_request(f"https://graph.facebook.com/{GRAPH_VERSION}/{target}?{query}")
    verified_id = str(page.get("id") or "").strip()
    if not verified_id:
        raise RuntimeError("META_ACCESS_TOKEN không trả về thông tin Fanpage hợp lệ.")
    return {
        "ok": True,
        "user_access_token": "",
        "pages": [
            {
                "id": verified_id,
                "name": str(page.get("name") or verified_id),
                "access_token": page_token,
                "url": f"https://www.facebook.com/{verified_id}",
            }
        ],
        "connected_at": now_iso(),
    }


def connect_facebook(env: dict[str, str]) -> dict[str, Any]:
    if env.get("META_ACCESS_TOKEN", "").strip():
        return connect_facebook_with_page_token(env)
    app_id, app_secret = facebook_config(env)
    state = secrets.token_urlsafe(32)
    query = urllib.parse.urlencode(
        {
            "client_id": app_id,
            "redirect_uri": OAUTH_RELAY_URL,
            "state": state,
            "response_type": "code",
            "scope": ",".join(FACEBOOK_SCOPES),
        }
    )
    callback = run_oauth_authorization(
        f"https://www.facebook.com/{GRAPH_VERSION}/dialog/oauth?{query}",
        state,
    )
    token_qs = urllib.parse.urlencode(
        {
            "client_id": app_id,
            "client_secret": app_secret,
            "redirect_uri": OAUTH_RELAY_URL,
            "code": callback["code"],
        }
    )
    short_data = json_request(f"https://graph.facebook.com/{GRAPH_VERSION}/oauth/access_token?{token_qs}")
    short_token = str(short_data.get("access_token") or "")
    if not short_token:
        raise RuntimeError("Facebook không trả về access token.")
    long_qs = urllib.parse.urlencode(
        {
            "grant_type": "fb_exchange_token",
            "client_id": app_id,
            "client_secret": app_secret,
            "fb_exchange_token": short_token,
        }
    )
    long_data = json_request(f"https://graph.facebook.com/{GRAPH_VERSION}/oauth/access_token?{long_qs}")
    user_token = str(long_data.get("access_token") or short_token)
    pages_qs = urllib.parse.urlencode(
        {"access_token": user_token, "fields": "id,name,access_token,tasks", "limit": "100"}
    )
    pages_data = json_request(f"https://graph.facebook.com/{GRAPH_VERSION}/me/accounts?{pages_qs}")
    raw_pages = pages_data.get("data")
    pages: list[dict[str, Any]] = []
    if isinstance(raw_pages, list):
        for item in raw_pages:
            if not isinstance(item, dict):
                continue
            page_id = str(item.get("id") or "")
            token = str(item.get("access_token") or "")
            if page_id and token:
                pages.append(
                    {
                        "id": page_id,
                        "name": str(item.get("name") or page_id),
                        "access_token": token,
                        "url": f"https://www.facebook.com/{page_id}",
                    }
                )
    if not pages:
        raise RuntimeError("Tài khoản Facebook chưa cấp quyền quản lý Fanpage nào cho ứng dụng.")
    return {
        "ok": True,
        "user_access_token": user_token,
        "pages": pages,
        "connected_at": now_iso(),
    }


def connect_tiktok(env: dict[str, str]) -> dict[str, Any]:
    client_key, client_secret = tiktok_config(env)
    state = secrets.token_urlsafe(32)
    code_verifier = secrets.token_urlsafe(64)
    code_challenge = base64.urlsafe_b64encode(
        hashlib.sha256(code_verifier.encode("ascii")).digest()
    ).decode("ascii").rstrip("=")
    query = urllib.parse.urlencode(
        {
            "client_key": client_key,
            "scope": TIKTOK_SCOPES,
            "response_type": "code",
            "redirect_uri": OAUTH_RELAY_URL,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
    )
    callback = run_oauth_authorization(f"https://www.tiktok.com/v2/auth/authorize/?{query}", state)
    tokens = json_request(
        "https://open.tiktokapis.com/v2/oauth/token/",
        method="POST",
        form={
            "client_key": client_key,
            "client_secret": client_secret,
            "code": callback["code"],
            "grant_type": "authorization_code",
            "redirect_uri": OAUTH_RELAY_URL,
            "code_verifier": code_verifier,
        },
    )
    access_token = str(tokens.get("access_token") or "")
    refresh_token = str(tokens.get("refresh_token") or "")
    if not access_token:
        raise RuntimeError("TikTok không trả về access token.")
    creator_info: dict[str, Any] = {}
    try:
        creator_response = json_request(
            "https://open.tiktokapis.com/v2/post/publish/creator_info/query/",
            method="POST",
            headers={"Authorization": f"Bearer {access_token}"},
            payload={},
        )
        raw_data = creator_response.get("data")
        if isinstance(raw_data, dict):
            creator_info = raw_data
    except RuntimeError:
        creator_info = {}
    return {
        "ok": True,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "expires_in": int(tokens.get("expires_in") or 0),
        "refresh_expires_in": int(tokens.get("refresh_expires_in") or 0),
        "open_id": str(tokens.get("open_id") or ""),
        "scope": str(tokens.get("scope") or TIKTOK_SCOPES),
        "creator": creator_info,
        "connected_at": now_iso(),
    }


class ConfigStore:
    def __init__(self, app_root: Path):
        self.app_root = app_root
        self.env_path = app_root / ".env"
        self.state_path = app_root / "channel-connections.json"

    def load_state(self) -> dict[str, Any]:
        if not self.state_path.is_file():
            return {"version": 1, "channels": {}}
        try:
            value = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(value, dict):
                if not isinstance(value.get("channels"), dict):
                    value["channels"] = {}
                return value
        except (OSError, ValueError):
            pass
        return {"version": 1, "channels": {}}

    def save_channel(self, channel: str, data: dict[str, Any], env_updates: dict[str, str]) -> None:
        state = self.load_state()
        channels = state.setdefault("channels", {})
        channels[channel] = data
        state["updated_at"] = now_iso()
        self.app_root.mkdir(parents=True, exist_ok=True)
        temp = self.state_path.with_suffix(".json.tmp")
        temp.write_text(
            json.dumps(state, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        os.replace(temp, self.state_path)
        restrict_private_path(self.state_path)
        update_env_file(self.env_path, env_updates)


class ConnectWizard:
    def __init__(self, app_root: Path):
        self.store = ConfigStore(app_root)
        self.env = load_env(self.store.env_path)
        self.root = None
        self.status_labels: dict[str, Any] = {}
        self.buttons: list[Any] = []
        self.log_box = None
        self.summary_var = None

    def run(self) -> int:
        import tkinter as tk
        from tkinter import ttk

        self.root = tk.Tk()
        self.root.title("Kết nối kênh · Đăng Bài Đa Kênh")
        self.root.geometry("780x660")
        self.root.minsize(700, 590)
        self.root.configure(background="#F8FAFC")
        try:
            self.root.iconname("Em Trợ Lý")
        except tk.TclError:
            pass

        style = ttk.Style(self.root)
        try:
            style.theme_use("vista" if os.name == "nt" else "clam")
        except tk.TclError:
            pass
        style.configure("Title.TLabel", font=("Segoe UI Semibold", 18), foreground="#0F172A")
        style.configure("Sub.TLabel", font=("Segoe UI", 10), foreground="#64748B")
        style.configure("Card.TFrame", background="#FFFFFF")
        style.configure("CardTitle.TLabel", font=("Segoe UI Semibold", 12), background="#FFFFFF", foreground="#0F172A")
        style.configure("CardBody.TLabel", font=("Segoe UI", 9), background="#FFFFFF", foreground="#64748B")
        style.configure("Status.TLabel", font=("Segoe UI Semibold", 9), background="#FFFFFF")
        style.configure("Action.TButton", font=("Segoe UI Semibold", 10), padding=(14, 8))

        shell = ttk.Frame(self.root, padding=24)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Kết nối kênh đăng bài", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text=(
                "Bấm từng nền tảng, đăng nhập trên trang chính thức và cấp quyền. "
                "Wizard tự lưu kết nối sau khi bạn xác nhận."
            ),
            style="Sub.TLabel",
            wraplength=710,
        ).pack(anchor="w", pady=(5, 16))

        self.summary_var = tk.StringVar(value=self.summary_text())
        ttk.Label(shell, textvariable=self.summary_var, style="Sub.TLabel", wraplength=710).pack(
            anchor="w", pady=(0, 12)
        )

        channels = (
            ("facebook", "Facebook Fanpage", "Chọn Fanpage sau khi đăng nhập Facebook."),
            ("google", "Google Sheet & YouTube", "Tự tạo Sheet lịch đăng và chọn kênh YouTube."),
            ("tiktok", "TikTok", "Đăng nhập để cấp quyền tải và đăng video."),
        )
        for key, title, description in channels:
            card = ttk.Frame(shell, style="Card.TFrame", padding=15)
            card.pack(fill="x", pady=(0, 10))
            card.columnconfigure(0, weight=1)
            ttk.Label(card, text=title, style="CardTitle.TLabel").grid(row=0, column=0, sticky="w")
            status = ttk.Label(card, text="", style="Status.TLabel")
            status.grid(row=0, column=1, sticky="e", padx=(10, 14))
            self.status_labels[key] = status
            ttk.Label(card, text=description, style="CardBody.TLabel").grid(
                row=1, column=0, sticky="w", pady=(4, 0)
            )
            button = ttk.Button(
                card,
                text="Kết nối",
                style="Action.TButton",
                command=lambda channel=key: self.connect(channel),
            )
            button.grid(row=0, column=2, rowspan=2, sticky="e")
            self.buttons.append(button)
        self.refresh_statuses()

        log_frame = ttk.LabelFrame(shell, text="Nhật ký", padding=10)
        log_frame.pack(fill="both", expand=True, pady=(3, 10))
        self.log_box = tk.Text(
            log_frame,
            height=8,
            wrap="word",
            font=("Consolas", 9),
            background="#F8FAFC",
            foreground="#334155",
            relief="flat",
            borderwidth=0,
        )
        self.log_box.pack(fill="both", expand=True)
        self.log_box.configure(state="disabled")

        bottom = ttk.Frame(shell)
        bottom.pack(fill="x")
        ttk.Button(bottom, text="Làm mới trạng thái", command=self.reload).pack(side="left")
        ttk.Button(bottom, text="Mở cấu hình", command=self.open_config).pack(side="left", padx=(8, 0))
        ttk.Button(bottom, text="Đóng", command=self.root.destroy).pack(side="right")
        self.log("Sẵn sàng. Mỗi nền tảng chỉ cần xác nhận quyền một lần.")
        self.root.mainloop()
        return 0

    def reload(self) -> None:
        self.env = load_env(self.store.env_path)
        self.refresh_statuses()
        self.summary_var.set(self.summary_text())

    def summary_text(self) -> str:
        statuses = channel_readiness(self.env)
        parts: list[str] = []
        for status in statuses.values():
            if status["ready"]:
                mode = "nhập token" if status["mode"] == "token" else "OAuth"
                parts.append(f"{status['label']}: sẵn sàng ({mode})")
            else:
                parts.append(
                    f"{status['label']}: thiếu " + ", ".join(status["missing"])
                )
        return "Mỗi nền tảng hoạt động độc lập. " + "; ".join(parts) + "."

    def refresh_statuses(self) -> None:
        state = self.store.load_state()
        channels = state.get("channels") if isinstance(state.get("channels"), dict) else {}
        status_text: dict[str, str] = {
            "facebook": "Chưa kết nối",
            "google": "Chưa kết nối",
            "tiktok": "Chưa kết nối",
        }
        facebook = channels.get("facebook") if isinstance(channels.get("facebook"), dict) else {}
        if facebook.get("pages"):
            names = [str(page.get("name") or "") for page in facebook["pages"] if isinstance(page, dict)]
            status_text["facebook"] = "Đã kết nối · " + ", ".join(name for name in names if name)
        google = channels.get("google") if isinstance(channels.get("google"), dict) else {}
        if google.get("sheet") and google.get("channels"):
            status_text["google"] = "Đã kết nối · Google Sheet & YouTube"
        elif google.get("sheet"):
            status_text["google"] = "Đã kết nối Sheet · chưa lưu kênh YouTube"
        tiktok = channels.get("tiktok") if isinstance(channels.get("tiktok"), dict) else {}
        if tiktok.get("access_token"):
            creator = tiktok.get("creator") if isinstance(tiktok.get("creator"), dict) else {}
            username = str(creator.get("username") or "TikTok")
            status_text["tiktok"] = "Đã kết nối · " + username
        readiness = channel_readiness(self.env)
        for key, status in readiness.items():
            if status_text[key].startswith("Đã kết nối"):
                continue
            if status["ready"]:
                status_text[key] = (
                    "Sẵn sàng dùng token"
                    if status["mode"] == "token"
                    else "Sẵn sàng kết nối"
                )
            else:
                status_text[key] = "Chưa cấu hình · thiếu " + ", ".join(status["missing"])
        for key, label in self.status_labels.items():
            color = ("#15803D" if status_text[key].startswith("Đã") else "#2563EB" if status_text[key].startswith("Sẵn sàng") else "#64748B")
            label.configure(text=status_text[key], foreground=color)

    def log(self, message: str) -> None:
        if not self.log_box:
            return
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.log_box.configure(state="normal")
        self.log_box.insert("end", f"[{timestamp}] {message}\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def set_busy(self, busy: bool) -> None:
        state = "disabled" if busy else "normal"
        for button in self.buttons:
            button.configure(state=state)

    def connect(self, channel: str) -> None:
        self.reload()
        try:
            if channel == "facebook":
                if has_env_values(self.env, ("META_ACCESS_TOKEN", "META_PAGE_ID")):
                    message = "Đang kiểm tra Page Access Token và Fanpage đã nhập."
                else:
                    facebook_config(self.env)
                    message = "Đang mở Facebook. Hãy đăng nhập và bấm Cho phép."
            elif channel == "google":
                google_config(self.env)
                message = "Đang mở Google. Hãy chọn tài khoản và bấm Cho phép."
            else:
                tiktok_config(self.env)
                message = "Đang mở TikTok. Hãy đăng nhập và bấm Ủy quyền."
        except RuntimeError as exc:
            self.log(str(exc))
            from tkinter import messagebox

            messagebox.showwarning("Chưa cấu hình", str(exc), parent=self.root)
            return
        self.set_busy(True)
        self.log(message)
        threading.Thread(target=self._connect_worker, args=(channel,), daemon=True).start()

    def _connect_worker(self, channel: str) -> None:
        try:
            if channel == "facebook":
                result = connect_facebook(self.env)
                pages = result.get("pages") if isinstance(result.get("pages"), list) else []
                self.root.after(0, self.finish_facebook, result)
            elif channel == "google":
                result = connect_google(self.env)
                channels = result.get("channels") if isinstance(result.get("channels"), list) else []
                self.root.after(0, self.finish_google, result, channels)
            else:
                result = connect_tiktok(self.env)
                self.root.after(0, self.finish_tiktok, result)
        except Exception as exc:  # noqa: BLE001 - hiển thị lỗi OAuth cho người dùng
            self.root.after(0, self.finish_error, exc)

    def finish_error(self, exc: Exception) -> None:
        self.set_busy(False)
        message = str(exc).strip() or exc.__class__.__name__
        self.log("Lỗi: " + message)
        from tkinter import messagebox

        messagebox.showerror("Không thể kết nối", message, parent=self.root)

    def open_config(self) -> None:
        path = self.store.env_path
        try:
            if os.name == "nt":
                os.startfile(str(path))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                import subprocess

                subprocess.Popen(["open", str(path)])
            else:
                import subprocess

                subprocess.Popen(["xdg-open", str(path)])
        except OSError as exc:
            self.log(f"Không mở được cấu hình: {exc}")


def choose_channel_dialog(
    parent: Any,
    title: str,
    items: list[dict[str, Any]],
    *,
    allow_multiple: bool = True,
) -> list[dict[str, Any]]:
    import tkinter as tk
    from tkinter import ttk

    if not items:
        return []
    dialog = tk.Toplevel(parent)
    dialog.title(title)
    dialog.geometry("540x390")
    dialog.transient(parent)
    dialog.grab_set()
    result: list[dict[str, Any]] = []
    frame = ttk.Frame(dialog, padding=18)
    frame.pack(fill="both", expand=True)
    ttk.Label(
        frame,
        text="Chọn một hoặc nhiều mục bên dưới rồi bấm Lưu kết nối." if allow_multiple else "Chọn một mục bên dưới.",
    ).pack(anchor="w", pady=(0, 9))
    listbox = tk.Listbox(
        frame,
        selectmode=tk.MULTIPLE if allow_multiple else tk.BROWSE,
        font=("Segoe UI", 10),
        activestyle="none",
        exportselection=False,
    )
    for item in items:
        listbox.insert("end", str(item.get("name") or item.get("id") or "Không tên"))
    listbox.pack(fill="both", expand=True)
    if items:
        listbox.selection_set(0)

    def accept() -> None:
        nonlocal result
        result = [items[int(index)] for index in listbox.curselection()]
        dialog.destroy()

    buttons = ttk.Frame(frame)
    buttons.pack(fill="x", pady=(12, 0))
    ttk.Button(buttons, text="Hủy", command=dialog.destroy).pack(side="right")
    ttk.Button(buttons, text="Lưu kết nối", command=accept).pack(side="right", padx=(0, 8))
    dialog.wait_window()
    return result


class WizardView(ConnectWizard):
    def _connect_worker(self, channel: str) -> None:
        try:
            if channel == "facebook":
                result = connect_facebook(self.env)
                self.root.after(0, self.finish_facebook, result)
            elif channel == "google":
                result = connect_google(self.env)
                self.root.after(0, self.finish_google, result, result.get("channels") or [])
            else:
                result = connect_tiktok(self.env)
                self.root.after(0, self.finish_tiktok, result)
        except Exception as exc:  # noqa: BLE001
            self.root.after(0, self.finish_error, exc)

    def finish_facebook(self, result: dict[str, Any]) -> None:
        pages = result.get("pages") if isinstance(result.get("pages"), list) else []
        selected = choose_channel_dialog(self.root, "Chọn Fanpage", pages, allow_multiple=True)
        if not selected:
            self.set_busy(False)
            self.log("Đã đăng nhập Facebook nhưng chưa lưu Fanpage nào.")
            return
        data = {
            "connected_at": result.get("connected_at") or now_iso(),
            "user_access_token": result.get("user_access_token", ""),
            "pages": selected,
        }
        primary = selected[0]
        self.store.save_channel(
            "facebook",
            data,
            {
                "META_ACCESS_TOKEN": str(primary.get("access_token") or ""),
                "META_PAGE_ID": str(primary.get("id") or ""),
                "META_PAGE_NAME": str(primary.get("name") or ""),
            },
        )
        self.set_busy(False)
        self.reload()
        self.log(f"Đã lưu {len(selected)} Fanpage: " + ", ".join(str(p.get("name") or "") for p in selected))

    def finish_google(self, result: dict[str, Any], channels: list[dict[str, Any]]) -> None:
        selected = choose_channel_dialog(self.root, "Chọn kênh YouTube", channels, allow_multiple=True)
        if not selected and channels:
            # Google Sheet remains useful even when the customer has no YouTube channel.
            selected = []
        sheet = result.get("sheet") if isinstance(result.get("sheet"), dict) else {}
        primary = selected[0] if selected else {}
        data = {
            "connected_at": result.get("connected_at") or now_iso(),
            "refresh_token": result.get("refresh_token", ""),
            "sheet": sheet,
            "channels": selected,
        }
        self.store.save_channel(
            "google",
            data,
            {
                "GOOGLE_OAUTH_REFRESH_TOKEN": str(result.get("refresh_token") or ""),
                "GOOGLE_SHEET_ID": str(sheet.get("id") or ""),
                "GOOGLE_SHEET_URL": str(sheet.get("url") or ""),
                "YOUTUBE_CHANNEL_ID": str(primary.get("id") or ""),
                "YOUTUBE_CHANNEL_NAME": str(primary.get("name") or ""),
            },
        )
        self.set_busy(False)
        self.reload()
        sheet_url = str(sheet.get("url") or "")
        self.log("Đã tạo Google Sheet: " + (sheet_url or "thành công"))
        if selected:
            self.log("Đã chọn " + ", ".join(str(c.get("name") or "") for c in selected))
        elif not channels:
            self.log("Tài khoản Google chưa có kênh YouTube. Có thể kết nối YouTube sau.")

    def finish_tiktok(self, result: dict[str, Any]) -> None:
        data = {
            "connected_at": result.get("connected_at") or now_iso(),
            "access_token": result.get("access_token", ""),
            "refresh_token": result.get("refresh_token", ""),
            "expires_in": result.get("expires_in", 0),
            "refresh_expires_in": result.get("refresh_expires_in", 0),
            "open_id": result.get("open_id", ""),
            "scope": result.get("scope", TIKTOK_SCOPES),
            "creator": result.get("creator") or {},
        }
        self.store.save_channel(
            "tiktok",
            data,
            {
                "TIKTOK_ACCESS_TOKEN": str(data.get("access_token") or ""),
                "TIKTOK_REFRESH_TOKEN": str(data.get("refresh_token") or ""),
                "TIKTOK_OPEN_ID": str(data.get("open_id") or ""),
            },
        )
        self.set_busy(False)
        self.reload()
        self.log("Đã kết nối TikTok và lưu token tự động.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-root", type=Path, default=default_app_root())
    parser.add_argument("--check", action="store_true", help="Kiểm tra cấu hình mà không mở giao diện")
    args = parser.parse_args()
    app_root = args.app_root.expanduser().resolve()
    if args.check:
        env_path = app_root / ".env"
        env = load_env(env_path)
        channels = channel_readiness(env)
        ok = any(status["ready"] for status in channels.values())
        print(
            json.dumps(
                {"ok": ok, "env_path": str(env_path), "channels": channels},
                ensure_ascii=False,
            )
        )
        return 0 if ok else 2
    try:
        return WizardView(app_root).run()
    except Exception:  # noqa: BLE001 - giữ log chẩn đoán khi thiếu Tkinter
        log_path = app_root / "channel-connector-error.log"
        try:
            app_root.mkdir(parents=True, exist_ok=True)
            log_path.write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        raise


if __name__ == "__main__":
    raise SystemExit(main())
