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
from app.config import AppConfig, ensure_initialized_env, parse_env_file, update_env_file  # noqa: E402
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

    def generate_reply(self, config, *, channel: str, customer_text: str, customer_name: str = "", post_context: str = "", recent_turns=None):
        self.calls.append({"channel": channel, "customer_text": customer_text, "post_context": post_context})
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

        # Clear dry-run record and run LIVE
        self.db.record_event(event_key="comment:cmt_1", channel="comment", status="x")  # reset via fresh id below
        graph.comments_by_post["post_1"].append(
            {"id": "cmt_2", "message": "Gọi cho anh số 0987654321 nhé", "from": {"id": "user_77", "name": "Minh"}, "created_time": created}
        )
        res_live = engine.process_poll_cycle(dry_run_override=False, now=now)
        self.assertEqual(res_live["comments_replied"], 1)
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
            inbound_text="Cho hỏi học phí Python",
            reply_text="Dạ học phí đang ưu đãi ạ",
            status="replied",
        )
        self.db.record_event(
            event_key="msg:r2",
            channel="inbox",
            user_hash="psid_bbb",
            inbound_text="Tư vấn khóa học Python",
            reply_text="",
            status="paused",
        )
        with mock.patch("app.reporter.discover_telegram_owners", return_value=("12345:FAKE_TOKEN_VALUE_1234567890", ["999"])):
            with mock.patch("app.reporter.send_telegram_text", return_value=1) as mocked_tg:
                res = generate_daily_report(self.cfg, self.db, report_date=today, send_telegram=True)
                self.assertTrue(res["sent_telegram"])
                self.assertTrue(mocked_tg.called)
        self.assertTrue(Path(res["markdown_path"]).is_file())
        csv_bytes = Path(res["csv_path"]).read_bytes()
        self.assertTrue(csv_bytes.startswith(b"\xef\xbb\xbf"))
        self.assertIn("psid_aaa", csv_bytes.decode("utf-8-sig"))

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
        self.assertIn("Đã lưu vào kho tri thức Fanpage", parsed["s2"])


if __name__ == "__main__":
    unittest.main()
