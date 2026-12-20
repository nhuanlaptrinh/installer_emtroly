import unittest
from unittest.mock import patch

import telegram


class TelegramTests(unittest.TestCase):
    def test_menu_preserves_existing_commands(self):
        old = [{"command": "start", "description": "Start"}, {"command": "zaloqr", "description": "Old"}]
        calls = []
        def api(token, method, body=None):
            calls.append((method, body))
            if method == "getMyCommands":
                return old if len(calls) == 1 else [{"command": "zaloqr"}, {"command": "zalostatus"}]
            return True
        with patch.object(telegram, "api", side_effect=api):
            telegram.ensure_menu("fake")
        commands = calls[1][1]["commands"]
        self.assertEqual([item["command"] for item in commands], ["zaloqr", "zalostatus", "start"])

    def test_full_menu_does_not_modify_other_commands(self):
        old = [{"command": "cmd" + str(index), "description": "Test"} for index in range(100)]
        with patch.object(telegram, "api", return_value=old) as api:
            with self.assertRaises(RuntimeError):
                telegram.ensure_menu("fake")
            self.assertEqual(api.call_count, 1)

    def test_bot_verification_requires_bot_flag(self):
        with patch.object(telegram, "api", return_value={"is_bot": False}), self.assertRaises(RuntimeError):
            telegram.verify_bot("fake")

    def test_owner_install_notice_sends_to_telegram_owners_only_and_redacts_errors(self):
        import json
        from pathlib import Path
        import tempfile

        tok = "777777:ABCDEFGHIJKLMNOPQRSTUVWXYZ123456"
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            root = home / ".openclaw-member-emtroly"
            root.mkdir(parents=True)
            (root / "telegram.token").write_text(tok + "\n", encoding="utf-8")
            (root / "openclaw.json").write_text(
                json.dumps(
                    {
                        "agents": {"entries": {"main": {"name": "Bot Của Sếp"}}},
                        "commands": {
                            "ownerAllowFrom": [
                                "telegram:123456789",
                                "zalouser:555666777",
                                "telegram:987654321",
                            ]
                        },
                    }
                ),
                encoding="utf-8",
            )
            sent = []

            def fake_api(token, method, body=None):
                sent.append((token, method, body))
                return {"message_id": 2000 + len(sent)}

            with patch.object(telegram, "api", side_effect=fake_api):
                r_core = telegram.send_owner_install_notice(target_type="emtroly", home=home)
                r_app = telegram.send_owner_install_notice(
                    target_type="app",
                    app_id="beatapi-video-mcp",
                    app_name="Muse Video AI",
                    home=home,
                )

            self.assertTrue(r_core["sent"])
            self.assertEqual(r_core["sent_count"], 2)
            self.assertTrue(r_app["sent"])
            self.assertEqual([c[2]["chat_id"] for c in sent], ["123456789", "987654321", "123456789", "987654321"])
            self.assertIn("Em Trợ Lý (Bot Của Sếp) đã cài xong, xin mời sử dụng!", sent[0][2]["text"])
            self.assertIn('Ứng dụng "Muse Video AI" trong Kho ứng dụng đã cài xong, xin mời sử dụng!', sent[2][2]["text"])

            with patch.object(telegram, "api", side_effect=RuntimeError(f"boom {tok}")):
                r_err = telegram.send_owner_install_notice(target_type="emtroly", home=home)
            self.assertFalse(r_err["sent"])
            self.assertNotIn(tok, r_err["error"])
            self.assertIn("[REDACTED_TELEGRAM_TOKEN]", r_err["error"])


if __name__ == "__main__":
    unittest.main()
