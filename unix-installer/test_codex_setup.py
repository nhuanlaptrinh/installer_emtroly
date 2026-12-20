"""Unit and integration tests for macOS & Linux Codex CLI priority setup and Auto-Heal."""

import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

import codex_setup
import runner
import service
import telegram
from test_settings import sample


class UnixCodexSetupTests(unittest.TestCase):
    def test_secret_scrubbing_removes_tokens_keys_and_gateway_secrets(self):
        tok = "123456789:ABCDEF_SECRET_TELEGRAM_TOKEN_XYZ123"
        key = "sk-proj-super-secret-router-key-99887766"
        custom = "custom-member-secret-key-abcdef"
        raw = f'Error with {tok}, key={key}, custom={custom}, and "token": "abcdef0123456789abcdef0123456789"'
        cleaned = codex_setup.scrub_secrets(raw, (tok, custom))
        self.assertNotIn(tok, cleaned)
        self.assertNotIn(key, cleaned)
        self.assertNotIn(custom, cleaned)
        self.assertNotIn("abcdef0123456789abcdef0123456789", cleaned)
        self.assertIn("[REDACTED_", cleaned)

    def test_write_codex_home_creates_isolated_config_and_auth(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            dot_codex = home / ".codex"
            dot_codex.mkdir(parents=True)
            (dot_codex / "config.toml").write_text(
                'model = "gpt-5"\n\n[projects."/tmp/demo"]\ntrust_level = "trusted"\n\n[mcp_servers.demo]\ncommand = "echo"\n',
                encoding="utf-8",
            )
            c_home = codex_setup.write_codex_home(home, "sk-test-123456", "gpt-6.2-sol", "https://codex.anhlaptrinh.vn/v1")
            self.assertTrue((c_home / "config.toml").is_file())
            self.assertTrue((c_home / "auth.json").is_file())
            cfg = (c_home / "config.toml").read_text(encoding="utf-8")
            self.assertIn('model = "gpt-6.2-sol"', cfg)
            self.assertIn('base_url = "https://codex.anhlaptrinh.vn/v1"', cfg)
            auth = json.loads((c_home / "auth.json").read_text(encoding="utf-8"))
            self.assertEqual(auth["OPENAI_API_KEY"], "sk-test-123456")

            default_cfg = (dot_codex / "config.toml").read_text(encoding="utf-8")
            self.assertIn('model_provider = "router"', default_cfg)
            self.assertIn('base_url = "https://codex.anhlaptrinh.vn/v1"', default_cfg)
            self.assertIn("model_context_window = 272000", default_cfg)
            self.assertIn("model_auto_compact_token_limit = 180000", default_cfg)
            self.assertIn("tool_output_token_limit = 10000", default_cfg)
            self.assertIn("project_doc_max_bytes = 65536", default_cfg)
            self.assertIn('[projects."/tmp/demo"]', default_cfg)
            self.assertIn("[mcp_servers.demo]", default_cfg)
            self.assertIn("model_auto_compact_token_limit = 180000", cfg)
            self.assertIn("tool_output_token_limit = 10000", cfg)
            self.assertIn("project_doc_max_bytes = 65536", cfg)
            self.assertTrue((c_home / "skills/cau-hinh-alt-codex/SKILL.md").is_file())
            self.assertTrue((dot_codex / "skills/cau-hinh-alt-codex/SKILL.md").is_file())
            self.assertTrue((home / ".agents/skills/cau-hinh-alt-codex/SKILL.md").is_file())
            default_auth = json.loads((dot_codex / "auth.json").read_text(encoding="utf-8"))
            self.assertEqual(default_auth["OPENAI_API_KEY"], "sk-test-123456")

    def test_auto_heal_step_repairs_transient_failure_and_logs_audit(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td).resolve()
            source = Path(__file__).resolve().parent.parent
            fake_bin_dir = home / "fake-bin"
            fake_bin_dir.mkdir()

            if os.name == "nt":
                fake_py = fake_bin_dir / "fake_codex.py"
                fake_py.write_text(
                    "import os, pathlib, sys\n"
                    "args = sys.argv[1:]\n"
                    "_ = sys.stdin.read()\n"
                    "assert 'OPENAI_API_KEY' not in os.environ\n"
                    "assert pathlib.Path(os.environ['CODEX_HOME'], 'auth.json').is_file()\n"
                    "pathlib.Path(os.environ['TEST_HEAL_MARKER']).write_text('fixed', encoding='utf-8')\n"
                    "if '-o' in args:\n"
                    "    pathlib.Path(args[args.index('-o') + 1]).write_text('Đã tự động sửa lỗi cấu hình Gateway.', encoding='utf-8')\n",
                    encoding="utf-8",
                )
                fake_codex = fake_bin_dir / "codex.cmd"
                fake_codex.write_text(f'@echo off\r\n"{sys.executable}" "{fake_py}" %*\r\n', encoding="ascii")
            else:
                fake_codex = fake_bin_dir / "codex"
                fake_codex.write_text(
                    f"#!{sys.executable}\n"
                    "import os, pathlib, sys\n"
                    "args = sys.argv[1:]\n"
                    "_ = sys.stdin.read()\n"
                    "assert 'OPENAI_API_KEY' not in os.environ\n"
                    "assert pathlib.Path(os.environ['CODEX_HOME'], 'auth.json').is_file()\n"
                    "pathlib.Path(os.environ['TEST_HEAL_MARKER']).write_text('fixed', encoding='utf-8')\n"
                    "if '-o' in args:\n"
                    "    pathlib.Path(args[args.index('-o') + 1]).write_text('Đã tự động sửa lỗi cấu hình Gateway.', encoding='utf-8')\n",
                    encoding="utf-8",
                )
                fake_codex.chmod(fake_codex.stat().st_mode | stat.S_IEXEC)

            marker = home / "repaired.marker"
            vals = sample()

            def flaky_step():
                if not marker.is_file():
                    raise RuntimeError("Gateway health check failed with " + vals["ai_api_key"])
                return "REPAIRED_OK"

            with patch.dict(os.environ, {"EMTROLY_AUTOHEAL_BIN": str(fake_codex), "TEST_HEAL_MARKER": str(marker)}):
                result = codex_setup.run_step_with_auto_heal(
                    "gateway-verify",
                    flaky_step,
                    values=vals,
                    home=home,
                    root_getter=lambda: None,
                    source=source,
                )
            self.assertEqual(result, "REPAIRED_OK")
            audit_file = codex_setup.data_root(home) / "logs/codex-autoheal.log"
            self.assertTrue(audit_file.is_file())
            audit_text = audit_file.read_text(encoding="utf-8")
            self.assertIn("stage=gateway-verify attempt=1 exit=0", audit_text)
            self.assertNotIn(vals["ai_api_key"], audit_text)

    def test_service_install_and_verify_supports_disable_zalo(self):
        def run(command, env, timeout, step):
            if "health" in command:
                return json.dumps({"ok": True, "plugins": {"loaded": []}})
            if "inspect" in command:
                raise AssertionError("inspect must not be called when enable_zalo=False")
            return "{}"

        with patch.object(service, "linux_user_service_available", return_value=True), \
                patch.object(service, "ensure_linux_linger", return_value=True), \
                patch.object(service, "_run", side_effect=run):
            health = service.install_and_verify("node", "cli", {}, 19789, enable_zalo=False)
        self.assertTrue(health["ok"])

    def test_telegram_fetch_ids_from_updates_extracts_owner_and_group(self):
        fake_me = {"is_bot": True, "username": "emtroly_test_bot"}
        fake_updates = [
            {"message": {"from": {"id": 6980864856, "is_bot": False}, "chat": {"id": 6980864856, "type": "private"}}},
            {"message": {"from": {"id": 6980864856, "is_bot": False}, "chat": {"id": -1001234567890, "type": "supergroup"}}},
        ]

        def fake_api(token, method, body=None):
            if method == "getMe":
                return fake_me
            if method == "getUpdates":
                return fake_updates
            raise AssertionError(method)

        with patch.object(telegram, "api", side_effect=fake_api):
            info = telegram.fetch_ids_from_updates("123456:" + "A" * 30)
        self.assertEqual(info["bot_username"], "@emtroly_test_bot")
        self.assertEqual(info["owner_id"], "6980864856")
        self.assertEqual(info["group_id"], "-1001234567890")

    def test_runner_runs_codex_cli_and_antigravity_before_openclaw(self):
        order = []
        with tempfile.TemporaryDirectory() as td:
            home = Path(td).resolve()
            root = home / ".openclaw-member-member01"

            def fake_codex_first(*args, **kwargs):
                order.append("codex-cli")
                return {"installed": True}

            def fake_editor(*args, **kwargs):
                order.append("antigravity-editor")
                return {"configured": True}

            def fake_init(*args, **kwargs):
                order.append("openclaw-init")
                root.mkdir()
                (root / "openclaw.json").write_text("{}", encoding="utf-8")
                return root

            with (
                patch.object(runner.os, "geteuid", return_value=1000, create=True),
                patch.object(runner.platform, "system", return_value="Darwin"),
                patch.object(runner.Path, "home", return_value=home),
                patch.object(runner.telegram, "verify_bot"),
                patch.object(runner.provider, "verify", return_value="gpt-6.2-sol"),
                patch.object(runner, "choose_port", return_value=19789),
                patch.object(runner.dependencies, "install_node", return_value=(home / "node", home / "npm")),
                patch.object(runner.codex_setup, "install_codex_cli_first", side_effect=fake_codex_first),
                patch.object(runner.codex_setup, "install_antigravity_and_extension", side_effect=fake_editor),
                patch.object(runner.python_runtime, "install", return_value=home / "bin/python3"),
                patch.object(runner.ffmpeg, "install", return_value=home / "bin/ffmpeg"),
                patch.object(runner.instance, "initialize", side_effect=fake_init),
                patch.object(runner.runtime, "install", return_value=(root / "cli.mjs", {"OPENCLAW_PROFILE": "member-member01"})),
                patch.object(runner.payload, "install"),
                patch.object(runner.zalo_setup, "configure"),
                patch.object(runner.service, "install_and_verify"),
                patch.object(runner.telegram, "ensure_menu"),
            ):
                source = Path(__file__).resolve().parent.parent
                with patch("importlib.util.module_from_spec") as mod_spec:
                    fake_mod = type("M", (), {"install": staticmethod(lambda *a, **k: {"command": "openclaw", "directory": str(home), "path_present": True, "shell_path": {"updated": True}})})()
                    mod_spec.return_value = fake_mod
                    with patch("importlib.util.spec_from_file_location") as spec_fn:
                        spec_fn.return_value.loader.exec_module = lambda m: None
                        res = runner.install(sample(), source)

        self.assertEqual(order, ["codex-cli", "antigravity-editor", "openclaw-init"])
        self.assertEqual(res["gateway_port"], 19789)

    def test_unix_codex_and_extension_skip_download_when_latest_and_upgrade_when_older(self):
        import http.server
        import threading
        from unittest.mock import MagicMock

        class MockMetaHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.endswith("/@openai/codex/latest"):
                    body = json.dumps({"version": "0.180.0"}).encode("utf-8")
                elif self.path.endswith("/openai/chatgpt/latest"):
                    body = json.dumps({"version": "26.51225.50957"}).encode("utf-8")
                elif "/api/update/" in self.path:
                    body = json.dumps(
                        {
                            "productVersion": "1.107.0",
                            "sha256hash": "67efd77fb1883f59c56b54394155fb0c8116d4cc57419214a6bb43a77675d0dd",
                            "url": f"http://127.0.0.1:{self.server.server_port}/antigravity/stable/2.11.0-999999999/darwin-arm/Antigravity%20IDE.zip",
                        }
                    ).encode("utf-8")
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockMetaHandler)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                home = Path(td).resolve()
                source = Path(__file__).resolve().parent.parent
                fake_node = home / "node"
                fake_npm = home / "npm"
                fake_ide = home / "antigravity-cli"
                for f in (fake_node, fake_npm, fake_ide):
                    f.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                    f.chmod(0o755)

                npm_bin = codex_setup.data_root(home) / "codex-cli/node_modules/.bin/codex"
                npm_pkg = codex_setup.data_root(home) / "codex-cli/node_modules/@openai/codex/package.json"
                npm_bin.parent.mkdir(parents=True, exist_ok=True)
                npm_pkg.parent.mkdir(parents=True, exist_ok=True)
                npm_bin.write_text("#!/bin/sh\necho codex-cli 0.180.0\n", encoding="utf-8")
                npm_bin.chmod(0o755)
                npm_pkg.write_text(json.dumps({"version": "0.180.0"}), encoding="utf-8")

                ext_dir = home / ".antigravity-ide/extensions/openai.chatgpt-26.51225.50957"
                (ext_dir / "bin/darwin-arm64").mkdir(parents=True, exist_ok=True)
                (ext_dir / "package.json").write_text(
                    json.dumps({"publisher": "openai", "name": "chatgpt", "version": "26.51225.50957"}),
                    encoding="utf-8",
                )

                env_patch = {
                    "XDG_CONFIG_HOME": str(home / ".config"),
                    "EMTROLY_ANTIGRAVITY_CLI": str(fake_ide),
                    "EMTROLY_CODEX_NPM_LATEST_URL": f"http://127.0.0.1:{port}/@openai/codex/latest",
                    "EMTROLY_CODEX_OPENVSX_URL": f"http://127.0.0.1:{port}/api/openai/chatgpt/latest",
                    "EMTROLY_ANTIGRAVITY_IDE_UPDATE_URL": f"http://127.0.0.1:{port}/api/update/darwin-arm64/stable/0000000000000000000000000000000000000000",
                }
                calls = []

                def fake_subproc(cmd, *args, **kwargs):
                    calls.append(list(cmd))
                    return MagicMock(returncode=0, stdout="", stderr="")

                ai_vals = {"ai_api_key": "sk-unix-latest-test", "model": "gpt-6.2-sol", "base_url": "https://codex.anhlaptrinh.vn/v1"}
                with patch.dict(os.environ, env_patch), \
                        patch.object(runner.os, "geteuid", return_value=1000, create=True), \
                        patch.object(runner.platform, "system", return_value="Darwin"), \
                        patch.object(codex_setup.platform, "system", return_value="Darwin"), \
                        patch.object(runner.Path, "home", return_value=home), \
                        patch.object(runner.provider, "verify", return_value="gpt-6.2-sol"), \
                        patch.object(runner.dependencies, "install_node", return_value=(fake_node, fake_npm)), \
                        patch.object(codex_setup.subprocess, "run", side_effect=fake_subproc):
                    # 1. Both codex-cli and codex-extension already latest -> zero npm install / --install-extension calls
                    res_skip = runner.install_components(
                        ["codex-cli", "antigravity-ide", "codex-extension"],
                        ai_vals,
                        source,
                        force_reinstall=True,
                    )
                    self.assertIn("codex-cli", res_skip["skipped"])
                    self.assertIn("codex-extension", res_skip["skipped"])
                    self.assertFalse(
                        any("@openai/codex" in " ".join(c) or "--install-extension" in c for c in calls),
                        f"Expected zero npm/@openai/codex or --install-extension calls when up to date, got: {calls}",
                    )

                    ide_target = codex_setup.fetch_latest_antigravity_ide_target(sys_name="Darwin", arch="arm64")
                    self.assertEqual(ide_target["version"], "2.11.0")
                    self.assertTrue(ide_target["remote_resolved"])

                    # 2. Downgrade codex-cli (0.169.0) & extension (26.51111.21308) -> triggers both installs cleanly even WITHOUT force_reinstall
                    npm_pkg.write_text(json.dumps({"version": "0.169.0"}), encoding="utf-8")
                    (ext_dir / "package.json").write_text(
                        json.dumps({"publisher": "openai", "name": "chatgpt", "version": "26.51111.21308"}),
                        encoding="utf-8",
                    )
                    res_upg = runner.install_components(
                        ["codex-cli", "codex-extension"],
                        ai_vals,
                        source,
                        force_reinstall=False,
                    )
                    self.assertFalse(res_upg["codex"]["skipped"])
                    self.assertFalse(res_upg["codex_extension"]["skipped"])
                    self.assertTrue(any("@openai/codex" in " ".join(c) for c in calls))
                    self.assertTrue(any("--install-extension" in c for c in calls))
                    for c in calls:
                        if "--install-extension" in c:
                            self.assertNotIn("--user-data-dir", c)
                            self.assertNotIn("--extensions-dir", c)
        finally:
            server.shutdown()
            server.server_close()

    def test_disposable_stack_polyfill_and_higher_version_preservation(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td).resolve()
            source = Path(__file__).resolve().parent.parent

            ext_dir = home / ".antigravity-ide/extensions/openai.chatgpt-26.1120.50957"
            (ext_dir / "out").mkdir(parents=True)
            (ext_dir / "package.json").write_text(
                json.dumps({"publisher": "openai", "name": "chatgpt", "version": "26.1120.50957"}),
                encoding="utf-8",
            )
            (ext_dir / "out/extension.js").write_text(
                'function demo(i,l,o,n,u){if(i&&l===o){using p=n(u)}}'
                'async function send(){const s=new DisposableStack();let d=false;s.defer(()=>{d=true});s.dispose();return d;}\n'
                'module.exports = { demo, send };\n',
                encoding="utf-8",
            )
            codex_setup.patch_codex_extension_compatibility(home)
            patched = (ext_dir / "out/extension.js").read_text(encoding="utf-8")
            self.assertIn("/*__emtroly_disposable_polyfill__*/", patched)
            self.assertNotIn("using p=n(u)", patched)

            oc_root = home / ".openclaw-member-member01"
            rt_higher = oc_root / "runtime/2027.1.0/node_modules/openclaw"
            rt_higher.mkdir(parents=True)
            (oc_root / "openclaw.json").write_text("{}", encoding="utf-8")
            (rt_higher / "package.json").write_text(json.dumps({"version": "2027.1.0"}), encoding="utf-8")
            ver_info = runner.get_openclaw_version_info(oc_root, source, home=home)
            self.assertTrue(ver_info["installed"])
            self.assertFalse(ver_info["needs_upgrade"])
            self.assertTrue(ver_info["up_to_date"])
            self.assertTrue(ver_info["is_higher"])
            upg_res = runner.upgrade_openclaw_runtime(oc_root, home, source)
            self.assertFalse(upg_res["upgraded"])
            self.assertTrue(upg_res["skipped"])
            self.assertTrue((rt_higher / "package.json").is_file())

            self.assertGreater(
                codex_setup.compare_codex_extension_versions("26.1225.50957", "26.51215.41732"),
                0,
            )


if __name__ == "__main__":
    unittest.main()
