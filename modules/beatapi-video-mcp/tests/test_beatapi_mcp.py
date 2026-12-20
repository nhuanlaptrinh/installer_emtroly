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
        self.assertEqual(app["api_keys"][0]["env_key"], "TOKEN_CODEX_API_KEY")
        self.assertEqual(app["base_urls"][0]["env_key"], "TOKEN_CODEX_VIDEO_BASE_URL")
        self.assertNotIn("beatapi.io", json.dumps(app))

        module = json.loads((ROOT / "modules/beatapi-video-mcp/module.json").read_text(encoding="utf-8"))
        self.assertEqual(module["runtime"]["api_base"], "https://codex.anhlaptrinh.vn/v1")
        self.assertEqual(module["runtime"]["api_key_env"], "TOKEN_CODEX_API_KEY")
        self.assertEqual(module["runtime"]["default_capability"], "model:muse-video-2")
        self.assertEqual(module["telegram"]["account_id"], "trolymusevideo")
        self.assertEqual(module["telegram"]["agent_id"], "beatapi-video-creator")
        self.assertNotIn("mcp_url", module["runtime"])

        skill_map = json.loads((ROOT / "native/module-skills.json").read_text(encoding="utf-8"))
        self.assertEqual(skill_map["beatapi-video-mcp"], [])
        packs = json.loads((ROOT / "profiles/customer-skill-packs.json").read_text(encoding="utf-8"))
        video_pack = next(item for item in packs["packs"] if item["id"] == "skill-pack-video-media")
        self.assertNotIn("beatapi-video-mcp", video_pack["skills"])
        agents = (ROOT / "modules/beatapi-video-mcp/AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("https://codex.anhlaptrinh.vn/v1", agents)
        self.assertIn("POST /videos/tasks", agents)
        self.assertIn("TOKEN_CODEX_API_KEY", agents)
        self.assertNotIn("skills/beatapi-video-mcp", agents)
        self.assertTrue((ROOT / "modules/beatapi-video-mcp/scripts/muse_video_client.py").is_file())
        self.assertTrue((ROOT / "modules/beatapi-video-mcp/scripts/muse_video_policy.py").is_file())
        self.assertFalse((ROOT / "modules/beatapi-video-mcp/skills/beatapi-video-mcp/SKILL.md").is_file())
        self.assertFalse((ROOT / "native/skills/beatapi-video-mcp/SKILL.md").is_file())

    def test_configure_mcp_stores_codex_key_and_removes_legacy_beatapi_server(self):
        installer = load_installer()
        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td) / "state"
            app_env = Path(td) / "app" / ".env"
            state_dir.mkdir(parents=True)
            (state_dir / ".env").write_text("EXISTING_VAR=keep-me\nBEATAPI_API_KEY=old-beat-key\n", encoding="utf-8")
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
                        "mcp": {
                            "servers": {
                                "existing": {"url": "https://example.test/mcp"},
                                "beatapi": {"url": "https://beatapi.io/mcp", "enabled": True},
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            secret_key = "sk-codex-live-secret-998877"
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
            self.assertNotIn("beatapi", doc["mcp"]["servers"])
            self.assertIn("existing", doc["mcp"]["servers"])

            state_env_map = installer.read_env_map(state_dir / ".env")
            self.assertEqual(state_env_map["EXISTING_VAR"], "keep-me")
            self.assertEqual(state_env_map["TOKEN_CODEX_API_KEY"], secret_key)
            self.assertNotIn("BEATAPI_API_KEY", state_env_map)
            app_env_map = installer.read_env_map(app_env)
            self.assertEqual(app_env_map["TOKEN_CODEX_API_KEY"], secret_key)

            account = doc["channels"]["telegram"]["accounts"]["trolymusevideo"]
            self.assertEqual(account["groups"], {})
            self.assertEqual(account["groupAllowFrom"], [])
            self.assertTrue(backup.is_file())

    def test_configure_mcp_without_api_key_leaves_other_servers_and_marks_pending(self):
        installer = load_installer()
        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td) / "state"
            app_env = Path(td) / "app" / ".env"
            state_dir.mkdir(parents=True)
            config_path = state_dir / "openclaw.json"
            config_path.write_text(json.dumps({"mcp": {"servers": {"beatapi": {"enabled": True}}}}), encoding="utf-8")

            backup = installer.configure_mcp(
                config_path,
                "separate_bot",
                {"account_id": "trolymusevideo"},
                api_key="",
                app_env_path=app_env,
            )
            doc = json.loads(config_path.read_text(encoding="utf-8"))
            self.assertNotIn("beatapi", doc.get("mcp", {}).get("servers", {}))
            marker = installer.write_state(state_dir, {"account_id": "trolymusevideo"}, backup, has_api_key=False)
            state_doc = json.loads(marker.read_text(encoding="utf-8"))
            self.assertEqual(state_doc["api"]["authorization"], "pending_api_key")
            self.assertFalse(state_doc["api"]["enabled"])
            self.assertEqual(state_doc["api"]["base_url"], "https://codex.anhlaptrinh.vn/v1")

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

    def test_resolve_credentials_reuses_activated_codex_member_secret(self):
        installer = load_installer()
        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td) / "state"
            state_dir.mkdir(parents=True)
            (state_dir / "member-provider.secret").write_text("sk-codex-emtroly-primary-key\n", encoding="utf-8")
            key, url = installer.resolve_beatapi_credentials(
                state_dir,
                raw_cfg={},
                app_env_path=Path(td) / "app" / ".env",
            )
            self.assertEqual(key, "sk-codex-emtroly-primary-key")
            self.assertEqual(url, "https://codex.anhlaptrinh.vn/v1")

    def test_install_runtime_copies_helpers_and_removes_legacy_skill(self):
        installer = load_installer()
        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td) / "state"
            workspace = Path(td) / "workspace"
            leftover = state_dir / "workspace" / "skills" / "beatapi-video-mcp"
            leftover.mkdir(parents=True)
            (leftover / "SKILL.md").write_text("# old skill\n", encoding="utf-8")
            installer.install_runtime(state_dir, workspace)
            for root in (state_dir / "workspace-beatapi-video", state_dir / "workspace", workspace):
                self.assertTrue((root / "scripts" / "muse_video_client.py").is_file())
                self.assertTrue((root / "scripts" / "muse_video_policy.py").is_file())
                agents = (root / "AGENTS.md").read_text(encoding="utf-8")
                self.assertIn("https://codex.anhlaptrinh.vn/v1", agents)
                self.assertIn("scripts/muse_video_client.py", agents)
                self.assertFalse((root / "skills" / "beatapi-video-mcp").exists())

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
