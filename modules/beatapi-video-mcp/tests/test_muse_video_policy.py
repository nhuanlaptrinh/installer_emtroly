#!/usr/bin/env python3
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "modules/beatapi-video-mcp/skills/beatapi-video-mcp/scripts"
sys.path.insert(0, str(SCRIPTS))

import muse_video_client as client  # noqa: E402
import muse_video_policy as policy  # noqa: E402


class MuseVideoPolicyTests(unittest.TestCase):
    def test_default_payload_is_muse_15s_vertical_720p(self):
        built = policy.build_create_payload("canh nha mau")
        self.assertTrue(built["ok"])
        payload = built["payload"]
        self.assertEqual(payload["model"], "muse-video-2")
        self.assertEqual(payload["aspect_ratio"], "9:16")
        self.assertEqual(payload["resolution"], "720p")
        self.assertEqual(payload["duration"], 15)
        self.assertTrue(payload["generate_audio"])

    def test_user_duration_is_kept_and_out_of_range_is_blocked(self):
        self.assertEqual(policy.resolve_duration(8)["duration"], 8)
        blocked = policy.resolve_duration(3)
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["status"], "BLOCKED")

    def test_voice_match_only_when_requested(self):
        blocked = policy.resolve_duration(None, match_voice_length=True)
        self.assertFalse(blocked["ok"])
        matched = policy.resolve_duration(None, match_voice_length=True, voice_seconds=12)
        self.assertEqual(matched["duration"], 12)

    def test_publish_phrases_and_non_commands(self):
        both = policy.classify_publish_command("đăng luôn video", chat_type="group")
        self.assertTrue(both["publish"])
        self.assertEqual(both["channels"], ["facebook", "youtube"])
        fb_only = policy.classify_publish_command("đăng video lên Facebook", chat_type="group")
        self.assertEqual(fb_only["channels"], ["facebook"])
        self.assertFalse(policy.classify_publish_command("đăng", chat_type="group")["publish"])
        self.assertFalse(policy.classify_publish_command("đăng không?", chat_type="group")["publish"])
        self.assertFalse(policy.classify_publish_command("không đăng", chat_type="group")["publish"])
        private = policy.classify_publish_command("đăng video", chat_type="private", replied_to_mp4=False)
        self.assertFalse(private["publish"])
        private_ok = policy.classify_publish_command("đăng video", chat_type="private", replied_to_mp4=True)
        self.assertTrue(private_ok["publish"])
        screenshot = policy.classify_publish_command(
            "đăng video", chat_type="private", replied_to_mp4=False, has_group_screenshot=True
        )
        self.assertEqual(screenshot["reason"], "private-screenshot-not-enough")

    def test_retry_and_schedule_rules(self):
        network = policy.decide_render_retry(attempt=1, muse_failed=True, retryable=True, error_kind="network")
        self.assertFalse(network["retry"])
        self.assertFalse(network["create_new"])
        retry = policy.decide_render_retry(attempt=1, muse_failed=True, retryable=True, error_kind="render")
        self.assertTrue(retry["retry"])
        self.assertTrue(retry["keep_same_params"])
        exhausted = policy.decide_render_retry(attempt=4, muse_failed=True, retryable=True, error_kind="render")
        self.assertFalse(exhausted["retry"])
        existing = policy.decide_existing_task("task_123")
        self.assertEqual(existing["continue_task_id"], "task_123")
        self.assertFalse(existing["create_new"])
        stale = policy.decide_schedule_job(task_id="", age_seconds=1201)
        self.assertTrue(stale["close"])
        self.assertFalse(stale["remind"])
        live = policy.decide_schedule_job(task_id="task_123", age_seconds=30)
        self.assertFalse(live["auto_approve_cost"])
        self.assertFalse(live["auto_publish"])

    def test_sheet_row_defaults_and_reread_gate(self):
        row = policy.build_sheet_row(
            filename="muse.mp4",
            task_id="task_123",
            sha256="abc",
            duration_seconds=15,
            size_bytes=20480,
            title="Can ho mau",
            caption="Caption da duyet",
            content_id="cid-1",
        )
        self.assertEqual(row["facebook"], "PA")
        self.assertEqual(row["youtube"], "PA")
        self.assertFalse(row["publish"])
        self.assertEqual(row["tab"], "aid_video")
        bad = policy.verify_sheet_write(row, row, None)
        self.assertFalse(bad["saved"])
        good = policy.verify_sheet_write(row, dict(row), 7)
        self.assertTrue(good["saved"])
        self.assertEqual(good["row_number"], 7)

    def test_publish_success_requires_real_urls(self):
        missing = policy.publish_success_report({"facebook": "", "youtube": "https://youtu.be/abc"})
        self.assertFalse(missing["published"])
        self.assertTrue(missing["reconcile"])
        ok = policy.publish_success_report(
            {"facebook": "https://facebook.com/watch/1", "youtube": "https://youtu.be/abc"}
        )
        self.assertTrue(ok["published"])

    def test_client_reads_key_only_from_env_and_redacts(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("BEATAPI_API_KEY", None)
            with self.assertRaises(client.MuseVideoError):
                client.read_api_key()
        redacted = policy.redact_secrets("Authorization Bearer secret-token-xyz BEATAPI_API_KEY=abc123")
        self.assertNotIn("secret-token-xyz", redacted)
        self.assertNotIn("abc123", redacted)

    def test_skill_copies_stay_identical_and_contain_operating_rules(self):
        module_skill = (ROOT / "modules/beatapi-video-mcp/skills/beatapi-video-mcp/SKILL.md").read_text(encoding="utf-8")
        native_skill = (ROOT / "native/skills/beatapi-video-mcp/SKILL.md").read_text(encoding="utf-8")
        self.assertEqual(module_skill, native_skill)
        for needle in (
            "https://api.beatapi.io",
            "POST /v1/videos/tasks",
            "muse-video-2",
            "9:16",
            "720p",
            "15",
            "BEATAPI_API_KEY",
            "BLOCKED",
            "Phòng Ban AI - Duyệt Video",
            "aid_video",
            "đăng luôn video",
            "Restart Gateway",
        ):
            self.assertIn(needle, module_skill)
        self.assertNotIn("grok-imagine-video", module_skill)
        self.assertNotIn("capabilities_run", module_skill)
        for rel in ("scripts/muse_video_policy.py", "scripts/muse_video_client.py"):
            module_file = (ROOT / "modules/beatapi-video-mcp/skills/beatapi-video-mcp" / rel).read_text(encoding="utf-8")
            native_file = (ROOT / "native/skills/beatapi-video-mcp" / rel).read_text(encoding="utf-8")
            self.assertEqual(module_file, native_file)

    def test_network_errors_are_not_retryable_creates(self):
        self.assertFalse(client._parse_error_retryable('{"error":{"code":"internal_error","retryable":false}}'))
        self.assertTrue(client._parse_error_retryable('{"error":{"code":"processing_failed","retryable":true}}'))
        media = client.media_url_from_task(
            {"output": {"media": [{"type": "video", "url": "https://media.beatapi.io/outputs/task/0.mp4"}]}}
        )
        self.assertEqual(media, "https://media.beatapi.io/outputs/task/0.mp4")

    def test_helper_cli_blocks_without_api_key(self):
        env = os.environ.copy()
        env.pop("BEATAPI_API_KEY", None)
        import subprocess

        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / "muse_video_client.py"), "status", "--task-id", "task_123"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            check=False,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("BLOCKED", proc.stdout)
        self.assertNotIn("Bearer", proc.stdout)

    def test_download_rejects_non_mp4(self):
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "out.mp4"
            with patch.object(client, "urlopen") as mocked:
                mocked.return_value.__enter__.return_value.read.return_value = b"not-a-video"
                with self.assertRaises(client.MuseVideoError):
                    client.download_mp4("https://example.com/x.mp4", dest)


if __name__ == "__main__":
    unittest.main()
