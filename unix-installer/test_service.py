import json
from pathlib import Path
import unittest
from unittest.mock import patch

import service


class ServiceTests(unittest.TestCase):
    def test_user_service_probe_handles_unavailable_manager(self):
        with patch.object(service.shutil, "which", return_value=None), self.assertRaisesRegex(RuntimeError, "linux-user-service-unavailable"):
            service.check_linux_user_service()
        with patch.object(service.shutil, "which", return_value="/usr/bin/systemctl"), \
                patch.object(service.subprocess, "run") as run:
            run.return_value.returncode = 1
            with self.assertRaisesRegex(RuntimeError, "linux-user-service-unavailable"):
                service.check_linux_user_service()
            run.return_value.returncode = 0
            service.check_linux_user_service()

    def test_gateway_success_requires_health_plugins_and_commands(self):
        calls = []
        def run(command, env, timeout, step):
            calls.append(command)
            if "health" in command:
                return json.dumps({"ok": True, "plugins": {"loaded": ["zalouser", "telegram-zalo-owner-login"]}})
            if "inspect" in command:
                return json.dumps({"plugin": {"status": "loaded", "enabled": True, "toolNames": ["telegram_zalo_login_qr"]}, "commands": ["zaloqr", "zalostatus"]})
            return "{}"
        with patch.object(service, "linux_user_service_available", return_value=True), \
                patch.object(service, "ensure_linux_linger", return_value=True), \
                patch.object(service, "_run", side_effect=run):
            self.assertTrue(service.install_and_verify("node", "cli", {}, 18789)["ok"])
        self.assertEqual(calls[0][2:5], ["gateway", "install", "--port"])
        self.assertNotIn("--force", calls[0])

    def test_missing_command_is_failure(self):
        def run(command, env, timeout, step):
            if "health" in command:
                return json.dumps({"ok": True, "plugins": {"loaded": ["zalouser", "telegram-zalo-owner-login"]}})
            if "inspect" in command:
                return json.dumps({"plugin": {"status": "loaded"}, "commands": ["zaloqr"]})
            return "{}"
        with patch.object(service, "linux_user_service_available", return_value=True), \
                patch.object(service, "ensure_linux_linger", return_value=True), \
                patch.object(service, "_run", side_effect=run), self.assertRaises(RuntimeError):
            service.install_and_verify("node", "cli", {}, 18789)

    def test_unhealthy_gateway_fails_without_reporting_success(self):
        with patch.object(service, "linux_user_service_available", return_value=True), \
                patch.object(service, "ensure_linux_linger", return_value=True), \
                patch.object(service, "_run", return_value="{}"), self.assertRaises(RuntimeError):
            service.install_and_verify("node", "cli", {}, 18789, wait_seconds=0)

    def test_linux_linger_failure_does_not_block_gateway_install(self):
        def run(command, env, timeout, step):
            if "health" in command:
                return json.dumps({"ok": True, "plugins": {"loaded": ["zalouser", "telegram-zalo-owner-login"]}})
            if "inspect" in command:
                return json.dumps({"plugin": {"status": "loaded", "enabled": True, "toolNames": ["telegram_zalo_login_qr"]}, "commands": ["zaloqr", "zalostatus"]})
            return "{}"
        with patch.object(service.platform, "system", return_value="Linux"), \
                patch.object(service, "linux_user_service_available", return_value=True), \
                patch.object(service, "ensure_linux_linger", return_value=False), \
                patch.object(service, "_run", side_effect=run):
            self.assertTrue(service.install_and_verify("node", "cli", {}, 18789)["ok"])

    def test_gateway_success_without_telegram_checks_zalouser_only(self):
        calls = []
        def run(command, env, timeout, step):
            calls.append(command)
            if "health" in command:
                return json.dumps({"ok": True, "plugins": {"loaded": ["zalouser"]}})
            if "inspect" in command:
                raise AssertionError("telegram-zalo-owner-login should not be inspected when Telegram is omitted")
            return "{}"
        with patch.object(service, "linux_user_service_available", return_value=True), \
                patch.object(service, "ensure_linux_linger", return_value=True), \
                patch.object(service, "_run", side_effect=run):
            self.assertTrue(service.install_and_verify("node", "cli", {}, 18789, enable_zalo=True, has_telegram=False)["ok"])

    def test_ensure_gateway_healthy_restarts_unhealthy_gateway(self):
        calls = []
        state = {"healthy": False}
        def run(command, env, timeout, step):
            calls.append(command)
            if "health" in command:
                return json.dumps({
                    "ok": state["healthy"],
                    "plugins": {"loaded": ["zalouser", "telegram-zalo-owner-login"] if state["healthy"] else []},
                })
            if "restart" in command or "start" in command:
                state["healthy"] = True
                return "{}"
            return "{}"
        with patch.object(service, "_run", side_effect=run):
            self.assertTrue(service.ensure_gateway_healthy("node", "cli", {}, wait_seconds=4)["ok"])
        self.assertTrue(any("restart" in command or "start" in command for command in calls))

    def test_missing_systemd_installs_user_process_gateway(self):
        import tempfile
        helper = type("Helper", (), {})()
        started = {}

        def install_and_start(*args, **kwargs):
            started["args"] = args
            started["kwargs"] = kwargs

        helper.uses_user_gateway = lambda root: False
        helper.stop = lambda *args, **kwargs: None
        helper.install_and_start = install_and_start

        def run(command, env, timeout, step):
            if "health" in command:
                return json.dumps({"ok": True, "plugins": {"loaded": ["zalouser"]}})
            raise AssertionError("systemd gateway install must not run without systemd --user")

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / ".openclaw-member-emtroly"
            root.mkdir()
            env = {"HOME": temporary, "OPENCLAW_STATE_DIR": str(root),
                   "OPENCLAW_PROFILE": "member-emtroly", "PATH": "/usr/bin"}
            with patch.object(service.platform, "system", return_value="Linux"), \
                    patch.object(service, "linux_user_service_available", return_value=False), \
                    patch.object(service, "_user_gateway", return_value=helper), \
                    patch.object(service, "_run", side_effect=run):
                self.assertTrue(service.install_and_verify("node", "cli", env, 18789, has_telegram=False)["ok"])
        self.assertEqual(started["args"][5], 18789)


if __name__ == "__main__":
    unittest.main()
