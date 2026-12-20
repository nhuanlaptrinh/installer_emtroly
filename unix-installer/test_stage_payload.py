from pathlib import Path
import tempfile
import unittest

import stage_payload


class StagingTests(unittest.TestCase):
    def test_only_current_tracked_payload_and_explicit_cli_are_staged(self):
        source = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary).resolve() / "payload"
            self.assertGreater(stage_payload.stage(source, destination), 100)
            self.assertTrue((destination / "native/install_unix_cli.py").is_file())
            self.assertTrue((destination / "native/user-gateway.cjs").is_file())
            self.assertTrue((destination / "native/user_gateway_unix.py").is_file())
            self.assertTrue((destination / "native/skills/telegram-zalo-owner-login/SKILL.md").is_file())
            self.assertTrue((destination / "native/skills/fanpage-auto-reply-windows/SKILL.md").is_file())
            self.assertTrue((destination / "modules/beatapi-video-mcp/module.json").is_file())
            self.assertTrue((destination / "modules/beatapi-video-mcp/scripts/muse_video_client.py").is_file())
            self.assertTrue((destination / "modules/beatapi-video-mcp/AGENTS.md").is_file())
            self.assertFalse((destination / "native/skills/beatapi-video-mcp").exists())
            self.assertTrue((destination / "modules/video_telegram_access.py").is_file())
            self.assertFalse((destination / "modules/video-factory-member").exists())
            self.assertFalse((destination / "modules/mc-video").exists())
            self.assertFalse((destination / "modules/openmontage-video").exists())
            self.assertFalse((destination / "modules/blender-video").exists())
            self.assertFalse((destination / "modules/higgsfield-video-mcp").exists())
            self.assertFalse((destination / "native/skills/finance-nhuan-nhi-report-bot").exists())
            self.assertFalse((destination / "native/skills/quan-ly-tai-khoan-cong-nghe").exists())
            self.assertFalse((destination / "native/skills/messenger-bstuannk-fanpage").exists())
            self.assertEqual(list(destination.rglob("*.bak-*")), [])
            with self.assertRaises(ValueError):
                stage_payload.stage(source, destination)


if __name__ == "__main__":
    unittest.main()
