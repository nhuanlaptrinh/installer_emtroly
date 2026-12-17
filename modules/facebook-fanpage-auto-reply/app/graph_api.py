# -*- coding: utf-8 -*-
"""Meta Graph API client & webhook signature verification (stdlib only)."""

from __future__ import annotations

import hashlib
import hmac
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from . import BOT_ECHO_METADATA


def verify_hub_signature(
    raw_body: bytes,
    sig256: str,
    app_secret: str,
    sig1: str = "",
) -> bool:
    secret = str(app_secret or "").strip()
    if not secret:
        return True
    secret_bytes = secret.encode("utf-8")
    if sig256 and sig256.startswith("sha256="):
        expected256 = "sha256=" + hmac.new(secret_bytes, raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected256, sig256.strip())
    if sig1 and sig1.startswith("sha1="):
        expected1 = "sha1=" + hmac.new(secret_bytes, raw_body, hashlib.sha1).hexdigest()
        return hmac.compare_digest(expected1, sig1.strip())
    return False


class MetaGraphClient:
    def __init__(
        self,
        *,
        graph_base_url: str = "https://graph.facebook.com",
        graph_version: str = "v22.0",
        timeout: int = 25,
    ) -> None:
        self.graph_base_url = graph_base_url.rstrip("/")
        self.graph_version = graph_version.strip("/")
        self.timeout = timeout

    def _endpoint(self, path: str, params: dict[str, Any] | None = None) -> str:
        clean = path.lstrip("/")
        url = f"{self.graph_base_url}/{self.graph_version}/{clean}"
        if params:
            encoded = urllib.parse.urlencode(
                {k: v for k, v in params.items() if v is not None}
            )
            if encoded:
                url = f"{url}?{encoded}"
        return url

    def request_json(
        self,
        path: str,
        *,
        method: str = "GET",
        access_token: str,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        form_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        query = dict(params or {})
        query["access_token"] = access_token
        url = self._endpoint(path, query)

        body: bytes | None = None
        headers = {"Accept": "application/json"}
        if json_body is not None:
            body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        elif form_body is not None:
            body = urllib.parse.urlencode(form_body).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded"

        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read(4 * 1024 * 1024).decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            err_raw = exc.read(512 * 1024).decode("utf-8", errors="replace")
            detail = err_raw.strip()
            try:
                err_obj = json.loads(err_raw)
                err = err_obj.get("error")
                if isinstance(err, dict):
                    detail = str(err.get("message") or err.get("code") or detail)
            except ValueError:
                pass
            raise RuntimeError(f"Meta Graph API HTTP {exc.code}: {detail[:350]}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise RuntimeError(f"Lỗi kết nối Meta Graph API: {exc}") from exc

        try:
            data = json.loads(raw) if raw else {}
        except ValueError as exc:
            raise RuntimeError("Meta Graph API trả về JSON không hợp lệ.") from exc
        if not isinstance(data, dict):
            raise RuntimeError("Meta Graph API trả về dữ liệu không đúng định dạng.")
        return data

    def verify_page_token(self, access_token: str, page_id: str = "") -> dict[str, str]:
        target = page_id.strip() or "me"
        data = self.request_json(
            target,
            access_token=access_token,
            params={"fields": "id,name"},
        )
        return {
            "page_id": str(data.get("id") or "").strip(),
            "page_name": str(data.get("name") or "").strip(),
        }

    def fetch_managed_pages(self, user_access_token: str, limit: int = 50) -> list[dict[str, str]]:
        data = self.request_json(
            "me/accounts",
            access_token=user_access_token,
            params={"fields": "id,name,access_token", "limit": limit},
        )
        pages: list[dict[str, str]] = []
        for item in list(data.get("data") or []):
            pid = str(item.get("id") or "").strip()
            pname = str(item.get("name") or "").strip()
            ptok = str(item.get("access_token") or "").strip()
            if pid and ptok:
                pages.append({"page_id": pid, "page_name": pname or pid, "access_token": ptok})
        return pages

    def exchange_long_lived_token(self, app_id: str, app_secret: str, short_token: str) -> str:
        if not app_id.strip() or not app_secret.strip() or not short_token.strip():
            return short_token.strip()
        try:
            data = self.request_json(
                "oauth/access_token",
                access_token=short_token.strip(),
                params={
                    "grant_type": "fb_exchange_token",
                    "client_id": app_id.strip(),
                    "client_secret": app_secret.strip(),
                    "fb_exchange_token": short_token.strip(),
                },
            )
            return str(data.get("access_token") or short_token).strip()
        except Exception:
            return short_token.strip()

    def exchange_oauth_code(self, *, app_id: str, app_secret: str, code: str, redirect_uri: str) -> str:
        url = self._endpoint(
            "oauth/access_token",
            {
                "client_id": app_id.strip(),
                "client_secret": app_secret.strip(),
                "redirect_uri": redirect_uri,
                "code": code.strip(),
            },
        )
        req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read(1024 * 1024).decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            err_raw = exc.read(256 * 1024).decode("utf-8", errors="replace")
            raise RuntimeError(f"Meta OAuth HTTP {exc.code}: {err_raw[:300]}") from exc
        short_tok = str(data.get("access_token") or "").strip()
        if not short_tok:
            raise RuntimeError("Không nhận được Access Token từ Meta OAuth.")
        return self.exchange_long_lived_token(app_id, app_secret, short_tok)

    def resolve_smart_token(
        self,
        raw_token: str,
        *,
        preferred_page_id: str = "",
        app_id: str = "",
        app_secret: str = "",
    ) -> dict[str, Any]:
        """Accept either a Page Access Token OR a User Access Token and resolve Fanpage(s)."""
        token = raw_token.strip()
        if not token:
            raise RuntimeError("Vui lòng dán Token Facebook trước khi kết nối.")
        upgraded = self.exchange_long_lived_token(app_id, app_secret, token)

        pages: list[dict[str, str]] = []
        try:
            pages = self.fetch_managed_pages(upgraded)
        except Exception:
            pages = []

        if pages:
            want = preferred_page_id.strip()
            if want:
                matched = next((p for p in pages if p["page_id"] == want), None)
                if matched:
                    return {"mode": "connected", "page": matched, "pages": pages}
            if len(pages) == 1:
                return {"mode": "connected", "page": pages[0], "pages": pages, "upgraded_token": upgraded}
            return {"mode": "choose_page", "pages": pages, "upgraded_token": upgraded}

        info = self.verify_page_token(upgraded, preferred_page_id)
        pid = info.get("page_id") or preferred_page_id.strip()
        pname = info.get("page_name") or pid
        if not pid:
            raise RuntimeError("Không xác định được Page ID từ Token này.")
        page_obj = {"page_id": pid, "page_name": pname, "access_token": upgraded}
        return {"mode": "connected", "page": page_obj, "pages": [page_obj]}

    def fetch_recent_posts(self, page_id: str, access_token: str, limit: int = 10) -> list[dict[str, Any]]:
        data = self.request_json(
            f"{page_id}/posts",
            access_token=access_token,
            params={"fields": "id,message,created_time", "limit": limit},
        )
        return list(data.get("data") or [])

    def fetch_recent_posts_with_comments(
        self,
        page_id: str,
        access_token: str,
        *,
        post_limit: int = 8,
        comment_limit: int = 20,
    ) -> list[dict[str, Any]]:
        fields = (
            "id,message,created_time,"
            f"comments.filter(stream).order(reverse_chronological).limit({int(comment_limit)})"
            "{id,message,from,created_time,is_hidden,parent}"
        )
        data = self.request_json(
            f"{page_id}/posts",
            access_token=access_token,
            params={"fields": fields, "limit": post_limit},
        )
        return list(data.get("data") or [])

    def fetch_post_comments(self, post_id: str, access_token: str, limit: int = 25) -> list[dict[str, Any]]:
        data = self.request_json(
            f"{post_id}/comments",
            access_token=access_token,
            params={
                "fields": "id,message,from,created_time,is_hidden,parent",
                "filter": "stream",
                "order": "reverse_chronological",
                "limit": limit,
            },
        )
        return list(data.get("data") or [])

    def like_comment(self, comment_id: str, access_token: str) -> dict[str, Any]:
        return self.request_json(
            f"{comment_id}/likes",
            method="POST",
            access_token=access_token,
            form_body={},
        )

    def reply_to_comment(self, comment_id: str, message: str, access_token: str) -> dict[str, Any]:
        return self.request_json(
            f"{comment_id}/comments",
            method="POST",
            access_token=access_token,
            form_body={"message": message},
        )

    def hide_comment(self, comment_id: str, access_token: str) -> dict[str, Any]:
        return self.request_json(
            comment_id,
            method="POST",
            access_token=access_token,
            form_body={"is_hidden": "true"},
        )

    def send_private_reply(
        self,
        page_id: str,
        comment_id: str,
        message: str,
        access_token: str,
    ) -> dict[str, Any]:
        return self.request_json(
            f"{page_id}/messages",
            method="POST",
            access_token=access_token,
            json_body={
                "recipient": {"comment_id": comment_id},
                "message": {"text": message, "metadata": BOT_ECHO_METADATA},
            },
        )

    def fetch_conversations(self, page_id: str, access_token: str, limit: int = 15) -> list[dict[str, Any]]:
        data = self.request_json(
            f"{page_id}/conversations",
            access_token=access_token,
            params={
                "platform": "messenger",
                "fields": "id,updated_time,participants,messages.limit(10){id,message,from,created_time}",
                "limit": limit,
            },
        )
        return list(data.get("data") or [])

    def send_typing_indicator(
        self,
        page_id: str,
        recipient_psid: str,
        access_token: str,
        action: str = "typing_on",
    ) -> None:
        try:
            self.request_json(
                f"{page_id}/messages",
                method="POST",
                access_token=access_token,
                json_body={
                    "recipient": {"id": recipient_psid},
                    "sender_action": action,
                },
            )
        except Exception:
            pass

    def send_inbox_message(
        self,
        page_id: str,
        recipient_psid: str,
        text: str,
        access_token: str,
        *,
        metadata: str = BOT_ECHO_METADATA,
    ) -> dict[str, Any]:
        return self.request_json(
            f"{page_id}/messages",
            method="POST",
            access_token=access_token,
            json_body={
                "messaging_type": "RESPONSE",
                "recipient": {"id": recipient_psid},
                "message": {"text": text, "metadata": metadata},
            },
        )
