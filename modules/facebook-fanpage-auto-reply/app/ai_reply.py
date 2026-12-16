# -*- coding: utf-8 -*-
"""AI reply generator with OpenAI-compatible client, knowledge context, and safe fallback."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from .config import AppConfig
from .knowledge import build_knowledge_context


class AIReplyClient:
    def __init__(self, timeout: int = 35) -> None:
        self.timeout = timeout

    def generate_reply(
        self,
        config: AppConfig,
        *,
        channel: str,
        customer_text: str,
        customer_name: str = "",
        post_context: str = "",
        recent_turns: list[dict[str, str]] | None = None,
    ) -> tuple[str, bool, str]:
        """Return (reply_text, used_fallback, error_detail)."""
        api_key = config.ai_reply_api_key.strip()
        if not api_key:
            return config.fallback_reply, True, "Thiếu AI_REPLY_API_KEY"

        kb_context = build_knowledge_context(config.knowledge_dir, customer_text)
        channel_rule = (
            "Đây là bình luận công khai trên bài viết Facebook: trả lời súc tích 1-3 câu, thân thiện, có thể mời khách nhắn tin nếu cần tư vấn riêng."
            if channel == "comment"
            else "Đây là tin nhắn Messenger trực tiếp: trả lời rõ ràng, tự nhiên, đầy đủ ý trong 2-5 câu."
        )

        system_parts = [
            config.system_prompt,
            f"Thương hiệu / Fanpage: {config.brand_name}.",
            channel_rule,
        ]
        if kb_context:
            system_parts.append(f"Kho tri thức tham khảo:\n{kb_context}")
        if post_context:
            system_parts.append(f"Nội dung bài viết khách đang bình luận:\n{post_context[:800]}")

        messages: list[dict[str, str]] = [{"role": "system", "content": "\n\n".join(system_parts)}]
        for turn in (recent_turns or [])[-6:]:
            role = "assistant" if turn.get("role") == "assistant" else "user"
            content = str(turn.get("content") or "").strip()
            if content:
                messages.append({"role": role, "content": content})

        prefix = f"Khách hàng ({customer_name}): " if customer_name else ""
        messages.append({"role": "user", "content": f"{prefix}{customer_text}"})

        endpoint = f"{config.ai_reply_base_url.rstrip('/')}/chat/completions"
        payload = {
            "model": config.ai_reply_model or "gpt-4o-mini",
            "messages": messages,
            "temperature": 0.4,
            "max_tokens": 450,
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "Authorization": f"Bearer {api_key}",
        }
        req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
            data = json.loads(raw)
            choices = data.get("choices") or []
            if not choices:
                raise ValueError("Phản hồi AI không có choices")
            msg_obj = choices[0].get("message") or {}
            reply = str(msg_obj.get("content") or "").strip()
            if not reply:
                raise ValueError("Phản hồi AI rỗng")
            return reply, False, ""
        except urllib.error.HTTPError as exc:
            err_body = exc.read(128 * 1024).decode("utf-8", errors="replace")
            return config.fallback_reply, True, f"AI HTTP {exc.code}: {err_body[:200]}"
        except Exception as exc:
            return config.fallback_reply, True, f"AI lỗi: {exc}"


def forward_crm_webhook(config: AppConfig, event_payload: dict[str, Any]) -> None:
    if not config.webhook_base_url:
        return
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if config.webhook_api_key:
        headers["Authorization"] = f"Bearer {config.webhook_api_key}"
        headers["X-API-Key"] = config.webhook_api_key
    body = json.dumps(event_payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(config.webhook_base_url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            resp.read(1024)
    except Exception:
        pass
