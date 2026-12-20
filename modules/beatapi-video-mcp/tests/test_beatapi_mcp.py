from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[3]
INSTALLER = ROOT / "modules/beatapi-video-mcp/installer/install_beatapi_mcp.py"


def load_installer():
    spec = importlib.util.spec_from_file_location("beatapi_installer_test", INSTALLER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class BeatApiMcpTests(unittest.TestCase):
    def test_catalog_and_module_payload_are_registered(self):
        catalog = json.loads((ROOT / "profiles/apps-catalog.json").read_text(encoding="utf-8"))
        media_ids = [item["id"] for item in catalog["apps"] if item.get("category") == "media"]
        self.assertEqual(media_ids, ["beatapi-video-mcp"])
        app = next(item for item in catalog["apps"] if item["id"] == "beatapi-video-mcp")
        self.assertEqual(app["name"], "Muse Video AI")
        self.assertEqual(app["action_type"], "script")
        self.assertEqual(app["unix_script"], "modules/beatapi-video-mcp/installer/install_beatapi_mcp.py")
        self.assertTrue((ROOT / app["unix_script"]).is_file())
        self.assertTrue((ROOT / app["install_script"]).is_file())
        self.assertEqual(app["api_keys"][0]["env_key"], "BEATAPI_API_KEY")
        self.assertEqual(app["base_urls"][0]["env_key"], "BEATAPI_MCP_URL")

        module = json.loads((ROOT / "modules/beatapi-video-mcp/module.json").read_text(encoding="utf-8"))
        self.assertEqual(module["runtime"]["mcp_url"], "https://beatapi.io/mcp")
        self.assertEqual(module["runtime"]["default_capability"], "model:muse-video-2")
        self.assertEqual(module["telegram"]["account_id"], "trolymusevideo")
        self.assertEqual(module["telegram"]["agent_id"], "beatapi-video-creator")

        skill_map = json.loads((ROOT / "native/module-skills.json").read_text(encoding="utf-8"))
        self.assertEqual(skill_map["beatapi-video-mcp"], ["beatapi-video-mcp"])
        mod_skill = (ROOT / "modules/beatapi-video-mcp/skills/beatapi-video-mcp/SKILL.md").read_text(encoding="utf-8")
        nat_skill = (ROOT / "native/skills/beatapi-video-mcp/SKILL.md").read_text(encoding="utf-8")
        self.assertEqual(mod_skill, nat_skill)
        self.assertIn("muse-video-2", mod_skill)
        self.assertIn("https://api.beatapi.io", mod_skill)
        self.assertIn("POST /v1/videos/tasks", mod_skill)
        self.assertNotIn("capabilities_run", mod_skill)
        self.assertTrue((ROOT / "modules/beatapi-video-mcp/skills/beatapi-video-mcp/scripts/muse_video_client.py").is_file())
        self.assertTrue((ROOT / "native/skills/beatapi-video-mcp/scripts/muse_video_policy.py").is_file())

    def test_configure_mcp_with_api_key_uses_env_template_and_preserves_other_servers(self):
        installer = load_installer()
        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td) / "state"
            app_env = Path(td) / "app" / ".env"
            state_dir.mkdir(parents=True)
            (state_dir / ".env").write_text("EXISTING_VAR=keep-me\n", encoding="utf-8")
            config_path = state_dir / "openclaw.json"
            config_path.write_text(
                json.dumps(
                    {
                        "channels": {
                            "telegram": {
                                "accounts": {
                                    "trolymusevideo": {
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
            secret_key = "sk-beatapi-live-secret-998877"
            backup = installer.configure_mcp(
                config_path,
                "separate_bot",
                {"account_id": "trolymusevideo", "inherit_emtroly_ids": True, "group_ids": ["-1001"]},
                api_key=f"Bearer {secret_key}",
                app_env_path=app_env,
            )
            raw_json = config_path.read_text(encoding="utf-8")
            self.assertNotIn(secret_key, raw_json)
            doc = json.loads(raw_json)
            entry = doc["mcp"]["servers"]["beatapi"]
            self.assertTrue(entry["enabled"])
            self.assertEqual(entry["url"], "https://beatapi.io/mcp")
            self.assertEqual(entry["transport"], "streamable-http")
            self.assertEqual(entry["headers"]["Authorization"], "Bearer ${BEATAPI_API_KEY}")
            self.assertIn("existing", doc["mcp"]["servers"])

            state_env_map = installer.read_env_map(state_dir / ".env")
            self.assertEqual(state_env_map["EXISTING_VAR"], "keep-me")
            self.assertEqual(state_env_map["BEATAPI_API_KEY"], secret_key)
            app_env_map = installer.read_env_map(app_env)
            self.assertEqual(app_env_map["BEATAPI_API_KEY"], secret_key)

            account = doc["channels"]["telegram"]["accounts"]["trolymusevideo"]
            self.assertEqual(account["groups"], {})
            self.assertEqual(account["groupAllowFrom"], [])
            self.assertTrue(backup.is_file())

    def test_configure_mcp_without_api_key_disables_server_without_missing_env_reference(self):
        installer = load_installer()
        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td) / "state"
            app_env = Path(td) / "app" / ".env"
            state_dir.mkdir(parents=True)
            config_path = state_dir / "openclaw.json"
            config_path.write_text(json.dumps({"mcp": {"servers": {}}}), encoding="utf-8")

            backup = installer.configure_mcp(
                config_path,
                "separate_bot",
                {"account_id": "trolymusevideo"},
                api_key="",
                app_env_path=app_env,
            )
            doc = json.loads(config_path.read_text(encoding="utf-8"))
            entry = doc["mcp"]["servers"]["beatapi"]
            self.assertFalse(entry["enabled"])
            self.assertNotIn("headers", entry)
            marker = installer.write_state(state_dir, {"account_id": "trolymusevideo"}, backup, has_api_key=False)
            state_doc = json.loads(marker.read_text(encoding="utf-8"))
            self.assertEqual(state_doc["mcp"]["authorization"], "pending_api_key")
            self.assertFalse(state_doc["mcp"]["enabled"])

    def test_explicit_custom_group_is_preserved_when_not_inherited(self):
        installer = load_installer()
        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td) / "state"
            state_dir.mkdir(parents=True)
            config_path = state_dir / "openclaw.json"
            config_path.write_text(
                json.dumps(
                    {
                        "channels": {
                            "telegram": {
                                "accounts": {
                                    "trolymusevideo": {
                                        "groupPolicy": "allowlist",
                                        "groupAllowFrom": ["*"],
                                        "groups": {"-100999888": {"requireMention": False}},
                                    }
                                }
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            installer.configure_mcp(
                config_path,
                "separate_bot",
                {"account_id": "trolymusevideo", "inherit_emtroly_ids": False, "group_ids": ["-100999888"]},
                api_key="",
                app_env_path=Path(td) / "app" / ".env",
            )
            doc = json.loads(config_path.read_text(encoding="utf-8"))
            account = doc["channels"]["telegram"]["accounts"]["trolymusevideo"]
            self.assertIn("-100999888", account["groups"])

    def test_resolve_beatapi_credentials_ignores_codex_member_provider_secret(self):
        installer = load_installer()
        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td) / "state"
            state_dir.mkdir(parents=True)
            (state_dir / "member-provider.secret").write_text("sk-codex-emtroly-primary-key\n", encoding="utf-8")
            key, url = installer.resolve_beatapi_credentials(
                state_dir,
                raw_cfg={"api_key": "sk-codex-emtroly-primary-key"},
                app_env_path=Path(td) / "app" / ".env",
            )
            self.assertEqual(key, "")
            self.assertEqual(url, "https://beatapi.io/mcp")

    def test_copy_skill_includes_muse_helpers(self):
        installer = load_installer()
        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td) / "state"
            workspace = Path(td) / "workspace"
            installer.copy_skill(state_dir, workspace)
            for root in (state_dir / "workspace" / "skills", workspace / "skills"):
                skill = root / "beatapi-video-mcp"
                self.assertTrue((skill / "SKILL.md").is_file())
                self.assertTrue((skill / "scripts" / "muse_video_client.py").is_file())
                self.assertTrue((skill / "scripts" / "muse_video_policy.py").is_file())
                text = (skill / "SKILL.md").read_text(encoding="utf-8")
                self.assertIn("POST /v1/videos/tasks", text)
                self.assertNotIn("capabilities_run", text)

    def test_load_video_telegram_access_resolves_shared_helper(self):
        installer = load_installer()
        vta = installer.load_video_telegram_access()
        canonical, spec = vta.get_app_spec("beatapi")
        self.assertEqual(canonical, "beatapi-video-mcp")
        self.assertEqual(spec["account_id"], "trolymusevideo")

    def test_private_bot_requires_token_when_separate(self):
        installer = load_installer()
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(RuntimeError, "Bot Telegram riêng"):
                installer.require_private_bot({"mode": "separate_bot", "bot_token": ""}, Path(td))


if __name__ == "__main__":
    unittest.main()
