#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Meta OAuth & Page Token connector wizard for Chăm Sóc Fanpage AI."""

from __future__ import annotations

import argparse
import html
import http.server
import json
import queue
import secrets
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.config import get_app_root, parse_env_file, update_env_file  # noqa: E402
from app.graph_api import MetaGraphClient  # noqa: E402


CALLBACK_PORT = 18766
CALLBACK_PATH = "/callback"
OAUTH_RELAY_URL = "https://workanhlaptrinh123.github.io/openclaw-video-factory/oauth-callback.html"
GRAPH_VERSION = "v22.0"
FACEBOOK_SCOPES = [
    "pages_show_list",
    "pages_read_engagement",
    "pages_manage_engagement",
    "pages_messaging",
    "pages_manage_metadata",
]


def _json_request(url: str, *, params: dict[str, Any] | None = None, form: dict[str, Any] | None = None) -> dict[str, Any]:
    if params:
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}{urllib.parse.urlencode(params)}"
    body = urllib.parse.urlencode(form).encode("utf-8") if form is not None else None
    headers = {"Accept": "application/json"}
    if form is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST" if form is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read(2 * 1024 * 1024).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read(256 * 1024).decode("utf-8", "replace")
        raise RuntimeError(f"Meta HTTP {exc.code}: {detail[:300]}") from exc


def fetch_managed_pages(user_token: str, graph_base: str = "https://graph.facebook.com") -> list[dict[str, str]]:
    data = _json_request(
        f"{graph_base.rstrip('/')}/{GRAPH_VERSION}/me/accounts",
        params={"access_token": user_token, "fields": "id,name,access_token", "limit": 50},
    )
    pages: list[dict[str, str]] = []
    for item in list(data.get("data") or []):
        pid = str(item.get("id") or "").strip()
        pname = str(item.get("name") or "").strip()
        ptoken = str(item.get("access_token") or "").strip()
        if pid and ptoken:
            pages.append({"id": pid, "name": pname or pid, "access_token": ptoken})
    return pages


def exchange_meta_code(
    *,
    app_id: str,
    app_secret: str,
    code: str,
    redirect_uri: str,
    graph_base: str = "https://graph.facebook.com",
) -> str:
    base = graph_base.rstrip("/")
    short_res = _json_request(
        f"{base}/{GRAPH_VERSION}/oauth/access_token",
        params={
            "client_id": app_id,
            "client_secret": app_secret,
            "redirect_uri": redirect_uri,
            "code": code,
        },
    )
    short_tok = str(short_res.get("access_token") or "").strip()
    if not short_tok:
        raise RuntimeError("Không nhận được User Access Token từ Meta.")
    try:
        long_res = _json_request(
            f"{base}/{GRAPH_VERSION}/oauth/access_token",
            params={
                "grant_type": "fb_exchange_token",
                "client_id": app_id,
                "client_secret": app_secret,
                "fb_exchange_token": short_tok,
            },
        )
        return str(long_res.get("access_token") or short_tok).strip()
    except Exception:
        return short_tok


def run_connector_wizard(app_root: Path, *, port: int = CALLBACK_PORT, open_browser: bool = True) -> None:
    env_path = app_root / ".env"
    state_lock = threading.Lock()
    oauth_state: dict[str, Any] = {"token": "", "pages": [], "error": ""}
    done_event = threading.Event()
    csrf = secrets.token_urlsafe(16)

    def render_page(notice: str = "", error: str = "") -> str:
        env = parse_env_file(env_path)
        has_oauth = bool(env.get("META_APP_ID", "").strip() and env.get("META_APP_SECRET", "").strip())
        cur_page = env.get("META_PAGE_NAME", "").strip() or env.get("META_PAGE_ID", "").strip()
        cur_id = env.get("META_PAGE_ID", "").strip()
        with state_lock:
            pages = list(oauth_state["pages"])
            err_msg = error or str(oauth_state.get("error") or "")

        status_html = (
            f"<div class='ok'>Đã kết nối: <strong>{html.escape(cur_page)}</strong> (<code>{html.escape(cur_id)}</code>)</div>"
            if cur_id and env.get("META_ACCESS_TOKEN", "").strip()
            else "<div class='warn'>Chưa có Page Token hoặc Page ID hợp lệ.</div>"
        )
        notice_html = f"<div class='ok'>{html.escape(notice)}</div>" if notice else ""
        err_html = f"<div class='err'>{html.escape(err_msg)}</div>" if err_msg else ""

        pages_html = ""
        if pages:
            opts = "".join(
                f"<option value='{html.escape(p['id'])}'>{html.escape(p['name'])} ({html.escape(p['id'])})</option>"
                for p in pages
            )
            pages_html = f"""
            <div class='card'>
              <h3>Chọn Fanpage từ tài khoản Facebook vừa đăng nhập</h3>
              <form method='POST' action='/select-page'>
                <input type='hidden' name='csrf' value='{html.escape(csrf)}' />
                <select name='page_id'>{opts}</select>
                <div style='margin-top:10px'><button class='primary' type='submit'>Lưu Fanpage đã chọn</button></div>
              </form>
            </div>
            """

        oauth_btn = (
            "<a class='btn primary' href='/start-oauth'>Đăng nhập Facebook &amp; Chọn Fanpage (OAuth)</a>"
            if has_oauth
            else "<span class='muted'>Để dùng OAuth 1 chạm, hãy nhập thêm META_APP_ID và META_APP_SECRET trong Kho ứng dụng.</span>"
        )

        return f"""<!doctype html>
<html lang='vi'><head><meta charset='utf-8'/><title>Kết nối Fanpage — Em Trợ Lý</title>
<style>
  body {{ font-family: "Segoe UI", sans-serif; background:#f8fafc; color:#0f172a; margin:0; padding:24px; }}
  .wrap {{ max-width:680px; margin:0 auto; }}
  .card {{ background:#fff; border:1px solid #e2e8f0; border-radius:12px; padding:18px; margin-bottom:14px; }}
  input, select {{ width:100%; padding:9px 10px; border:1px solid #cbd5e1; border-radius:8px; margin-top:6px; box-sizing:border-box; }}
  button, .btn {{ display:inline-block; text-decoration:none; border:1px solid #cbd5e1; background:#fff; color:#0f172a; padding:9px 14px; border-radius:8px; font-weight:600; cursor:pointer; }}
  .primary {{ background:#2563eb; border-color:#2563eb; color:#fff; }}
  .ok {{ background:#ecfdf5; border:1px solid #a7f3d0; color:#065f46; padding:10px 12px; border-radius:8px; margin-bottom:10px; }}
  .warn {{ background:#fffbeb; border:1px solid #fde68a; color:#92400e; padding:10px 12px; border-radius:8px; margin-bottom:10px; }}
  .err {{ background:#fef2f2; border:1px solid #fecaca; color:#b91c1c; padding:10px 12px; border-radius:8px; margin-bottom:10px; }}
  .muted {{ color:#64748b; font-size:13px; }}
</style></head>
<body><div class='wrap'>
  <h2>Kết nối Fanpage cho Chăm Sóc Fanpage AI</h2>
  {status_html}{notice_html}{err_html}{pages_html}
  <div class='card'>
    <h3>Cách 1: Kết nối nhanh qua Meta OAuth</h3>
    <p class='muted'>Redirect URI cần khai báo trong Meta App: <code>{html.escape(OAUTH_RELAY_URL)}</code></p>
    {oauth_btn}
  </div>
  <div class='card'>
    <h3>Cách 2: Dán Page Access Token trực tiếp</h3>
    <p class='muted'>Wizard sẽ tự gọi Meta Graph API kiểm tra Token và tự lấy tên Fanpage + Page ID.</p>
    <form method='POST' action='/save-token'>
      <input type='hidden' name='csrf' value='{html.escape(csrf)}' />
      <label>Page Access Token</label>
      <input name='page_token' type='password' placeholder='EAA...' required />
      <label>Page ID (tùy chọn — bỏ trống để tự nhận)</label>
      <input name='page_id' placeholder='Để trống để tự động phát hiện' />
      <div style='margin-top:12px'><button class='primary' type='submit'>Kiểm tra &amp; Lưu Token</button></div>
    </form>
  </div>
  <form method='POST' action='/close'><input type='hidden' name='csrf' value='{html.escape(csrf)}' /><button type='submit'>Đóng Wizard</button></form>
</div></body></html>"""

    expected_state_box = {"val": ""}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_html(self, body: str, code: int = 200) -> None:
            raw = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/":
                env_now = parse_env_file(env_path)
                saved_tok = env_now.get("META_ACCESS_TOKEN", "").strip()
                auto_notice = ""
                if saved_tok:
                    try:
                        client = MetaGraphClient(graph_base_url=env_now.get("META_GRAPH_BASE_URL", "https://graph.facebook.com"))
                        resolved = client.resolve_smart_token(
                            saved_tok,
                            preferred_page_id=env_now.get("META_PAGE_ID", "").strip(),
                            app_id=env_now.get("META_APP_ID", "").strip(),
                            app_secret=env_now.get("META_APP_SECRET", "").strip(),
                        )
                        if resolved.get("mode") == "connected" and isinstance(resolved.get("page"), dict):
                            p = resolved["page"]
                            if p["page_id"] != env_now.get("META_PAGE_ID", "").strip() or p["access_token"] != saved_tok:
                                update_env_file(
                                    env_path,
                                    {
                                        "META_ACCESS_TOKEN": p["access_token"],
                                        "META_PAGE_ID": p["page_id"],
                                        "META_PAGE_NAME": p["page_name"],
                                        "BRAND_NAME": p["page_name"],
                                    },
                                )
                            auto_notice = f"Đã tự động nhận diện Fanpage từ META_ACCESS_TOKEN: {p['page_name']} ({p['page_id']})"
                        elif resolved.get("pages"):
                            with state_lock:
                                oauth_state["pages"] = [
                                    {"id": p["page_id"], "name": p["page_name"], "access_token": p["access_token"]}
                                    for p in resolved["pages"]
                                ]
                            auto_notice = "Đã đọc danh sách Fanpage từ Token — hãy chọn Fanpage ở khung bên dưới."
                    except Exception:
                        pass
                self._send_html(render_page(notice=auto_notice))
                return
            if parsed.path == "/start-oauth":
                env = parse_env_file(env_path)
                app_id = env.get("META_APP_ID", "").strip()
                app_secret = env.get("META_APP_SECRET", "").strip()
                if not app_id or not app_secret:
                    self._send_html(render_page(error="Thiếu META_APP_ID hoặc META_APP_SECRET."), 400)
                    return
                nonce = secrets.token_urlsafe(16)
                expected_state_box["val"] = nonce
                local_cb = f"http://127.0.0.1:{self.server.server_address[1]}{CALLBACK_PATH}"
                payload = json.dumps({"state": nonce, "redirect": local_cb}, separators=(",", ":"))
                query = urllib.parse.urlencode(
                    {
                        "client_id": app_id,
                        "redirect_uri": OAUTH_RELAY_URL,
                        "scope": ",".join(FACEBOOK_SCOPES),
                        "response_type": "code",
                        "state": payload,
                    }
                )
                self.send_response(302)
                self.send_header("Location", f"https://www.facebook.com/{GRAPH_VERSION}/dialog/oauth?{query}")
                self.end_headers()
                return
            if parsed.path == CALLBACK_PATH:
                qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
                vals = {k: v[0] for k, v in qs.items() if v}
                if vals.get("error"):
                    with state_lock:
                        oauth_state["error"] = vals.get("error_description") or vals.get("error") or "OAuth bị từ chối"
                    self._send_html(render_page(), 400)
                    return
                code = vals.get("code", "")
                got_state = vals.get("state", "")
                if not code or got_state != expected_state_box["val"]:
                    with state_lock:
                        oauth_state["error"] = "Phiên OAuth không khớp state bảo mật."
                    self._send_html(render_page(), 400)
                    return
                env = parse_env_file(env_path)
                try:
                    user_tok = exchange_meta_code(
                        app_id=env.get("META_APP_ID", "").strip(),
                        app_secret=env.get("META_APP_SECRET", "").strip(),
                        code=code,
                        redirect_uri=OAUTH_RELAY_URL,
                        graph_base=env.get("META_GRAPH_BASE_URL", "https://graph.facebook.com"),
                    )
                    pages = fetch_managed_pages(user_tok, env.get("META_GRAPH_BASE_URL", "https://graph.facebook.com"))
                    with state_lock:
                        oauth_state["token"] = user_tok
                        oauth_state["pages"] = pages
                        oauth_state["error"] = "" if pages else "Tài khoản Facebook này chưa quản lý Fanpage nào."
                    if len(pages) == 1:
                        p = pages[0]
                        update_env_file(
                            env_path,
                            {
                                "META_ACCESS_TOKEN": p["access_token"],
                                "META_PAGE_ID": p["id"],
                                "META_PAGE_NAME": p["name"],
                                "BRAND_NAME": p["name"],
                            },
                        )
                        self._send_html(render_page(notice=f"Đã tự động kết nối Fanpage: {p['name']} ({p['id']})"))
                        return
                except Exception as exc:
                    with state_lock:
                        oauth_state["error"] = str(exc)
                self._send_html(render_page())
                return
            self.send_error(404)

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or "0")
            raw = self.rfile.read(min(length, 65536)).decode("utf-8", "replace")
            form = {k: v[0] for k, v in urllib.parse.parse_qs(raw, keep_blank_values=True).items()}
            if form.get("csrf") != csrf:
                self._send_html(render_page(error="CSRF token không hợp lệ."), 403)
                return

            if self.path == "/save-token":
                token_val = form.get("page_token", "").strip()
                page_id_val = form.get("page_id", "").strip()
                env = parse_env_file(env_path)
                client = MetaGraphClient(graph_base_url=env.get("META_GRAPH_BASE_URL", "https://graph.facebook.com"))
                try:
                    resolved = client.resolve_smart_token(
                        token_val,
                        preferred_page_id=page_id_val,
                        app_id=env.get("META_APP_ID", "").strip(),
                        app_secret=env.get("META_APP_SECRET", "").strip(),
                    )
                    if resolved.get("mode") == "choose_page" and resolved.get("pages"):
                        with state_lock:
                            oauth_state["pages"] = [
                                {"id": p["page_id"], "name": p["page_name"], "access_token": p["access_token"]}
                                for p in resolved["pages"]
                            ]
                        update_env_file(env_path, {"META_ACCESS_TOKEN": token_val})
                        self._send_html(render_page(notice="Token quản lý nhiều Fanpage — hãy chọn Fanpage ở khung bên dưới."))
                        return
                    page = resolved.get("page") or {}
                    pid = str(page.get("page_id") or page_id_val).strip()
                    pname = str(page.get("page_name") or pid).strip()
                    ptok = str(page.get("access_token") or token_val).strip()
                    if not pid:
                        raise RuntimeError("Không xác định được Page ID từ token.")
                    update_env_file(
                        env_path,
                        {
                            "META_ACCESS_TOKEN": ptok,
                            "META_PAGE_ID": pid,
                            "META_PAGE_NAME": pname,
                            "BRAND_NAME": pname,
                        },
                    )
                    self._send_html(render_page(notice=f"Đã xác thực & lưu Fanpage: {pname} ({pid})"))
                except Exception as exc:
                    self._send_html(render_page(error=str(exc)), 400)
                return

            if self.path == "/select-page":
                pid = form.get("page_id", "").strip()
                with state_lock:
                    pages = list(oauth_state["pages"])
                picked = next((p for p in pages if p["id"] == pid), None)
                if not picked:
                    self._send_html(render_page(error="Không tìm thấy Fanpage đã chọn."), 400)
                    return
                update_env_file(
                    env_path,
                    {
                        "META_ACCESS_TOKEN": picked["access_token"],
                        "META_PAGE_ID": picked["id"],
                        "META_PAGE_NAME": picked["name"],
                        "BRAND_NAME": picked["name"],
                    },
                )
                self._send_html(render_page(notice=f"Đã lưu Fanpage: {picked['name']} ({picked['id']})"))
                return

            if self.path == "/close":
                self._send_html("<html><body><h3>Đã đóng Wizard kết nối Fanpage. Bạn có thể đóng tab này.</h3></body></html>")
                done_event.set()
                return

            self.send_error(404)

    try:
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError:
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)

    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    print(f"Wizard kết nối Fanpage đang mở tại {url}", flush=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    if open_browser:
        webbrowser.open(url)
    done_event.wait(timeout=600)
    srv.shutdown()
    srv.server_close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-root", default=None)
    parser.add_argument("--port", type=int, default=CALLBACK_PORT)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    root = get_app_root(args.app_root)
    run_connector_wizard(root, port=args.port, open_browser=not args.no_browser)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
