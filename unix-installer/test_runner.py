import socket
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import runner
from test_settings import sample


class RunnerTests(unittest.TestCase):
    def test_choose_port_rejects_occupied_explicit_port(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            with self.assertRaises(RuntimeError):
                runner.choose_port(port)

    def test_validation_happens_before_network_or_changes(self):
        data = sample()
        data["accept_full_access"] = False
        with patch.object(runner.telegram, "verify_bot") as remote, self.assertRaises(ValueError):
            runner.install(data, ".")
        remote.assert_not_called()

    def test_root_user_is_rejected(self):
        with patch.object(runner.os, "geteuid", return_value=0), self.assertRaises(RuntimeError):
            runner.install(sample(), ".")

    def test_failure_after_gateway_attempt_reports_possible_partial_install(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary).resolve()
            root = home / ".openclaw-member-member01"
            def create_instance(*args):
                root.mkdir()
                return root
            with patch.object(runner.os, "geteuid", return_value=1000), \
                    patch.object(runner.platform, "system", return_value="Linux"), \
                    patch.object(runner.service, "linux_user_service_available", return_value=True), \
                    patch.object(runner.service, "ensure_linux_linger", return_value=True), \
                    patch.object(runner.Path, "home", return_value=home), \
                    patch.object(runner.telegram, "verify_bot"), \
                    patch.object(runner.provider, "verify", return_value="gpt-6.2-sol"), \
                    patch.object(runner, "choose_port", return_value=19789), \
                    patch.object(runner.dependencies, "install_node", return_value=(home / "node", home / "npm")), \
                    patch.object(runner.python_runtime, "install", return_value=home / "python3"), \
                    patch.object(runner.ffmpeg, "install", return_value=home / "ffmpeg"), \
                    patch.object(runner.instance, "initialize", side_effect=create_instance), \
                    patch.object(runner.runtime, "install", return_value=(home / "cli", {})), \
                    patch.object(runner.payload, "install"), \
                    patch.object(runner.zalo_setup, "configure"), \
                    patch.object(runner.service, "install_and_verify", side_effect=RuntimeError("health check failed")):
                with self.assertRaises(RuntimeError) as error:
                    runner.install(sample(), ".")
            self.assertIn("Gateway có thể đã chạy", str(error.exception))
            self.assertIn(str(root), str(error.exception))

    def test_unknown_existing_version_is_not_treated_as_up_to_date(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve() / ".openclaw-member-member01"
            root.mkdir()
            (root / "openclaw.json").write_text("{}", encoding="utf-8")
            info = runner.get_openclaw_version_info(root)
            self.assertTrue(info["installed"])
            self.assertFalse(info["up_to_date"])
            self.assertEqual(info["installed_version"], "")

    def test_missing_systemd_continues_with_user_process_gateway(self):
        with patch.object(runner.os, "geteuid", return_value=1000), \
                patch.object(runner.platform, "system", return_value="Linux"), \
                patch.object(runner.service, "linux_user_service_available", return_value=False), \
                patch.object(runner, "check_disk_space"), \
                patch.object(runner.telegram, "verify_bot") as remote, \
                patch.object(runner.provider, "verify", side_effect=RuntimeError("stop-after-preflight")):
            with self.assertRaisesRegex(RuntimeError, "stop-after-preflight"):
                runner.install(sample(), ".")
            remote.assert_called_once()

    def test_upgrade_openclaw_runtime_updates_skills_zalo_and_service(self):
        import json
        import shutil
        import sys

        repo_root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            home = base / "home"
            home.mkdir()
            root = home / ".openclaw-member-emtroly"
            root.mkdir()
            (root / "openclaw.json").write_text(
                json.dumps({"gateway": {"port": 19789}, "channels": {"telegram": {"defaultAccount": "emtroly"}}, "plugins": {"entries": {"zalouser": {"enabled": True}}}}),
                encoding="utf-8",
            )
            old_rt = root / "runtime/2026.11.4/node_modules/openclaw"
            old_rt.mkdir(parents=True)
            (old_rt / "package.json").write_text(json.dumps({"name": "openclaw", "version": "2026.11.4"}), encoding="utf-8")
            (old_rt / "openclaw.mjs").write_text("// old\n", encoding="utf-8")

            qr_skill = root / "workspace/skills/telegram-zalo-owner-login/scripts"
            qr_skill.mkdir(parents=True)
            (root / "workspace/skills/telegram-zalo-owner-login/SKILL.md").write_text("# skill\n", encoding="utf-8")
            (qr_skill / "deploy-native.py").write_text("print('ensure ok')\n", encoding="utf-8")

            src = base / "payload"
            (src / "modules").mkdir(parents=True)
            (src / "profiles").mkdir(parents=True)
            (src / "native/skills").mkdir(parents=True)
            (src / "zalo").mkdir(parents=True)
            (src / "zalo/install-windows-reply-mention.py").write_text("print('mention ok')\n", encoding="utf-8")
            (src / "MANIFEST.txt").write_text("product=installer_emtroly\ninstaller_version=2026.12.01.1\nopenclaw=2026.12.12\n", encoding="utf-8")
            cli_log = base / "unix_cli_calls.json"
            (src / "native/install_unix_cli.py").write_text(
                "import json\nfrom pathlib import Path\n"
                f"LOG_PATH = Path({json.dumps(str(cli_log))})\n"
                "def install(*args, **kwargs):\n"
                "    LOG_PATH.write_text(json.dumps({'args': [str(a) for a in args], 'replace_own': kwargs.get('replace_own')}), encoding='utf-8')\n"
                "    return {'command': 'openclaw'}\n",
                encoding="utf-8",
            )

            fake_node = home / "bin/node"
            fake_node.parent.mkdir(parents=True)
            fake_node.write_text("#!/bin/sh\n", encoding="utf-8")
            fake_npm = home / "bin/npm"
            fake_npm.write_text("#!/bin/sh\n", encoding="utf-8")
            fake_py = home / "bin/python3"
            fake_py.write_text("#!/bin/sh\n", encoding="utf-8")
            fake_ff = home / "bin/ffmpeg"
            fake_ff.write_text("#!/bin/sh\n", encoding="utf-8")

            new_entry = root / "runtime/2026.12.12/node_modules/openclaw/openclaw.mjs"

            def fake_runtime_install(rt_root, rt_home, rt_node, rt_npm, extra_bins=()):
                new_entry.parent.mkdir(parents=True, exist_ok=True)
                (new_entry.parent / "package.json").write_text(json.dumps({"name": "openclaw", "version": "2026.12.12"}), encoding="utf-8")
                new_entry.write_text("// new\n", encoding="utf-8")
                return new_entry, {
                    "HOME": str(rt_home),
                    "OPENCLAW_STATE_DIR": str(rt_root),
                    "OPENCLAW_CONFIG_PATH": str(rt_root / "openclaw.json"),
                    "OPENCLAW_WORKSPACE_DIR": str(rt_root / "workspace"),
                    "OPENCLAW_PROFILE": "member-emtroly",
                    "PATH": str(rt_node.parent),
                }

            cli_calls = []
            info_calls = {"n": 0}

            def fake_run(cmd, env, timeout, step):
                cli_calls.append([str(c) for c in cmd])
                if "plugins" in cmd and "info" in cmd:
                    info_calls["n"] += 1
                    ver = "2026.11.4" if info_calls["n"] == 1 else "2026.12.12"
                    return json.dumps({"plugin": {"version": ver, "enabled": True, "source": str(home / "zalouser")}})
                return ""

            with patch.object(runner.dependencies, "install_node", return_value=(fake_node, fake_npm)), \
                    patch.object(runner.python_runtime, "install", return_value=fake_py), \
                    patch.object(runner.ffmpeg, "install", return_value=fake_ff), \
                    patch.object(runner.runtime, "install", side_effect=fake_runtime_install), \
                    patch.object(runner.runtime, "_run", side_effect=fake_run), \
                    patch.object(runner.payload, "refresh") as mock_refresh, \
                    patch.object(runner.service, "install_and_verify") as mock_srv, \
                    patch("subprocess.run") as mock_subproc:
                res = runner.upgrade_openclaw_runtime(root, home, src)

            self.assertTrue(res["upgraded"])
            self.assertEqual(res["target_version"], "2026.12.12")
            self.assertTrue(any((root / "backups").glob("upgrade-*/openclaw.json")))
            mock_refresh.assert_called_once_with(root, src, enable_zalo=True)
            self.assertTrue(any(c[2:6] == ["plugins", "install", "--pin", "--force"] and c[6] == "npm:@openclaw/zalouser@2026.12.12" for c in cli_calls))
            self.assertTrue(any("--ensure" in c for c in cli_calls))
            self.assertTrue(cli_log.is_file())
            cli_rec = json.loads(cli_log.read_text(encoding="utf-8"))
            self.assertIs(cli_rec["replace_own"], True)
            self.assertEqual(cli_rec["args"][5], "2026.12.12")
            mock_srv.assert_called_once()
            self.assertIs(mock_srv.call_args.kwargs.get("force_reinstall"), True)
            self.assertGreaterEqual(mock_subproc.call_count, 2)


if __name__ == "__main__":
    unittest.main()
