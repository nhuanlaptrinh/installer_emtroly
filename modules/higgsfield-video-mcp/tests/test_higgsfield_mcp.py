from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[3]
INSTALLER = ROOT / "modules/higgsfield-video-mcp/installer/install_higgsfield_mcp.py"


def load_installer():
    spec = importlib.util.spec_from_file_location("higgsfield_installer_test", INSTALLER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class HiggsfieldMcpTests(unittest.TestCase):
    def test_catalog_and_module_payload_are_registered(self):
        catalog = json.loads((ROOT / "profiles/apps-catalog.json").read_text(encoding="utf-8"))
        app = next(item for item in catalog["apps"] if item["id"] == "higgsfield-video-mcp")
        self.assertEqual(app["action_type"], "script")
        self.assertEqual(app["unix_script"], "modules/higgsfield-video-mcp/installer/install_higgsfield_mcp.py")
        self.assertTrue((ROOT / app["unix_script"]).is_file())
        self.assertTrue((ROOT / app["install_script"]).is_file())

        module = json.loads((ROOT / "modules/higgsfield-video-mcp/module.json").read_text(encoding="utf-8"))
        self.assertEqual(module["runtime"]["mcp_url"], "https://mcp.higgsfield.ai/mcp")
        skill_map = json.loads((ROOT / "native/module-skills.json").read_text(encoding="utf-8"))
        self.assertEqual(skill_map["higgsfield-video-mcp"], ["higgsfield-video-mcp"])
        self.assertTrue((ROOT / "native/skills/higgsfield-video-mcp/SKILL.md").is_file())

    def test_configure_mcp_preserves_unrelated_servers_and_sets_oauth(self):
        installer = load_installer()
        with tempfile.TemporaryDirectory() as td:
            config_path = Path(td) / "openclaw.json"
            config_path.write_text(
                json.dumps(
                    {
                        "channels": {
                            "telegram": {
                                "accounts": {
                                    "trolyhiggsfield": {
                                        "groupPolicy": "allowlist",
                                        "groups": {"-1001": {"requireMention": False}},
                                    }
                                }
                            }
                        },
                        "mcp": {"servers": {"existing": {"url": "https://example.test/mcp"}}},
                    }
                ),
                encoding="utf-8",
            )
            backup = installer.configure_mcp(
                config_path,
                "separate_bot",
                {"account_id": "trolyhiggsfield"},
            )
            doc = json.loads(config_path.read_text(encoding="utf-8"))
            entry = doc["mcp"]["servers"]["higgsfield"]
            self.assertEqual(entry["url"], "https://mcp.higgsfield.ai/mcp")
            self.assertEqual(entry["transport"], "streamable-http")
            self.assertEqual(entry["auth"], "oauth")
            self.assertEqual(entry["oauth"]["identity"], "shared")
            self.assertIn("existing", doc["mcp"]["servers"])
            account = doc["channels"]["telegram"]["accounts"]["trolyhiggsfield"]
            self.assertEqual(account["groups"], {})
            self.assertEqual(account["groupAllowFrom"], [])
            self.assertTrue(backup.is_file())

    def test_private_bot_requires_token_when_separate(self):
        installer = load_installer()
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(RuntimeError, "Bot Telegram riêng"):
                installer.require_private_bot({"mode": "separate_bot", "bot_token": ""}, Path(td))


if __name__ == "__main__":
    unittest.main()
