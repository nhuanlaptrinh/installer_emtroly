# -*- coding: utf-8 -*-
"""Comprehensive tests for Chăm Sóc Fanpage AI (Windows & cross-platform core)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock


MODULE_DIR = Path(__file__).resolve().parents[1]
if str(MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(MODULE_DIR))

from app import BOT_ECHO_METADATA  # noqa: E402
from app.config import AppConfig, discover_telegram_owners, ensure_initialized_env, parse_env_file, update_env_file  # noqa: E402
from app.dashboard import create_dashboard_server  # noqa: E402
from app.database import FanpageDatabase, hash_psid  # noqa: E402
from app.engine import FanpageEngine  # noqa: E402
from app.graph_api import verify_hub_signature  # noqa: E402
from app.knowledge import build_knowledge_context, ensure_default_knowledge, save_knowledge_file  # noqa: E402
from app.reporter import current_local_dt, generate_daily_report  # noqa: E402
from app.webhook_server import create_webhook_server  # noqa: E402
from app.worker_manager import acquire_worker_lock, get_worker_status, release_worker_lock  # noqa: E402


class FakeGraphClient:
    def __init__(self, *, posts=None, comments_by_post=None, conversations=None) -> None:
        self.posts = posts or []
        self.comments_by_post = comments_by_post or {}
        self.conversations = conversations or []
        self.replied_comments: list[tuple[str, str]] = []
        self.liked_comments: list[str] = []
        self.hidden_comments: list[str] = []
        self.private_replies: list[tuple[str, str]] = []
        self.sent_inbox: list[tuple[str, str, str]] = []

    def verify_page_token(self, access_token: str, page_id: str = "") -> dict[str, str]:
        return {"page_id": page_id or "page_100", "page_name": "Shop Demo AI"}

    def exchange_oauth_code(self, *, app_id: str, app_secret: str, code: str, redirect_uri: str) -> str:
        return f"user_tok_from_{code}"

    def resolve_smart_token(self, raw_token: str, *, preferred_page_id: str = "", app_id: str = "", app_secret: str = ""):
        pages = [
            {"page_id": "page_201", "page_name": "Fanpage Thời Trang A", "access_token": "ptok_201"},
            {"page_id": "page_202", "page_name": "Fanpage Mỹ Phẩm B", "access_token": "ptok_202"},
        ]
        return {"mode": "choose_page", "pages": pages}

    def fetch_recent_posts(self, page_id: str, access_token: str, limit: int = 10):
        return list(self.posts)

    def fetch_post_comments(self, post_id: str, access_token: str, limit: int = 25):
        return list(self.comments_by_post.get(post_id, []))

    def reply_to_comment(self, comment_id: str, message: str, access_token: str):
        self.replied_comments.append((comment_id, message))
        return {"id": f"reply_{comment_id}"}

    def like_comment(self, comment_id: str, access_token: str):
        self.liked_comments.append(comment_id)
        return {"success": True}

    def hide_comment(self, comment_id: str, access_token: str):
        self.hidden_comments.append(comment_id)
        return {"success": True}

    def send_private_reply(self, page_id: str, comment_id: str, message: str, access_token: str):
        self.private_replies.append((comment_id, message))
        return {"message_id": f"priv_{comment_id}"}

    def fetch_conversations(self, page_id: str, access_token: str, limit: int = 15):
        return list(self.conversations)

    def send_inbox_message(self, page_id: str, recipient_psid: str, text: str, access_token: str, *, metadata: str = BOT_ECHO_METADATA):
        self.sent_inbox.append((recipient_psid, text, metadata))
        return {"message_id": f"bot_mid_{len(self.sent_inbox)}"}


class FakeAIClient:
    def __init__(self, reply: str = "Dạ shop gửi thông tin chi tiết ạ!", fail: bool = False) -> None:
        self.reply = reply
        self.fail = fail
        self.calls: list[dict] = []

    def generate_reply(
        self,
        config,
        *,
        channel: str,
        customer_text: str,
        customer_name: str = "",
        post_context: str = "",
        recent_turns=None,
        customer_memory_context: str = "",
    ):
        self.calls.append(
            {
                "channel": channel,
                "customer_text": customer_text,
                "customer_name": customer_name,
                "post_context": post_context,
                "customer_memory_context": customer_memory_context,
            }
        )
        if self.fail:
            return config.fallback_reply, True, "AI timeout"
        return self.reply, False, ""


class FanpageCoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        ensure_initialized_env(self.root)
        update_env_file(
            self.root / ".env",
            {
                "META_ACCESS_TOKEN": "page_tok_demo",
                "META_PAGE_ID": "page_100",
                "META_PAGE_NAME": "Shop Demo AI",
                "META_APP_SECRET": "app_sec_123",
                "META_VERIFY_TOKEN": "verify_tok_abc",
                "AI_REPLY_API_KEY": "sk-test",
                "PAUSED": "false",
                "DRY_RUN": "false",
            },
        )
        self.cfg = AppConfig.load(self.root)
        self.db = FanpageDatabase(self.cfg.db_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_env_preserves_slot_headers_and_updates_values(self) -> None:
        env_file = self.root / ".env"
        env_file.write_text(
            "# emtroly-slots: META_ACCESS_TOKEN,META_APP_ID,META_APP_SECRET,AI_REPLY_API_KEY,META_VERIFY_TOKEN,WEBHOOK_API_KEY\n"
            "META_ACCESS_TOKEN=old_tok\n"
            "CUSTOM_VAR=keep_me\n",
            encoding="utf-8",
        )
        update_env_file(env_file, {"META_ACCESS_TOKEN": "new_tok", "META_PAGE_NAME": "Shop Mới"})
        raw = env_file.read_text(encoding="utf-8")
        self.assertIn("# emtroly-slots: META_ACCESS_TOKEN,META_APP_ID", raw)
        parsed = parse_env_file(env_file)
        self.assertEqual(parsed["META_ACCESS_TOKEN"], "new_tok")
        self.assertEqual(parsed["META_PAGE_NAME"], "Shop Mới")
        self.assertEqual(parsed["CUSTOM_VAR"], "keep_me")

    def test_psid_hash_and_pause_expiration(self) -> None:
        h1 = hash_psid("99887766", self.cfg.psid_salt)
        h2 = hash_psid("99887766", self.cfg.psid_salt)
        self.assertEqual(h1, h2)
        self.assertTrue(h1.startswith("psid_"))
        self.assertNotIn("99887766", h1)

        now = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
        self.db.set_timed_pause("thread_1", user_hash=h1, minutes=60, reason="human_echo", now=now)
        self.assertTrue(self.db.get_pause_state("thread_1", now=now + timedelta(minutes=30))["paused"])
        self.assertFalse(self.db.get_pause_state("thread_1", now=now + timedelta(minutes=61))["paused"])

        self.db.set_permanent_pause("thread_2", user_hash=h1, permanent=True, reason="admin", now=now)
        self.assertTrue(self.db.get_pause_state("thread_2", now=now + timedelta(days=30))["permanent"])

    def test_comment_polling_dedupe_dry_run_hide_phone_and_private_reply(self) -> None:
        now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
        created = (now - timedelta(minutes=5)).isoformat()
        graph = FakeGraphClient(
            posts=[{"id": "post_1", "message": "Khóa học Python"}],
            comments_by_post={
                "post_1": [
                    {"id": "cmt_self", "message": "Page tự bình luận", "from": {"id": "page_100", "name": "Shop Demo AI"}, "created_time": created},
                    {"id": "cmt_1", "message": "Tư vấn giúp mình sđt 0912345678", "from": {"id": "user_55", "name": "Lan"}, "created_time": created},
                ]
            },
        )
        ai = FakeAIClient(reply="Dạ shop đã inbox tư vấn cho mình ạ!")
        update_env_file(self.root / ".env", {"HIDE_PHONE_COMMENTS": "true", "PRIVATE_REPLY_ON_COMMENT": "true"})
        cfg = AppConfig.load(self.root)
        engine = FanpageEngine(cfg, self.db, graph_client=graph, ai_client=ai)

        # Dry-run should not post to Meta, and records event
        res_dry = engine.process_poll_cycle(dry_run_override=True, now=now)
        self.assertEqual(res_dry["comments_dry_run"], 1)
        self.assertEqual(graph.replied_comments, [])
        self.assertEqual(graph.liked_comments, [])

        # Clear dry-run record and run LIVE (also verify auto-like + instant hot-lead Telegram alert)
        self.db.record_event(event_key="comment:cmt_1", channel="comment", status="x")  # reset via fresh id below
        graph.comments_by_post["post_1"].append(
            {"id": "cmt_2", "message": "Gọi cho anh số 0987654321 nhé", "from": {"id": "user_77", "name": "Minh"}, "created_time": created}
        )
        with mock.patch("app.reporter.discover_telegram_owners", return_value=("12345:FAKE_TOKEN_VALUE_1234567890", ["999"])):
            with mock.patch("app.reporter.send_telegram_text", return_value=1) as mocked_hot_tg:
                res_live = engine.process_poll_cycle(dry_run_override=False, now=now)
                self.assertTrue(mocked_hot_tg.called)
                alert_text = mocked_hot_tg.call_args[0][2]
                self.assertIn("0987654321", alert_text)
                self.assertIn("Minh", alert_text)
        self.assertEqual(res_live["comments_replied"], 1)
        self.assertEqual(graph.liked_comments, ["cmt_2"])
        self.assertEqual(graph.hidden_comments, ["cmt_2"])
        self.assertEqual(len(graph.private_replies), 1)

        # Second run dedupes cmt_2
        res_again = engine.process_poll_cycle(dry_run_override=False, now=now)
        self.assertEqual(res_again["comments_replied"], 0)

    def test_inbox_polling_human_takeover_and_ai_fallback(self) -> None:
        now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
        t_recent = (now - timedelta(minutes=2)).isoformat()
        t_cust = (now - timedelta(minutes=1)).isoformat()

        # Case 1: Staff manually replied recently -> auto-pause 60m, bot stays silent
        graph = FakeGraphClient(
            conversations=[
                {
                    "id": "conv_1",
                    "participants": {"data": [{"id": "psid_cust_1", "name": "Khách A"}, {"id": "page_100", "name": "Shop Demo AI"}]},
                    "messages": {
                        "data": [
                            {"id": "m_cust_2", "message": "Ok cảm ơn em", "from": {"id": "psid_cust_1", "name": "Khách A"}, "created_time": t_cust},
                            {"id": "m_staff_1", "message": "Chào anh, em là nhân viên trực page", "from": {"id": "page_100", "name": "Shop Demo AI"}, "created_time": t_recent},
                        ]
                    },
                },
                {
                    "id": "conv_2",
                    "participants": {"data": [{"id": "psid_cust_2", "name": "Khách B"}, {"id": "page_100", "name": "Shop Demo AI"}]},
                    "messages": {
                        "data": [
                            {"id": "m_cust_3", "message": "Giá khóa học bao nhiêu?", "from": {"id": "psid_cust_2", "name": "Khách B"}, "created_time": t_cust},
                        ]
                    },
                },
            ]
        )
        ai = FakeAIClient(fail=True)  # verify graceful fallback when AI errors
        engine = FanpageEngine(self.cfg, self.db, graph_client=graph, ai_client=ai)
        res = engine.process_poll_cycle(now=now)
        self.assertEqual(res["human_takeovers"], 1)
        self.assertEqual(res["inbox_paused"], 1)
        self.assertEqual(res["inbox_replied"], 1)
        self.assertEqual(len(graph.sent_inbox), 1)
        self.assertEqual(graph.sent_inbox[0][0], "psid_cust_2")
        self.assertEqual(graph.sent_inbox[0][1], self.cfg.fallback_reply)

        # Ensure history archive never leaks raw PSID
        hist_files = list(self.cfg.history_dir.glob("*.md"))
        self.assertTrue(hist_files)
        hist_txt = hist_files[0].read_text(encoding="utf-8")
        self.assertNotIn("psid_cust_1", hist_txt)
        self.assertNotIn("psid_cust_2", hist_txt)

    def test_webhook_server_verify_signature_echo_and_feed(self) -> None:
        graph = FakeGraphClient()
        ai = FakeAIClient(reply="Dạ có sẵn hàng ạ!")
        engine = FanpageEngine(self.cfg, self.db, graph_client=graph, ai_client=ai)
        srv = create_webhook_server(self.cfg, self.db, engine, host="127.0.0.1", port=0, sync_processing=True)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            # Verify GET challenge
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/webhook/facebook?hub.mode=subscribe&hub.verify_token=verify_tok_abc&hub.challenge=CHAL99") as resp:
                self.assertEqual(resp.read().decode("utf-8"), "CHAL99")

            # Invalid signature rejected
            bad_body = json.dumps({"entry": []}).encode("utf-8")
            bad_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/webhook/facebook",
                data=bad_body,
                headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=deadbeef"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(bad_req)
            self.assertEqual(ctx.exception.code, 403)

            # Valid signature: human echo pauses customer, bot echo does not, customer msg replies
            payload = {
                "entry": [
                    {
                        "messaging": [
                            {
                                "sender": {"id": "page_100"},
                                "recipient": {"id": "cust_echo_1"},
                                "message": {"mid": "m_echo_staff", "text": "Nhân viên nhắn", "is_echo": True},
                            },
                            {
                                "sender": {"id": "page_100"},
                                "recipient": {"id": "cust_ok_2"},
                                "message": {"mid": "m_echo_bot", "text": "Bot nhắn", "is_echo": True, "metadata": BOT_ECHO_METADATA},
                            },
                            {
                                "sender": {"id": "cust_echo_1"},
                                "recipient": {"id": "page_100"},
                                "message": {"mid": "m_c1", "text": "Alo"},
                            },
                            {
                                "sender": {"id": "cust_ok_2"},
                                "recipient": {"id": "page_100"},
                                "message": {"mid": "m_c2", "text": "Shop ơi"},
                            },
                        ],
                        "changes": [
                            {
                                "field": "feed",
                                "value": {
                                    "item": "comment",
                                    "verb": "add",
                                    "comment_id": "wh_cmt_1",
                                    "from": {"id": "cust_cmt", "name": "Hà"},
                                    "message": "Còn hàng không shop?",
                                },
                            }
                        ],
                    }
                ]
            }
            raw_body = json.dumps(payload).encode("utf-8")
            sig = "sha256=" + hmac.new(b"app_sec_123", raw_body, hashlib.sha256).hexdigest()
            self.assertTrue(verify_hub_signature(raw_body, sig, "app_sec_123"))

            ok_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/webhook/facebook",
                data=raw_body,
                headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig},
                method="POST",
            )
            with urllib.request.urlopen(ok_req) as resp:
                self.assertEqual(resp.status, 200)

            self.assertEqual(len(graph.sent_inbox), 1)
            self.assertEqual(graph.sent_inbox[0][0], "cust_ok_2")
            self.assertEqual(len(graph.replied_comments), 1)
            self.assertEqual(graph.replied_comments[0][0], "wh_cmt_1")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_daily_report_markdown_csv_and_telegram(self) -> None:
        today = current_local_dt(self.cfg.timezone_offset_hours).strftime("%Y-%m-%d")
        self.db.record_event(
            event_key="comment:r1",
            channel="comment",
            user_hash="psid_aaa",
            user_name="Nguyễn Văn An",
            inbound_text="Cho hỏi học phí Python, sđt mình 0911222333",
            reply_text="Dạ học phí đang ưu đãi ạ",
            status="replied",
        )
        self.db.record_event(
            event_key="msg:r1b",
            channel="inbox",
            user_hash="psid_aaa",
            user_name="Nguyễn Văn An",
            inbound_text="Có dạy lập trình Rust không shop?",
            reply_text="Dạ hiện tại bên em chưa có thông tin về khóa Rust, em xin phép ghi nhận ạ.",
            status="replied",
        )
        self.db.record_event(
            event_key="msg:r2",
            channel="inbox",
            user_hash="psid_bbb",
            user_name="Trần Thị Bình",
            inbound_text="Tư vấn khóa học Python",
            reply_text="",
            status="paused",
        )
        with mock.patch("app.reporter.discover_telegram_owners", return_value=("12345:FAKE_TOKEN_VALUE_1234567890", ["999"])):
            with mock.patch("app.reporter.send_telegram_text", return_value=1) as mocked_tg:
                with mock.patch("app.reporter.send_telegram_document", return_value=1) as mocked_doc:
                    res = generate_daily_report(self.cfg, self.db, report_date=today, send_telegram=True)
                    self.assertTrue(res["sent_telegram"])
                    self.assertTrue(mocked_tg.called)
                    self.assertTrue(mocked_doc.called)
        self.assertEqual(res["unique_customers"], 2)
        self.assertEqual(len(res["hot_leads"]), 1)
        self.assertEqual(res["hot_leads"][0]["phone"], "0911222333")
        self.assertEqual(len(res["knowledge_gaps"]), 1)
        self.assertIn("Rust", res["knowledge_gaps"][0]["question"])
        self.assertTrue(Path(res["markdown_path"]).is_file())
        md_txt = Path(res["markdown_path"]).read_text(encoding="utf-8")
        self.assertIn("Nguyễn Văn An", md_txt)
        self.assertIn("0911222333", md_txt)
        csv_bytes = Path(res["csv_path"]).read_bytes()
        self.assertTrue(csv_bytes.startswith(b"\xef\xbb\xbf"))
        csv_txt = csv_bytes.decode("utf-8-sig")
        self.assertIn("psid_aaa", csv_txt)
        self.assertIn("Nguyễn Văn An", csv_txt)
        self.assertIn("0911222333", csv_txt)
        self.assertIn("Cần bổ sung", csv_txt)

        # Also verify native Windows OpenClaw openclaw.json botToken fallback (without telegram.token file)
        fake_oc = self.root / "fake_oc"
        fake_oc.mkdir(exist_ok=True)
        (fake_oc / "openclaw.json").write_text(
            json.dumps(
                {
                    "channels": {
                        "telegram": {
                            "botToken": "777888:ABCdefGHIjklMNOpqrSTUvwxYZ123456",
                            "allowFrom": ["555666777"],
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        d_tok, d_owners = discover_telegram_owners([fake_oc])
        self.assertEqual(d_tok, "777888:ABCdefGHIjklMNOpqrSTUvwxYZ123456")
        self.assertEqual(d_owners, ["555666777"])

    def test_returning_customer_memory_and_mood_guard_escalation(self) -> None:
        now = datetime(2026, 12, 17, 4, 30, tzinfo=timezone.utc)
        three_days_ago = (now - timedelta(days=3)).isoformat()
        t_msg1 = (now - timedelta(minutes=3)).isoformat()
        t_msg2 = (now - timedelta(minutes=2)).isoformat()
        t_msg3 = (now - timedelta(minutes=1)).isoformat()
        t_msg4 = now.isoformat()

        # Seed prior interaction from 3 days ago on Comment where customer left their phone number
        cust_id = "psid_vip_888"
        cust_hash = hash_psid(cust_id, self.cfg.psid_salt)
        self.db.record_event(
            event_key="comment:old_c1",
            channel="comment",
            user_hash=cust_hash,
            user_name="Lê Minh",
            inbound_text="Tư vấn giúp anh khóa Python AI nhé, sđt 0933444555",
            reply_text="Dạ em đã ghi nhận số Zalo của anh Minh ạ!",
            status="replied",
            created_at=three_days_ago,
        )

        # Step 1: Returning customer messages in Inbox + asks polite refund policy question (must NOT false-trigger Mood Guard)
        graph = FakeGraphClient(
            posts=[{"id": "p_mood", "message": "Khóa học Python"}],
            comments_by_post={
                "p_mood": [
                    {
                        "id": "cmt_angry_1",
                        "message": "Shop lừa đảo treo đầu dê à, bực mình thật!",
                        "from": {"id": "user_angry_99", "name": "Hoàng"},
                        "created_time": t_msg1,
                    }
                ]
            },
            conversations=[
                {
                    "id": "conv_vip_888",
                    "participants": {"data": [{"id": cust_id, "name": "Lê Minh"}, {"id": "page_100", "name": "Shop Demo AI"}]},
                    "messages": {
                        "data": [
                            {"id": "m_vip_2", "message": "Chính sách hoàn tiền nếu bận lịch học thế nào em?", "from": {"id": cust_id, "name": "Lê Minh"}, "created_time": t_msg2},
                            {"id": "m_vip_1", "message": "Em ơi hôm trước anh hỏi khóa học đó", "from": {"id": cust_id, "name": "Lê Minh"}, "created_time": t_msg1},
                        ]
                    },
                }
            ],
        )
        ai = FakeAIClient(reply="Dạ chào anh Lê Minh quay lại! Bên em đã có SĐT của anh và hỗ trợ bảo lưu linh hoạt ạ.")
        engine = FanpageEngine(self.cfg, self.db, graph_client=graph, ai_client=ai)

        with mock.patch("app.reporter.discover_telegram_owners", return_value=("12345:FAKE_TOKEN_VALUE_1234567890", ["999"])):
            with mock.patch("app.reporter.send_telegram_text", return_value=1) as mocked_tg:
                res1 = engine.process_poll_cycle(now=now)
                # Angry comment triggered Mood Guard (1 escalation) -> NOT liked, personalized apology sent, Telegram alerted!
                self.assertEqual(res1.get("mood_escalations"), 1)
                self.assertNotIn("cmt_angry_1", graph.liked_comments)
                self.assertEqual(len(graph.replied_comments), 1)
                self.assertIn("xin lỗi anh/chị Hoàng", graph.replied_comments[0][1])
                self.assertTrue(mocked_tg.called)
                self.assertIn("KHÁCH ĐANG BỨC XÚC", mocked_tg.call_args[0][2])

        # Verify Returning Customer Memory was injected into AI prompt AND polite "chính sách hoàn tiền" did NOT trigger Mood Guard
        self.assertEqual(res1["inbox_replied"], 1)
        vip_calls = [c for c in ai.calls if c["channel"] == "inbox"]
        self.assertEqual(len(vip_calls), 1)
        mem_prompt = vip_calls[0]["customer_memory_context"]
        self.assertIn("HỒ SƠ TRÍ NHỚ KHÁCH QUEN", mem_prompt)
        self.assertIn("0933444555", mem_prompt)
        self.assertIn("TUYỆT ĐỐI KHÔNG xin lại số điện thoại", mem_prompt)
        self.assertIn("Tư vấn giúp anh khóa Python AI", mem_prompt)

        # Step 2: Now customer Lê Minh gets upset in Inbox -> Mood Guard apologizes, includes his historical phone 0933444555 in Telegram alert, and pauses conv_vip_888!
        graph.conversations[0]["messages"]["data"].insert(
            0,
            {
                "id": "m_vip_3_upset",
                "message": "Sao bên shop làm ăn kiểu gì gọi mãi không nghe vậy!",
                "from": {"id": cust_id, "name": "Lê Minh"},
                "created_time": t_msg3,
            },
        )
        with mock.patch("app.reporter.discover_telegram_owners", return_value=("12345:FAKE_TOKEN_VALUE_1234567890", ["999"])):
            with mock.patch("app.reporter.send_telegram_text", return_value=1) as mocked_tg2:
                res2 = engine.process_poll_cycle(now=now)
                self.assertEqual(res2.get("mood_escalations"), 1)
                self.assertTrue(mocked_tg2.called)
                tg_alert_2 = mocked_tg2.call_args[0][2]
                self.assertIn("Lê Minh", tg_alert_2)
                self.assertIn("0933444555", tg_alert_2)  # Historical phone surfaced automatically!
                self.assertIn("làm ăn kiểu gì", tg_alert_2)

        self.assertIn("xin lỗi anh/chị Lê Minh", graph.sent_inbox[-1][1])
        self.assertTrue(self.db.get_pause_state(cust_id, now=now + timedelta(minutes=10))["paused"])

        # Step 3: Follow-up message 1 minute later stays paused for human manager takeover
        graph.conversations[0]["messages"]["data"].insert(
            0,
            {
                "id": "m_vip_4_after",
                "message": "Kiểm tra giúp anh ngay nhé",
                "from": {"id": cust_id, "name": "Lê Minh"},
                "created_time": t_msg4,
            },
        )
        res3 = engine.process_poll_cycle(now=now + timedelta(minutes=1))
        self.assertEqual(res3["inbox_paused"], 1)
        self.assertEqual(res3["inbox_replied"], 0)

    def test_dashboard_api_csrf_knowledge_and_settings(self) -> None:
        srv = create_dashboard_server(self.root, host="127.0.0.1", port=0, csrf_token="csrf_demo_123")
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status") as resp:
                st = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(st["ok"])
                self.assertEqual(st["page_id"], "page_100")

            # POST without CSRF must fail 403
            no_csrf = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/settings",
                data=json.dumps({"PAUSED": "true"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(no_csrf)
            self.assertEqual(ctx.exception.code, 403)

            # Save knowledge file with CSRF
            kb_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/knowledge",
                data=json.dumps({"name": "02_bang_gia.md", "content": "# Bảng giá\n- Gói A: 500k"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": "csrf_demo_123"},
                method="POST",
            )
            with urllib.request.urlopen(kb_req) as resp:
                self.assertEqual(resp.status, 200)

            kb_ctx = build_knowledge_context(self.cfg.knowledge_dir, "giá gói A")
            self.assertIn("Gói A: 500k", kb_ctx)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_one_click_oauth_and_fanpage_picker_auto_activates_live(self) -> None:
        # Simulate bundled app_oauth_config.json without any META_APP_ID in .env
        inst_dir = self.root / "installer"
        inst_dir.mkdir(parents=True, exist_ok=True)
        (inst_dir / "app_oauth_config.json").write_text(
            json.dumps({"facebook": {"app_id": "fb_bundled_111", "app_secret": "fb_sec_222"}}),
            encoding="utf-8",
        )
        update_env_file(self.root / ".env", {"PAUSED": "true", "DRY_RUN": "true"}, remove_keys=("META_ACCESS_TOKEN", "META_PAGE_ID", "META_PAGE_NAME"))

        fake_graph = FakeGraphClient()
        os.environ["EMTROLY_DISABLE_WORKER_SPAWN"] = "1"
        srv = create_dashboard_server(self.root, host="127.0.0.1", port=0, csrf_token="csrf_1click", graph_client=fake_graph)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status") as resp:
                st = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(st["oauth_ready"])
                self.assertTrue(st["bundled_oauth_ready"])
                self.assertFalse(st["has_token"])

            # Start OAuth (with custom self app so callback goes straight to localhost:<port>/oauth/callback in test)
            start_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/oauth-start",
                data=json.dumps({"use_default": False, "app_id": "self_app_1", "app_secret": "self_sec_1"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": "csrf_1click"},
                method="POST",
            )
            with urllib.request.urlopen(start_req) as resp:
                oauth_info = json.loads(resp.read().decode("utf-8"))
                self.assertIn("dialog/oauth", oauth_info["auth_url"])

            parsed_auth = urllib.parse.urlparse(oauth_info["auth_url"])
            state_nonce = urllib.parse.parse_qs(parsed_auth.query)["state"][0]

            # Complete OAuth callback -> auto-fetches customer's Fanpages
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/oauth/callback?code=DEMO_CODE&state={urllib.parse.quote(state_nonce)}") as resp:
                self.assertEqual(resp.status, 200)

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status") as resp:
                st_after = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(len(st_after["pending_pages"]), 2)
                self.assertEqual(st_after["pending_pages"][1]["page_name"], "Fanpage Mỹ Phẩm B")

            # Customer clicks "Chọn & Bật trả lời tự động ngay" on Fanpage Mỹ Phẩm B
            sel_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/select-page",
                data=json.dumps({"page_id": "page_202", "activate_mode": "live"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": "csrf_1click"},
                method="POST",
            )
            with urllib.request.urlopen(sel_req) as resp:
                sel_res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(sel_res["ok"])
                self.assertEqual(sel_res["page_id"], "page_202")

            final_cfg = AppConfig.load(self.root)
            self.assertEqual(final_cfg.meta_page_id, "page_202")
            self.assertEqual(final_cfg.meta_page_name, "Fanpage Mỹ Phẩm B")
            self.assertEqual(final_cfg.meta_access_token, "ptok_202")
            self.assertFalse(final_cfg.paused)
            self.assertFalse(final_cfg.dry_run)
        finally:
            os.environ.pop("EMTROLY_DISABLE_WORKER_SPAWN", None)
            srv.shutdown()
            srv.server_close()

    def test_single_instance_worker_lock_and_heartbeat(self) -> None:
        self.assertTrue(acquire_worker_lock(self.root))
        st = get_worker_status(self.root)
        self.assertTrue(st["running"])
        self.assertEqual(st["pid"], os.getpid())
        release_worker_lock(self.root)
        self.assertFalse(get_worker_status(self.root)["running"])

    def test_method1_single_token_auto_discovers_page_id_on_poll(self) -> None:
        # Only META_ACCESS_TOKEN is filled (META_PAGE_ID left blank) -> auto-discovers page & replies!
        update_env_file(
            self.root / ".env",
            {"META_ACCESS_TOKEN": "single_box_tok", "PAUSED": "false", "DRY_RUN": "false"},
            remove_keys=("META_PAGE_ID", "META_PAGE_NAME"),
        )
        cfg = AppConfig.load(self.root)
        self.assertEqual(cfg.meta_page_id, "")
        now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
        graph = FakeGraphClient(
            posts=[{"id": "p_m1", "message": "Bài test 1 ô"}],
            comments_by_post={
                "p_m1": [{"id": "c_m1", "message": "Cho hỏi giá ạ", "from": {"id": "u_9", "name": "Hùng"}, "created_time": now.isoformat()}]
            },
        )
        ai = FakeAIClient(reply="Dạ shop tư vấn ngay ạ!")
        engine = FanpageEngine(cfg, self.db, graph_client=graph, ai_client=ai)
        res = engine.process_poll_cycle(now=now)
        self.assertEqual(res["comments_replied"], 1)
        reloaded = AppConfig.load(self.root)
        self.assertEqual(reloaded.meta_page_id, "page_201")
        self.assertEqual(reloaded.meta_page_name, "Fanpage Thời Trang A")

    def test_knowledge_path_traversal_sanitized(self) -> None:
        ensure_default_knowledge(self.cfg.knowledge_dir)
        saved = save_knowledge_file(self.cfg.knowledge_dir, "../../evil.txt", "safe")
        self.assertEqual(saved.parent, self.cfg.knowledge_dir.resolve())
        self.assertEqual(saved.name, "evil.txt")

    def test_installer_end_to_end_fresh_and_update_preserves_env(self) -> None:
        with tempfile.TemporaryDirectory() as env_tmp:
            base = Path(env_tmp)
            home = base / "home"
            local = base / "local"
            oc_root = home / "openclaw"
            (oc_root / "workspace").mkdir(parents=True)
            (oc_root / "openclaw.json").write_text(json.dumps({"commands": {"ownerAllowFrom": ["telegram:12345"]}}), encoding="utf-8")

            env = {
                **os.environ,
                "USERPROFILE": str(home),
                "HOME": str(home),
                "LOCALAPPDATA": str(local),
                "EMTROLY_DISABLE_TELEGRAM_NOTICE": "1",
                "EMTROLY_SKIP_TASK_REGISTER": "1",
            }
            installer_py = MODULE_DIR / "installer" / "install_fanpage_auto_reply.py"
            res1 = subprocess.run(
                [sys.executable, str(installer_py), "--no-restart"],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(res1.returncode, 0, res1.stdout + res1.stderr)

            app_dir = local / "EmTroLy" / "Apps" / "fanpage-auto-reply" if os.name == "nt" else home / ".local/share/installer_emtroly/apps/fanpage-auto-reply"
            runtime_json = app_dir / "fanpage-auto-reply.runtime.json"
            self.assertTrue(runtime_json.is_file(), "runtime.json not created")
            self.assertTrue((oc_root / "workspace" / "skills" / "fanpage-auto-reply-windows" / "SKILL.md").is_file())

            # Write user token into .env and verify --update preserves it
            update_env_file(app_dir / ".env", {"META_ACCESS_TOKEN": "keep_user_token"})
            # Also test UTF-8 BOM openclaw.json resilience & plugin registration
            (oc_root / "openclaw.json").write_bytes(
                b"\xef\xbb\xbf"
                + json.dumps({"commands": {"ownerAllowFrom": ["telegram:12345"]}}).encode("utf-8")
            )
            res2 = subprocess.run(
                [sys.executable, str(installer_py), "--update", "--no-restart"],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(res2.returncode, 0, res2.stdout + res2.stderr)
            self.assertEqual(parse_env_file(app_dir / ".env").get("META_ACCESS_TOKEN"), "keep_user_token")
            oc_cfg = json.loads((oc_root / "openclaw.json").read_text(encoding="utf-8"))
            self.assertIn("fanpage-auto-reply", oc_cfg.get("plugins", {}).get("entries", {}))
            self.assertTrue(oc_cfg["plugins"]["entries"]["fanpage-auto-reply"]["enabled"])
            self.assertTrue((app_dir / "openclaw-plugin" / "openclaw.plugin.json").is_file())

    def test_cli_add_knowledge_and_openclaw_plugin_commands(self) -> None:
        res_kn = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-m",
                "app.cli",
                "--app-root",
                str(self.root),
                "add-knowledge",
                "--title",
                "Bảng giá 2026",
                "--content",
                "Gói Pro 599k/tháng, mở cửa 8h-22h.",
            ],
            cwd=str(MODULE_DIR),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(res_kn.returncode, 0, res_kn.stdout + res_kn.stderr)
        kn_data = json.loads(res_kn.stdout)
        self.assertTrue(kn_data["ok"])
        self.assertTrue((self.root / "knowledge" / "02_bo_sung_qua_bot.md").is_file())

        node_bin = shutil.which("node") or shutil.which("node.exe")
        if not node_bin:
            return
        shutil.copytree(MODULE_DIR / "app", self.root / "app", dirs_exist_ok=True)
        plugin_mjs = (MODULE_DIR / "openclaw-plugin" / "index.mjs").resolve().as_posix()
        probe = (
            f"import reg from 'file:///{plugin_mjs.lstrip('/')}';\n"
            "const cmds = new Map();\n"
            "reg({ registerCommand(c) { cmds.set(c.name, c); } });\n"
            "if (!cmds.has('fanpage') || !cmds.has('cskh')) throw new Error('missing-commands');\n"
            f"const cfg = {{ plugins: {{ entries: {{ 'fanpage-auto-reply': {{ config: {{ fanpageAppDir: {json.dumps(str(self.root))} }} }} }} }} }};\n"
            "const r1 = await cmds.get('fanpage').handler({ args: '', config: cfg, isAuthorizedSender: true });\n"
            "const r2 = await cmds.get('cskh').handler({ args: 'day Chính sách ship: Freeship đơn từ 300k', config: cfg, isAuthorizedSender: true });\n"
            "console.log(JSON.stringify({ s1: r1.text, s2: r2.text }));\n"
        )
        node_res = subprocess.run(
            [node_bin, "--input-type=module", "-e", probe],
            env={**os.environ, "PYTHON": sys.executable},
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=25,
        )
        self.assertEqual(node_res.returncode, 0, node_res.stdout + node_res.stderr)
        parsed = json.loads(node_res.stdout.strip())
        self.assertIn("CHĂM SÓC FANPAGE AI", parsed["s1"])
        self.assertIn("OPENCLAW WORKSPACE", parsed["s2"])

    def test_workspace_per_page_isolation_docx_xlsx_pdf_upload_and_sheet_sync(self) -> None:
        import base64
        import http.server
        import zipfile
        import zlib

        ws_dir = self.root / "mock_openclaw_workspace"
        ws_dir.mkdir(parents=True)
        env_ws = {**os.environ, "EMTROLY_FANPAGE_WORKSPACE_DIR": str(ws_dir), "PYTHON": sys.executable}

        # 1. Page A (Đào tạo lập trình) vs Page B (Phòng khám) must have isolated Workspace folders & Roles
        update_env_file(self.root / ".env", {"META_PAGE_ID": "page_edu_101", "META_PAGE_NAME": "Học Viện Code"})
        r_role_a = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "app.cli", "--app-root", str(self.root), "set-role", "--role", "khoa-hoc"],
            cwd=str(MODULE_DIR),
            env=env_ws,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(r_role_a.returncode, 0, r_role_a.stdout + r_role_a.stderr)
        role_a_json = json.loads(r_role_a.stdout)
        self.assertTrue(role_a_json["in_openclaw_workspace"])
        self.assertEqual(role_a_json["role_preset"], "education")

        # Create real .docx, .xlsx, and FlateDecode .pdf files and import them into Page A's OpenClaw Workspace
        docx_path = self.root / "Lo_trinh_Python.docx"
        with zipfile.ZipFile(docx_path, "w") as zf:
            zf.writestr(
                "word/document.xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                "<w:p><w:r><w:t>Khóa Python Thực Chiến 2026</w:t></w:r></w:p>"
                "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Gói học</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Học phí</w:t></w:r></w:p></w:tc></w:tr>"
                "<w:tr><w:tc><w:p><w:r><w:t>Kèm 1-1</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>2.500.000đ</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
                "</w:body></w:document>",
            )

        xlsx_path = self.root / "Lich_khai_giang.xlsx"
        with zipfile.ZipFile(xlsx_path, "w") as zf:
            zf.writestr(
                "xl/sharedStrings.xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                "<si><t>Lớp</t></si><si><t>Lịch học</t></si><si><t>Python Tối T3-T5</t></si><si><t>19h30 - 21h30</t></si></sst>",
            )
            zf.writestr(
                "xl/workbook.xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheets><sheet name="KhaiGiang" sheetId="1"/></sheets></workbook>',
            )
            zf.writestr(
                "xl/worksheets/sheet1.xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
                '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2" t="s"><v>3</v></c></row>'
                "</sheetData></worksheet>",
            )

        pdf_stream = zlib.compress(b"BT /F1 12 Tf (Chinh sach bao luu khoa hoc 6 thang mien phi) Tj ET")
        pdf_bytes = b"%PDF-1.4\n1 0 obj << /Length " + str(len(pdf_stream)).encode() + b" >>\nstream\n" + pdf_stream + b"\nendstream\nendobj\n%%EOF"
        pdf_path = self.root / "Chinh_sach.pdf"
        pdf_path.write_bytes(pdf_bytes)

        for doc_p in (docx_path, xlsx_path, pdf_path):
            r_imp = subprocess.run(
                [sys.executable, "-X", "utf8", "-m", "app.cli", "--app-root", str(self.root), "import-file", "--path", str(doc_p)],
                cwd=str(MODULE_DIR),
                env=env_ws,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(r_imp.returncode, 0, r_imp.stdout + r_imp.stderr)
            imp_json = json.loads(r_imp.stdout)
            self.assertTrue(Path(imp_json["saved_path"]).is_file())
            self.assertIn("fanpage-knowledge", imp_json["saved_path"])

        page_a_ws = ws_dir / "fanpage-knowledge" / "page_edu_101"
        self.assertTrue((page_a_ws / "doc_Lo_trinh_Python.md").is_file())
        self.assertIn("2.500.000đ", (page_a_ws / "doc_Lo_trinh_Python.md").read_text(encoding="utf-8"))
        self.assertIn("Python Tối T3-T5", (page_a_ws / "doc_Lich_khai_giang.md").read_text(encoding="utf-8"))
        self.assertIn("Chinh sach bao luu", (page_a_ws / "doc_Chinh_sach.md").read_text(encoding="utf-8"))
        # Verify mirror copy & Workspace index README.md
        self.assertTrue((self.root / "knowledge" / "page_edu_101" / "doc_Lo_trinh_Python.md").is_file())
        self.assertTrue((ws_dir / "fanpage-knowledge" / "README.md").is_file())

        # 2. Switch to Page B (Phòng khám) -> must NOT mix Page A's course documents or role!
        update_env_file(self.root / ".env", {"META_PAGE_ID": "page_clinic_202", "META_PAGE_NAME": "Phòng Khám Tâm An"})

        # Mock a zero-OAuth Google Sheet CSV endpoint with Role row + Q&A rows
        csv_payload = (
            "Nhóm,Tình huống,Hướng dẫn trả lời,Trạng thái\n"
            "Vai trò,Bạn là lễ tân đặt lịch Phòng Khám Tâm An. Xin SĐT và giờ hẹn.,BẬT,BẬT\n"
            "Đặt lịch,Khám tổng quát giá bao nhiêu?,Gói khám tổng quát là 450.000đ làm việc 7h30-19h00.,BẬT\n"
            "Nội bộ,Tin nháp chưa công bố,Không dùng dòng này,TẮT\n"
        ).encode("utf-8")

        class SheetMockHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Length", str(len(csv_payload)))
                self.end_headers()
                self.wfile.write(csv_payload)

        sheet_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SheetMockHandler)
        t_sh = threading.Thread(target=sheet_srv.serve_forever, daemon=True)
        t_sh.start()
        try:
            mock_url = f"http://127.0.0.1:{sheet_srv.server_address[1]}/sheet.csv"
            r_sh = subprocess.run(
                [sys.executable, "-X", "utf8", "-m", "app.cli", "--app-root", str(self.root), "sync-sheet", "--url", mock_url],
                cwd=str(MODULE_DIR),
                env=env_ws,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(r_sh.returncode, 0, r_sh.stdout + r_sh.stderr)
            page_b_ws = ws_dir / "fanpage-knowledge" / "page_clinic_202"
            synced_md = (page_b_ws / "00_google_sheet_tri_thuc.md").read_text(encoding="utf-8")
            self.assertIn("450.000đ", synced_md)
            self.assertNotIn("Không dùng dòng này", synced_md)
            self.assertFalse((page_b_ws / "doc_Lo_trinh_Python.md").exists())

            # Also verify Dashboard /api/knowledge/upload writes straight into Page B's OpenClaw Workspace
            with mock.patch.dict(os.environ, {"EMTROLY_FANPAGE_WORKSPACE_DIR": str(ws_dir)}):
                dash_srv = create_dashboard_server(self.root, host="127.0.0.1", port=0, csrf_token="csrf_ws")
                t_d = threading.Thread(target=dash_srv.serve_forever, daemon=True)
                t_d.start()
                try:
                    dport = dash_srv.server_address[1]
                    up_body = json.dumps(
                        {
                            "filename": "Quy_trinh_kham.txt",
                            "data_base64": base64.b64encode("Nhịn ăn sáng trước khi xét nghiệm máu 8 tiếng.".encode("utf-8")).decode("ascii"),
                        }
                    ).encode("utf-8")
                    up_req = urllib.request.Request(
                        f"http://127.0.0.1:{dport}/api/knowledge/upload",
                        data=up_body,
                        headers={"Content-Type": "application/json", "X-CSRF-Token": "csrf_ws"},
                        method="POST",
                    )
                    with urllib.request.urlopen(up_req, timeout=10) as resp:
                        up_res = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(up_res["ok"])
                    self.assertTrue((page_b_ws / "Quy_trinh_kham.txt").is_file())
                finally:
                    dash_srv.shutdown()
                    dash_srv.server_close()

            # Also verify OpenClaw plugin auto-imports Telegram attached .docx AND exposes native natural-language tool fanpage_ai_manager!
            node_bin = shutil.which("node") or shutil.which("node.exe")
            if node_bin:
                shutil.copytree(MODULE_DIR / "app", self.root / "app", dirs_exist_ok=True)
                plugin_mjs = (MODULE_DIR / "openclaw-plugin" / "index.mjs").resolve().as_posix()
                att_probe = (
                    f"import reg from 'file:///{plugin_mjs.lstrip('/')}';\n"
                    "const cmds = new Map();\n"
                    "const tools = new Map();\n"
                    "reg({ registerCommand(c) { cmds.set(c.name, c); }, registerTool(spec, meta) { tools.set(meta.name, spec); } });\n"
                    "if (!tools.has('fanpage_ai_manager')) throw new Error('missing-nl-tool');\n"
                    f"const cfg = {{ plugins: {{ entries: {{ 'fanpage-auto-reply': {{ config: {{ fanpageAppDir: {json.dumps(str(self.root))} }} }} }} }} }};\n"
                    f"const r = await cmds.get('fanpage').handler({{ args: '', attachments: [{{ path: {json.dumps(str(docx_path))}, filename: 'Tai_lieu_Telegram.docx' }}], config: cfg, isAuthorizedSender: true }});\n"
                    "const nlTool = tools.get('fanpage_ai_manager').create({ config: cfg, isAuthorizedSender: true });\n"
                    "const nlRes = await nlTool.execute('call_1', { action: 'add_knowledge', title: 'Hỏi tự nhiên', content: 'Khám buổi tối đến 20h00' });\n"
                    "const cfgRes = await nlTool.execute('call_2', { action: 'configure', mood_apology_reply: 'Dạ phòng khám xin lỗi {name} ạ!', hide_phone: true });\n"
                    "const stCmd = await cmds.get('fanpage').handler({ args: '', config: cfg, isAuthorizedSender: true });\n"
                    "console.log(JSON.stringify({ att: r.text, nl: nlRes.details, cfg: cfgRes.details, st: stCmd.text }));\n"
                )
                n_res = subprocess.run(
                    [node_bin, "--input-type=module", "-e", att_probe],
                    env=env_ws,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=25,
                )
                self.assertEqual(n_res.returncode, 0, n_res.stdout + n_res.stderr)
                n_out = json.loads(n_res.stdout.strip())
                self.assertIn("OPENCLAW WORKSPACE", n_out["att"])
                self.assertTrue(n_out["nl"]["in_openclaw_workspace"])
                self.assertTrue(n_out["cfg"]["hide_phone_comments"])
                self.assertEqual(n_out["cfg"]["mood_apology_reply"], "Dạ phòng khám xin lỗi {name} ạ!")
                self.assertNotIn("8825", n_out["st"])
                self.assertIn("Nhớ khách quen BẬT", n_out["st"])
                self.assertTrue((page_b_ws / "doc_Tai_lieu_Telegram.md").is_file())
                self.assertIn("20h00", (page_b_ws / "02_bo_sung_qua_bot.md").read_text(encoding="utf-8"))
        finally:
            sheet_srv.shutdown()
            sheet_srv.server_close()

    def test_fresh_pc_secret_provider_preserved_status_counts_and_portable_python(self) -> None:
        # 1. Verify `cli.py status` accurately reports `today.replied` and `today.dry_run_drafts`
        self.db.record_event(
            event_key="comment:st_1",
            channel="comment",
            user_hash="psid_s1",
            user_name="Khách 1",
            inbound_text="Hỏi giá",
            reply_text="Dạ 500k",
            status="replied",
        )
        self.db.record_event(
            event_key="msg:st_2",
            channel="inbox",
            user_hash="psid_s2",
            user_name="Khách 2",
            inbound_text="Còn hàng không",
            reply_text="Dạ còn ạ",
            status="replied",
        )
        self.db.record_event(
            event_key="comment:st_3",
            channel="comment",
            user_hash="psid_s3",
            user_name="Khách 3",
            inbound_text="Ship sao shop",
            reply_text="Dạ freeship",
            status="dry_run",
        )
        st_res = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "app.cli", "--app-root", str(self.root), "status"],
            cwd=str(MODULE_DIR),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(st_res.returncode, 0, st_res.stdout + st_res.stderr)
        st_json = json.loads(st_res.stdout)
        self.assertEqual(st_json["today"]["replied"], 2)
        self.assertEqual(st_json["today"]["dry_run_drafts"], 1)

        # 2. Verify installer preserves file-backed OpenClaw `apiKey` dict and excludes private internal skills
        with tempfile.TemporaryDirectory() as env_tmp:
            base = Path(env_tmp)
            home = base / "home"
            local = base / "local"
            oc_root = home / "openclaw"
            (oc_root / "workspace").mkdir(parents=True)
            secret_ref = {"source": "file", "provider": "customer", "id": "value"}
            (oc_root / "member-provider.secret").write_text("sk-customer-file-secret-123\n", encoding="utf-8")
            (oc_root / "openclaw.json").write_text(
                json.dumps(
                    {
                        "commands": {"ownerAllowFrom": ["telegram:12345"]},
                        "secrets": {
                            "providers": {
                                "customer": {"source": "file", "path": str(oc_root / "member-provider.secret"), "mode": "singleValue"}
                            }
                        },
                        "models": {
                            "providers": {
                                "customer": {
                                    "baseUrl": "http://127.0.0.1:1/v1",
                                    "apiKey": secret_ref,
                                    "models": [{"id": "gpt-6.2-sol"}],
                                }
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            # Also put another valid key in Codex/auth.json so auto-heal checks if secret needs updating
            codex_dir = local / "EmTroLy" / "Codex"
            codex_dir.mkdir(parents=True)
            (codex_dir / "auth.json").write_text(json.dumps({"OPENAI_API_KEY": "sk-codex-backup-999"}), encoding="utf-8")

            env = {
                **os.environ,
                "USERPROFILE": str(home),
                "HOME": str(home),
                "LOCALAPPDATA": str(local),
                "EMTROLY_DISABLE_TELEGRAM_NOTICE": "1",
                "EMTROLY_SKIP_TASK_REGISTER": "1",
            }
            installer_py = MODULE_DIR / "installer" / "install_fanpage_auto_reply.py"
            res = subprocess.run(
                [sys.executable, str(installer_py), "--no-restart"],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            after_cfg = json.loads((oc_root / "openclaw.json").read_text(encoding="utf-8"))
            self.assertEqual(
                after_cfg["models"]["providers"]["customer"]["apiKey"],
                secret_ref,
                "File-backed secret reference dict in openclaw.json must never be overwritten with a string!",
            )
            installed_skills = {p.name for p in (oc_root / "workspace" / "skills").iterdir() if p.is_dir()}
            self.assertNotIn("messenger-bstuannk-fanpage", installed_skills)
            self.assertNotIn("messenger-customer-history-daily-telegram-report", installed_skills)
            self.assertIn("fanpage-auto-reply-windows", installed_skills)

            # 3. Verify OpenClaw plugin ignores WindowsApps python stub when PYTHON env is unset
            node_bin = shutil.which("node") or shutil.which("node.exe")
            if node_bin and os.name == "nt":
                fake_winapps = base / "Microsoft" / "WindowsApps"
                fake_winapps.mkdir(parents=True)
                (fake_winapps / "python.exe").write_bytes(b"NOT_AN_EXE")
                dep_py_dir = local / "MemberInstaller" / "dependencies" / "python312"
                dep_py_dir.mkdir(parents=True)
                # Copy real python shim or point MemberInstaller python312 only if real exe; easier: test via node running `/fanpage` without PYTHON env when real Python is in PATH AFTER WindowsApps!
                real_py_dir = str(Path(sys.executable).resolve().parent)
                clean_env = {k: v for k, v in os.environ.items() if k.upper() != "PYTHON"}
                clean_env["LOCALAPPDATA"] = str(local)
                clean_env["PATH"] = str(fake_winapps) + os.pathsep + real_py_dir + os.pathsep + clean_env.get("PATH", "")
                shutil.copytree(MODULE_DIR / "app", self.root / "app", dirs_exist_ok=True)
                plugin_mjs = (MODULE_DIR / "openclaw-plugin" / "index.mjs").resolve().as_posix()
                probe = (
                    f"import reg from 'file:///{plugin_mjs.lstrip('/')}';\n"
                    "const cmds = new Map();\n"
                    "reg({ registerCommand(c) { cmds.set(c.name, c); } });\n"
                    f"const cfg = {{ plugins: {{ entries: {{ 'fanpage-auto-reply': {{ config: {{ fanpageAppDir: {json.dumps(str(self.root))} }} }} }} }} }};\n"
                    "const r = await cmds.get('fanpage').handler({ args: '', config: cfg, isAuthorizedSender: true });\n"
                    "console.log(JSON.stringify({ text: r.text }));\n"
                )
                n_res = subprocess.run(
                    [node_bin, "--input-type=module", "-e", probe],
                    env=clean_env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=25,
                )
                self.assertEqual(n_res.returncode, 0, n_res.stdout + n_res.stderr)
                self.assertIn("Đã phản hồi 2", json.loads(n_res.stdout.strip())["text"])


    def test_website_crawler_subpages_and_fanpagedoc_command(self) -> None:
        import http.server
        from app.web_crawler import crawl_website_knowledge, validate_public_web_url

        # 1. SSRF protection blocks localhost by default when allow_local=False
        with mock.patch.dict(os.environ, {"EMTROLY_ALLOW_LOCAL_WEB_CRAWL": "0"}):
            with self.assertRaises(ValueError):
                validate_public_web_url("http://127.0.0.1:8080")

        # 2. Spin up multi-page website + Google Docs plain-text endpoint
        pages_html = {
            "/": (
                "<!doctype html><html><head><title>Học Viện Anh Lập Trình</title>"
                '<meta name="description" content="Đào tạo Python và Tự động hóa AI thực chiến">'
                '<script type="application/ld+json">{"@type":"Course","name":"Python AI Pro","offers":{"price":"2490000","priceCurrency":"VND"}}</script>'
                "<script>var noisy_secret_js = 'DO_NOT_INCLUDE_JS';</script>"
                "</head><body>"
                '<nav><a href="/bang-gia">Bảng giá</a> | <a href="/chinh-sach">Chính sách</a> | <a href="/cart">Giỏ hàng</a></nav>'
                "<main><h1>Chào mừng đến Học Viện AI</h1><p>Học từ số 0 kèm 1-1 thực chiến cho người đi làm.</p></main>"
                "<footer>Bản quyền 2026</footer></body></html>"
            ),
            "/bang-gia": (
                "<!doctype html><html><head><title>Bảng Giá Khóa Học</title></head><body>"
                "<h2>Bảng học phí ưu đãi tháng 12</h2>"
                "<table><tr><th>Tên gói</th><th>Học phí</th><th>Quà tặng</th></tr>"
                "<tr><td>Combo Python &amp; AI</td><td>2.490.000đ</td><td>Tặng 10 Bot mẫu thực tế</td></tr></table>"
                "</body></html>"
            ),
            "/chinh-sach": (
                "<!doctype html><html><head><title>Chính Sách Bảo Lưu</title></head><body>"
                "<h2>Quyền lợi học viên</h2><ul><li>Bảo lưu miễn phí 6 tháng</li><li>Video Full HD xem trọn đời</li></ul>"
                "</body></html>"
            ),
            "/cart": "<html><body>Trang giỏ hàng không cần quét</body></html>",
        }
        gdoc_txt = (
            "Vai trò: Bạn là cố vấn tuyển sinh cao cấp của Học Viện Anh Lập Trình.\n\n"
            "CHƯƠNG 1: LỊCH KHAI GIẢNG MỚI\n"
            "Khóa K28 khai giảng tối Thứ Ba ngày 25/12 lúc 20h00 qua Zoom.\n"
        )

        class SiteHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_GET(self):
                if self.path == "/gdoc.txt":
                    raw = gdoc_txt.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                body = pages_html.get(self.path, "")
                if not body:
                    self.send_error(404)
                    return
                raw = body.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SiteHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            port = srv.server_address[1]
            site_url = f"http://127.0.0.1:{port}/"
            doc_url = f"http://127.0.0.1:{port}/gdoc.txt"

            res_crawl = crawl_website_knowledge(site_url, max_pages=5, allow_local=True)
            self.assertEqual(res_crawl["pages_crawled"], 3)
            md = res_crawl["markdown"]
            self.assertNotIn("DO_NOT_INCLUDE_JS", md)
            self.assertNotIn("Trang giỏ hàng không cần quét", md)
            self.assertIn("2.490.000đ", md)
            self.assertIn("Tặng 10 Bot mẫu thực tế", md)
            self.assertIn("Bảo lưu miễn phí 6 tháng", md)
            self.assertIn("Python AI Pro", md)

            # Verify CLI + OpenClaw plugin /fanpageweb and /fanpagedoc write straight into OpenClaw Workspace!
            ws_dir = self.root / "oc_ws_web"
            update_env_file(self.root / ".env", {"META_PAGE_ID": "page_web_999", "META_PAGE_NAME": "Page Web AI"})
            env_ws = {
                **os.environ,
                "EMTROLY_FANPAGE_WORKSPACE_DIR": str(ws_dir),
                "EMTROLY_ALLOW_LOCAL_WEB_CRAWL": "1",
                "PYTHONUTF8": "1",
            }
            node_bin = shutil.which("node") or shutil.which("node.exe")
            if node_bin:
                shutil.copytree(MODULE_DIR / "app", self.root / "app", dirs_exist_ok=True)
                plugin_mjs = (MODULE_DIR / "openclaw-plugin" / "index.mjs").resolve().as_posix()
                probe = (
                    f"import reg from 'file:///{plugin_mjs.lstrip('/')}';\n"
                    "const cmds = new Map();\n"
                    "const tools = new Map();\n"
                    "reg({ registerCommand(c) { cmds.set(c.name, c); }, registerTool(spec, meta) { tools.set(meta.name, spec); } });\n"
                    "if (!cmds.has('fanpagedoc') || !cmds.has('fanpageweb')) throw new Error('missing-shortcut-cmds');\n"
                    f"const cfg = {{ plugins: {{ entries: {{ 'fanpage-auto-reply': {{ config: {{ fanpageAppDir: {json.dumps(str(self.root))} }} }} }} }} }};\n"
                    f"const rWeb = await cmds.get('fanpage').handler({{ args: 'web {site_url}', config: cfg, isAuthorizedSender: true }});\n"
                    f"const rDoc = await cmds.get('fanpagedoc').handler({{ args: '{doc_url}', config: cfg, isAuthorizedSender: true }});\n"
                    "const nlTool = tools.get('fanpage_ai_manager').create({ config: cfg, isAuthorizedSender: true });\n"
                    f"const nlWeb = await nlTool.execute('w1', {{ action: 'crawl_website', website_url: '{site_url}', max_pages: 4 }});\n"
                    "console.log(JSON.stringify({ web: rWeb.text, doc: rDoc.text, nlPages: nlWeb.details.pages_crawled }));\n"
                )
                n_res = subprocess.run(
                    [node_bin, "--input-type=module", "-e", probe],
                    env=env_ws,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=25,
                )
                self.assertEqual(n_res.returncode, 0, n_res.stdout + n_res.stderr)
                out = json.loads(n_res.stdout.strip())
                self.assertIn("WEBSITE VÀO OPENCLAW WORKSPACE", out["web"])
                self.assertIn("GOOGLE DOCS VÀO OPENCLAW WORKSPACE", out["doc"])
                self.assertEqual(out["nlPages"], 3)
                target_ws = ws_dir / "fanpage-knowledge" / "page_web_999"
                self.assertTrue((target_ws / "web_127_0_0_1.md").is_file())

                # Also verify section-level RAG retrieval pulls subpage 3 policy cleanly
                rag_ctx = build_knowledge_context(target_ws, "Học viên bận việc có được bảo lưu không?")
                self.assertIn("Bảo lưu miễn phí 6 tháng", rag_ctx)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
