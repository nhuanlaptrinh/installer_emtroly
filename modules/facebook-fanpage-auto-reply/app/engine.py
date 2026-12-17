# -*- coding: utf-8 -*-
"""Core hybrid polling + webhook auto-reply engine with human takeover pause."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from . import BOT_ECHO_METADATA
from .ai_reply import AIReplyClient, forward_crm_webhook
from .config import AppConfig, update_env_file
from .customer_care import (
    build_returning_customer_prompt,
    detect_negative_mood,
    format_apology_reply,
)
from .database import FanpageDatabase, hash_psid, parse_iso, utc_now
from .graph_api import MetaGraphClient
from .history_archive import append_conversation_turn
from .knowledge import save_knowledge_file, save_page_profile
from .reporter import extract_phone_numbers, send_hot_lead_alert, send_mood_escalation_alert
from .sheet_sync import fetch_remote_knowledge


PHONE_PATTERN = re.compile(r"(?<!\d)(?:\+?84|0)(?:[\s.\-]?\d){8,10}(?!\d)")


def contains_phone_number(text: str) -> bool:
    return bool(PHONE_PATTERN.search(text or ""))


class FanpageEngine:
    def __init__(
        self,
        config: AppConfig,
        db: FanpageDatabase,
        graph_client: MetaGraphClient | None = None,
        ai_client: AIReplyClient | None = None,
    ) -> None:
        self.config = config
        self.db = db
        self.graph = graph_client or MetaGraphClient(
            graph_base_url=config.meta_graph_base_url,
            graph_version=config.meta_graph_version,
        )
        self.ai = ai_client or AIReplyClient()

    def _is_recent(self, created_time: str | None, now: datetime) -> bool:
        dt = parse_iso(created_time)
        if dt is None:
            return True
        return (now - dt) <= timedelta(hours=self.config.lookback_hours)

    def _handle_comment_item(
        self,
        *,
        comment_id: str,
        sender_id: str,
        sender_name: str,
        message: str,
        created_time: str | None,
        post_context: str,
        dry_run: bool,
        now: datetime,
        stats: dict[str, int],
    ) -> None:
        if not comment_id or not message.strip():
            return
        if sender_id and sender_id == self.config.meta_page_id:
            return
        if not self._is_recent(created_time, now):
            return
        event_key = f"comment:{comment_id}"
        if self.db.is_event_processed(event_key):
            return

        user_hash = hash_psid(sender_id or sender_name, self.config.psid_salt)
        if user_hash != "psid_unknown":
            user_pause = self.db.get_pause_state(f"user:{user_hash}", now=now)
            if user_pause["paused"]:
                self.db.record_event(
                    event_key=event_key,
                    channel="comment",
                    item_id=comment_id,
                    thread_id=comment_id,
                    user_hash=user_hash,
                    user_name=sender_name,
                    inbound_text=message,
                    reply_text="",
                    status="paused",
                    error=user_pause["reason"],
                    dry_run=dry_run,
                )
                return

        memory = (
            self.db.get_customer_memory(user_hash)
            if (self.config.returning_customer_memory or self.config.mood_guard_enabled)
            else {}
        )
        if not sender_name and memory.get("known_name"):
            sender_name = str(memory["known_name"])

        hidden_phone = False
        if self.config.hide_phone_comments and contains_phone_number(message) and not dry_run:
            try:
                self.graph.hide_comment(comment_id, self.config.meta_access_token)
                hidden_phone = True
            except Exception as exc:
                self.db.log_activity("WARN", "hide_comment_error", f"{comment_id}: {exc}")

        mood = detect_negative_mood(message) if self.config.mood_guard_enabled else {"triggered": False}
        is_mood_escalated = bool(mood.get("triggered"))

        if not dry_run and not is_mood_escalated and self.config.auto_like_comments and hasattr(self.graph, "like_comment"):
            try:
                self.graph.like_comment(comment_id, self.config.meta_access_token)
                stats["comments_liked"] = stats.get("comments_liked", 0) + 1
            except Exception as l_exc:
                self.db.log_activity("WARN", "like_comment_error", f"{comment_id}: {l_exc}")

        if is_mood_escalated:
            reply_text = format_apology_reply(self.config.mood_apology_reply, sender_name)
            used_fallback = False
            ai_err = f"mood_guard:{mood['matched_phrase']}"
        else:
            memory_ctx = (
                build_returning_customer_prompt(
                    memory,
                    current_channel="comment",
                    tz_offset_hours=self.config.timezone_offset_hours,
                )
                if self.config.returning_customer_memory
                else ""
            )
            reply_text, used_fallback, ai_err = self.ai.generate_reply(
                self.config,
                channel="comment",
                customer_text=message,
                customer_name=sender_name,
                post_context=post_context,
                customer_memory_context=memory_ctx,
            )

        sent_id = ""
        status = "dry_run" if dry_run else "replied"
        err_msg = ai_err
        if not dry_run:
            try:
                resp = self.graph.reply_to_comment(comment_id, reply_text, self.config.meta_access_token)
                sent_id = str(resp.get("id") or "")
                if self.config.private_reply_on_comment and self.config.meta_page_id:
                    try:
                        self.graph.send_private_reply(
                            self.config.meta_page_id,
                            comment_id,
                            reply_text,
                            self.config.meta_access_token,
                        )
                    except Exception as p_exc:
                        self.db.log_activity("WARN", "private_reply_error", f"{comment_id}: {p_exc}")
                stats["comments_replied"] += 1
            except Exception as exc:
                status = "failed"
                err_msg = str(exc)
                stats["errors"] += 1
                self.db.log_activity("ERROR", "comment_reply_error", f"{comment_id}: {exc}")
        else:
            stats["comments_dry_run"] += 1

        if used_fallback and ai_err:
            self.db.log_activity("WARN", "ai_fallback_comment", f"{comment_id}: {ai_err}")

        self.db.record_event(
            event_key=event_key,
            channel="comment",
            item_id=comment_id,
            thread_id=comment_id,
            user_hash=user_hash,
            user_name=sender_name,
            inbound_text=message,
            reply_text=reply_text,
            sent_message_id=sent_id,
            status=status,
            error=err_msg,
            dry_run=dry_run,
        )
        append_conversation_turn(
            self.config.history_dir,
            channel="Bình luận",
            user_hash=user_hash,
            role_label="Khách hàng",
            text=message,
            tz_offset_hours=self.config.timezone_offset_hours,
            note="đã ẩn SĐT" if hidden_phone else "",
        )
        append_conversation_turn(
            self.config.history_dir,
            channel="Bình luận",
            user_hash=user_hash,
            role_label="Bot AI",
            text=reply_text,
            tz_offset_hours=self.config.timezone_offset_hours,
            note="DRY-RUN" if dry_run else status,
        )
        forward_crm_webhook(
            self.config,
            {
                "channel": "comment",
                "comment_id": comment_id,
                "user_hash": user_hash,
                "inbound_text": message,
                "reply_text": reply_text,
                "status": status,
                "dry_run": dry_run,
            },
        )
        if not dry_run and is_mood_escalated:
            pause_key = f"user:{user_hash}" if user_hash != "psid_unknown" else comment_id
            self.db.set_timed_pause(
                pause_key,
                user_hash=user_hash,
                minutes=self.config.human_pause_minutes,
                reason=f"mood_guard:{mood['matched_phrase']}",
                now=now,
            )
            stats["mood_escalations"] = stats.get("mood_escalations", 0) + 1
            self.db.log_activity(
                "WARN",
                "mood_guard_escalated",
                f"comment {comment_id} ({sender_name or user_hash}): {mood['matched_phrase']}",
            )
            known_phones = list(dict.fromkeys(extract_phone_numbers(message) + list(memory.get("known_phones") or [])))
            try:
                send_mood_escalation_alert(
                    self.config,
                    channel="comment",
                    customer_name=sender_name,
                    user_hash=user_hash,
                    thread_id=pause_key,
                    matched_phrase=str(mood["matched_phrase"]),
                    category=str(mood["category"]),
                    inbound_text=message,
                    apology_reply=reply_text,
                    known_phones=known_phones,
                )
            except Exception:
                pass
        elif not dry_run and self.config.hot_lead_telegram_alert:
            phones = extract_phone_numbers(message)
            if phones:
                try:
                    send_hot_lead_alert(
                        self.config,
                        channel="comment",
                        customer_name=sender_name,
                        user_hash=user_hash,
                        phones=phones,
                        inbound_text=message,
                        reply_text=reply_text,
                        hidden_comment=hidden_phone,
                    )
                except Exception:
                    pass

    def _handle_inbox_message(
        self,
        *,
        message_id: str,
        sender_psid: str,
        sender_name: str,
        thread_id: str,
        text: str,
        recent_turns: list[dict[str, str]],
        dry_run: bool,
        now: datetime,
        stats: dict[str, int],
    ) -> None:
        if not message_id or not sender_psid or not text.strip():
            return
        if sender_psid == self.config.meta_page_id:
            return
        event_key = f"msg:{message_id}"
        if self.db.is_event_processed(event_key):
            return

        user_hash = hash_psid(sender_psid, self.config.psid_salt)
        pause_state = self.db.get_pause_state(thread_id, now=now)
        if not pause_state["paused"] and user_hash != "psid_unknown":
            user_pause = self.db.get_pause_state(f"user:{user_hash}", now=now)
            if user_pause["paused"]:
                pause_state = user_pause
        if pause_state["paused"]:
            self.db.record_event(
                event_key=event_key,
                channel="inbox",
                item_id=message_id,
                thread_id=thread_id,
                user_hash=user_hash,
                user_name=sender_name,
                inbound_text=text,
                reply_text="",
                status="paused",
                error=pause_state["reason"],
                dry_run=dry_run,
            )
            append_conversation_turn(
                self.config.history_dir,
                channel="Inbox",
                user_hash=user_hash,
                role_label="Khách hàng",
                text=text,
                tz_offset_hours=self.config.timezone_offset_hours,
                note=f"tạm dừng ({pause_state['reason']})",
            )
            stats["inbox_paused"] += 1
            return

        memory = (
            self.db.get_customer_memory(user_hash)
            if (self.config.returning_customer_memory or self.config.mood_guard_enabled)
            else {}
        )
        if not sender_name and memory.get("known_name"):
            sender_name = str(memory["known_name"])

        if not dry_run and hasattr(self.graph, "send_typing_indicator"):
            try:
                self.graph.send_typing_indicator(
                    self.config.meta_page_id,
                    sender_psid,
                    self.config.meta_access_token,
                    "typing_on",
                )
            except Exception:
                pass

        mood = detect_negative_mood(text) if self.config.mood_guard_enabled else {"triggered": False}
        is_mood_escalated = bool(mood.get("triggered"))
        if is_mood_escalated:
            reply_text = format_apology_reply(self.config.mood_apology_reply, sender_name)
            used_fallback = False
            ai_err = f"mood_guard:{mood['matched_phrase']}"
        else:
            memory_ctx = (
                build_returning_customer_prompt(
                    memory,
                    current_channel="inbox",
                    recent_turns=recent_turns,
                    tz_offset_hours=self.config.timezone_offset_hours,
                )
                if self.config.returning_customer_memory
                else ""
            )
            reply_text, used_fallback, ai_err = self.ai.generate_reply(
                self.config,
                channel="inbox",
                customer_text=text,
                customer_name=sender_name,
                recent_turns=recent_turns,
                customer_memory_context=memory_ctx,
            )

        sent_id = ""
        status = "dry_run" if dry_run else "replied"
        err_msg = ai_err
        if not dry_run:
            try:
                resp = self.graph.send_inbox_message(
                    self.config.meta_page_id,
                    sender_psid,
                    reply_text,
                    self.config.meta_access_token,
                    metadata=BOT_ECHO_METADATA,
                )
                sent_id = str(resp.get("message_id") or resp.get("id") or "")
                stats["inbox_replied"] += 1
            except Exception as exc:
                status = "failed"
                err_msg = str(exc)
                stats["errors"] += 1
                self.db.log_activity("ERROR", "inbox_reply_error", f"{thread_id}: {exc}")
        else:
            stats["inbox_dry_run"] += 1

        if used_fallback and ai_err:
            self.db.log_activity("WARN", "ai_fallback_inbox", f"{thread_id}: {ai_err}")

        self.db.record_event(
            event_key=event_key,
            channel="inbox",
            item_id=message_id,
            thread_id=thread_id,
            user_hash=user_hash,
            user_name=sender_name,
            inbound_text=text,
            reply_text=reply_text,
            sent_message_id=sent_id,
            status=status,
            error=err_msg,
            dry_run=dry_run,
        )
        append_conversation_turn(
            self.config.history_dir,
            channel="Inbox",
            user_hash=user_hash,
            role_label="Khách hàng",
            text=text,
            tz_offset_hours=self.config.timezone_offset_hours,
        )
        append_conversation_turn(
            self.config.history_dir,
            channel="Inbox",
            user_hash=user_hash,
            role_label="Bot AI",
            text=reply_text,
            tz_offset_hours=self.config.timezone_offset_hours,
            note="DRY-RUN" if dry_run else status,
        )
        forward_crm_webhook(
            self.config,
            {
                "channel": "inbox",
                "message_id": message_id,
                "user_hash": user_hash,
                "inbound_text": text,
                "reply_text": reply_text,
                "status": status,
                "dry_run": dry_run,
            },
        )
        if not dry_run and is_mood_escalated:
            self.db.set_timed_pause(
                thread_id,
                user_hash=user_hash,
                minutes=self.config.human_pause_minutes,
                reason=f"mood_guard:{mood['matched_phrase']}",
                now=now,
            )
            stats["mood_escalations"] = stats.get("mood_escalations", 0) + 1
            self.db.log_activity(
                "WARN",
                "mood_guard_escalated",
                f"inbox {thread_id} ({sender_name or user_hash}): {mood['matched_phrase']}",
            )
            known_phones = list(dict.fromkeys(extract_phone_numbers(text) + list(memory.get("known_phones") or [])))
            try:
                send_mood_escalation_alert(
                    self.config,
                    channel="inbox",
                    customer_name=sender_name,
                    user_hash=user_hash,
                    thread_id=thread_id,
                    matched_phrase=str(mood["matched_phrase"]),
                    category=str(mood["category"]),
                    inbound_text=text,
                    apology_reply=reply_text,
                    known_phones=known_phones,
                )
            except Exception:
                pass
        elif not dry_run and self.config.hot_lead_telegram_alert:
            phones = extract_phone_numbers(text)
            if phones:
                try:
                    send_hot_lead_alert(
                        self.config,
                        channel="inbox",
                        customer_name=sender_name,
                        user_hash=user_hash,
                        phones=phones,
                        inbound_text=text,
                        reply_text=reply_text,
                        hidden_comment=False,
                    )
                except Exception:
                    pass

    def process_poll_cycle(
        self,
        *,
        dry_run_override: bool | None = None,
        force: bool = False,
        include_comments: bool = True,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        stats = {
            "skipped_reason": "",
            "comments_replied": 0,
            "comments_dry_run": 0,
            "inbox_replied": 0,
            "inbox_dry_run": 0,
            "inbox_paused": 0,
            "human_takeovers": 0,
            "errors": 0,
        }
        if self.config.paused and not force:
            stats["skipped_reason"] = "PAUSED"
            return stats
        if not self.config.meta_access_token:
            stats["skipped_reason"] = "MISSING_META_CREDENTIALS"
            return stats
        if not self.config.meta_page_id:
            try:
                resolved = self.graph.resolve_smart_token(
                    self.config.meta_access_token,
                    app_id=self.config.oauth_app_id,
                    app_secret=self.config.oauth_app_secret,
                )
                pages = list(resolved.get("pages") or [])
                if pages:
                    picked = pages[0]
                    self.config.meta_page_id = picked["page_id"]
                    self.config.meta_page_name = picked["page_name"]
                    self.config.meta_access_token = picked["access_token"]
                    update_env_file(
                        self.config.env_path,
                        {
                            "META_ACCESS_TOKEN": picked["access_token"],
                            "META_PAGE_ID": picked["page_id"],
                            "META_PAGE_NAME": picked["page_name"],
                            "BRAND_NAME": picked["page_name"],
                        },
                    )
            except Exception as exc:
                self.db.log_activity("ERROR", "auto_discover_page_error", str(exc))
        if not self.config.meta_page_id:
            stats["skipped_reason"] = "MISSING_META_CREDENTIALS"
            return stats

        current = now or utc_now()
        dry_run = self.config.dry_run if dry_run_override is None else dry_run_override

        if self.config.knowledge_sheet_url:
            last_sync = parse_iso(self.config.last_sheet_sync_at)
            if last_sync is None or (current - last_sync) >= timedelta(minutes=5):
                try:
                    fetched = fetch_remote_knowledge(
                        self.config.knowledge_sheet_url,
                        tz_offset_hours=self.config.timezone_offset_hours,
                    )
                    save_knowledge_file(
                        self.config.knowledge_dir,
                        fetched["filename"],
                        fetched["markdown"],
                        mirror_dirs=self.config.mirror_dirs,
                    )
                    prof_upd: dict[str, Any] = {"last_sheet_sync_at": current.isoformat()}
                    if fetched.get("extracted_role"):
                        prof_upd["system_prompt"] = str(fetched["extracted_role"])
                        self.config.system_prompt = str(fetched["extracted_role"])
                    save_page_profile(self.config.knowledge_dir, prof_upd, mirror_dirs=self.config.mirror_dirs)
                    self.config.last_sheet_sync_at = current.isoformat()
                except Exception as exc:
                    self.db.log_activity("WARN", "auto_sheet_sync_warn", str(exc))

        # 1. Prioritize Messenger Inbox FIRST for near-instant (<5s) conversational latency
        if self.config.auto_reply_inbox:
            try:
                try:
                    convs = self.graph.fetch_conversations(
                        self.config.meta_page_id,
                        self.config.meta_access_token,
                        limit=15,
                    )
                except Exception as first_exc:
                    if "read_mailbox" not in str(first_exc) and "(#298)" not in str(first_exc):
                        raise
                    pages = self.graph.fetch_managed_pages(self.config.meta_access_token)
                    if not pages:
                        raise
                    picked = pages[0]
                    self.config.meta_page_id = picked["page_id"]
                    self.config.meta_page_name = picked["page_name"]
                    self.config.meta_access_token = picked["access_token"]
                    update_env_file(
                        self.config.env_path,
                        {
                            "META_ACCESS_TOKEN": picked["access_token"],
                            "META_PAGE_ID": picked["page_id"],
                            "META_PAGE_NAME": picked["page_name"],
                            "BRAND_NAME": picked["page_name"],
                        },
                    )
                    convs = self.graph.fetch_conversations(
                        self.config.meta_page_id,
                        self.config.meta_access_token,
                        limit=15,
                    )
                for conv in convs:
                    msgs = list(((conv.get("messages") or {}).get("data")) or [])
                    if not msgs:
                        continue
                    ordered = list(reversed(msgs))
                    participants = list(((conv.get("participants") or {}).get("data")) or [])
                    customer = next(
                        (p for p in participants if str(p.get("id") or "") != self.config.meta_page_id),
                        {},
                    )
                    customer_psid = str(customer.get("id") or "")
                    customer_name = str(customer.get("name") or "")
                    if not customer_psid:
                        for m in ordered:
                            fid = str((m.get("from") or {}).get("id") or "")
                            if fid and fid != self.config.meta_page_id:
                                customer_psid = fid
                                customer_name = str((m.get("from") or {}).get("name") or "")
                                break
                    if not customer_psid:
                        continue

                    thread_id = customer_psid
                    user_hash = hash_psid(customer_psid, self.config.psid_salt)

                    latest_page_msg = None
                    for m in reversed(ordered):
                        if str((m.get("from") or {}).get("id") or "") == self.config.meta_page_id:
                            latest_page_msg = m
                            break
                    if latest_page_msg:
                        pm_id = str(latest_page_msg.get("id") or "")
                        pm_time = parse_iso(latest_page_msg.get("created_time"))
                        within_pause_window = (
                            pm_time is None
                            or (current - pm_time) <= timedelta(minutes=self.config.human_pause_minutes)
                        )
                        if (
                            pm_id
                            and within_pause_window
                            and not self.db.is_known_bot_message_id(pm_id)
                            and not self.db.is_event_processed(f"staff_echo:{pm_id}")
                        ):
                            self.db.set_timed_pause(
                                thread_id,
                                user_hash=user_hash,
                                minutes=self.config.human_pause_minutes,
                                reason="human_takeover_poll",
                                now=current,
                            )
                            self.db.record_event(
                                event_key=f"staff_echo:{pm_id}",
                                channel="inbox_staff",
                                item_id=pm_id,
                                thread_id=thread_id,
                                user_hash=user_hash,
                                user_name="Nhân viên",
                                inbound_text=str(latest_page_msg.get("message") or ""),
                                status="human_takeover",
                                dry_run=dry_run,
                            )
                            append_conversation_turn(
                                self.config.history_dir,
                                channel="Inbox",
                                user_hash=user_hash,
                                role_label="Nhân viên",
                                text=str(latest_page_msg.get("message") or ""),
                                tz_offset_hours=self.config.timezone_offset_hours,
                                note=f"tạm dừng bot {self.config.human_pause_minutes}p",
                            )
                            stats["human_takeovers"] += 1

                    latest_msg = ordered[-1]
                    latest_from_id = str((latest_msg.get("from") or {}).get("id") or "")
                    if latest_from_id == self.config.meta_page_id:
                        continue
                    if not self._is_recent(latest_msg.get("created_time"), current):
                        continue

                    turns: list[dict[str, str]] = []
                    for m in ordered[:-1]:
                        fid = str((m.get("from") or {}).get("id") or "")
                        txt = str(m.get("message") or "").strip()
                        if txt:
                            turns.append(
                                {
                                    "role": "assistant" if fid == self.config.meta_page_id else "user",
                                    "content": txt,
                                }
                            )

                    self._handle_inbox_message(
                        message_id=str(latest_msg.get("id") or ""),
                        sender_psid=customer_psid,
                        sender_name=customer_name,
                        thread_id=thread_id,
                        text=str(latest_msg.get("message") or ""),
                        recent_turns=turns,
                        dry_run=dry_run,
                        now=current,
                        stats=stats,
                    )
            except Exception as exc:
                stats["errors"] += 1
                self.db.log_activity("ERROR", "poll_inbox_error", str(exc))

        # 2. Poll Post Comments via 1 batched Graph API request (fallback to per-post for test mocks)
        if include_comments and self.config.auto_reply_comments:
            try:
                batched_ok = False
                posts: list[dict[str, Any]] = []
                if hasattr(self.graph, "fetch_recent_posts_with_comments"):
                    try:
                        posts = self.graph.fetch_recent_posts_with_comments(
                            self.config.meta_page_id,
                            self.config.meta_access_token,
                            post_limit=8,
                            comment_limit=20,
                        )
                        batched_ok = True
                    except Exception:
                        batched_ok = False
                if not batched_ok:
                    posts = self.graph.fetch_recent_posts(
                        self.config.meta_page_id,
                        self.config.meta_access_token,
                        limit=8,
                    )
                for post in posts:
                    post_id = str(post.get("id") or "")
                    if not post_id:
                        continue
                    post_msg = str(post.get("message") or "")
                    if batched_ok and "comments" in post:
                        comments = list(((post.get("comments") or {}).get("data")) or [])
                    elif batched_ok:
                        comments = []
                    else:
                        comments = self.graph.fetch_post_comments(post_id, self.config.meta_access_token, limit=25)
                    for cmt in comments:
                        if cmt.get("is_hidden"):
                            continue
                        frm = cmt.get("from") or {}
                        self._handle_comment_item(
                            comment_id=str(cmt.get("id") or ""),
                            sender_id=str(frm.get("id") or ""),
                            sender_name=str(frm.get("name") or ""),
                            message=str(cmt.get("message") or ""),
                            created_time=str(cmt.get("created_time") or ""),
                            post_context=post_msg,
                            dry_run=dry_run,
                            now=current,
                            stats=stats,
                        )
            except Exception as exc:
                stats["errors"] += 1
                self.db.log_activity("ERROR", "poll_comments_error", str(exc))

        return stats

    def process_webhook_payload(
        self,
        payload: dict[str, Any],
        *,
        dry_run_override: bool | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        stats = {
            "comments_replied": 0,
            "comments_dry_run": 0,
            "inbox_replied": 0,
            "inbox_dry_run": 0,
            "inbox_paused": 0,
            "human_takeovers": 0,
            "errors": 0,
        }
        if self.config.paused:
            return stats

        current = now or utc_now()
        dry_run = self.config.dry_run if dry_run_override is None else dry_run_override

        if self.config.knowledge_sheet_url:
            last_sync = parse_iso(self.config.last_sheet_sync_at)
            if last_sync is None or (current - last_sync) >= timedelta(minutes=5):
                try:
                    fetched = fetch_remote_knowledge(
                        self.config.knowledge_sheet_url,
                        tz_offset_hours=self.config.timezone_offset_hours,
                    )
                    save_knowledge_file(
                        self.config.knowledge_dir,
                        fetched["filename"],
                        fetched["markdown"],
                        mirror_dirs=self.config.mirror_dirs,
                    )
                    prof_upd: dict[str, Any] = {"last_sheet_sync_at": current.isoformat()}
                    if fetched.get("extracted_role"):
                        prof_upd["system_prompt"] = str(fetched["extracted_role"])
                        self.config.system_prompt = str(fetched["extracted_role"])
                    save_page_profile(self.config.knowledge_dir, prof_upd, mirror_dirs=self.config.mirror_dirs)
                    self.config.last_sheet_sync_at = current.isoformat()
                except Exception as exc:
                    self.db.log_activity("WARN", "auto_sheet_sync_warn", str(exc))

        for entry in list(payload.get("entry") or []):
            for event in list(entry.get("messaging") or []):
                if not self.config.auto_reply_inbox:
                    continue
                msg = event.get("message") or {}
                if not isinstance(msg, dict):
                    continue
                mid = str(msg.get("mid") or "")
                text = str(msg.get("text") or "")
                if msg.get("is_echo"):
                    metadata = str(msg.get("metadata") or "").strip()
                    if metadata == BOT_ECHO_METADATA or self.db.is_known_bot_message_id(mid):
                        continue
                    recipient_id = str((event.get("recipient") or {}).get("id") or "")
                    if recipient_id:
                        user_hash = hash_psid(recipient_id, self.config.psid_salt)
                        self.db.set_timed_pause(
                            recipient_id,
                            user_hash=user_hash,
                            minutes=self.config.human_pause_minutes,
                            reason="human_echo",
                            now=current,
                        )
                        if mid:
                            self.db.record_event(
                                event_key=f"staff_echo:{mid}",
                                channel="inbox_staff",
                                item_id=mid,
                                thread_id=recipient_id,
                                user_hash=user_hash,
                                user_name="Nhân viên",
                                inbound_text=text,
                                status="human_takeover",
                                dry_run=dry_run,
                            )
                        append_conversation_turn(
                            self.config.history_dir,
                            channel="Inbox",
                            user_hash=user_hash,
                            role_label="Nhân viên",
                            text=text,
                            tz_offset_hours=self.config.timezone_offset_hours,
                            note=f"tạm dừng bot {self.config.human_pause_minutes}p",
                        )
                        stats["human_takeovers"] += 1
                    continue

                sender_psid = str((event.get("sender") or {}).get("id") or "")
                if sender_psid and text.strip():
                    self._handle_inbox_message(
                        message_id=mid,
                        sender_psid=sender_psid,
                        sender_name="",
                        thread_id=sender_psid,
                        text=text,
                        recent_turns=[],
                        dry_run=dry_run,
                        now=current,
                        stats=stats,
                    )

            for change in list(entry.get("changes") or []):
                if not self.config.auto_reply_comments:
                    continue
                if change.get("field") != "feed":
                    continue
                val = change.get("value") or {}
                if val.get("item") == "comment" and val.get("verb") == "add":
                    frm = val.get("from") or {}
                    self._handle_comment_item(
                        comment_id=str(val.get("comment_id") or ""),
                        sender_id=str(frm.get("id") or ""),
                        sender_name=str(frm.get("name") or ""),
                        message=str(val.get("message") or ""),
                        created_time=None,
                        post_context="",
                        dry_run=dry_run,
                        now=current,
                        stats=stats,
                    )
        return stats
