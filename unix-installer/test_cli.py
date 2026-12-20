import io
from pathlib import Path
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import cli
from test_settings import sample


class TerminalInstallerTests(unittest.TestCase):
    def test_collect_uses_visible_input_and_explicit_consent(self):
        inputs = iter(["member01", "Assistant", "12345,67890", "-12345",
                       "123456:" + "x" * 30, "test-only-key", "", "DONGY"])
        with patch("builtins.input", side_effect=lambda _: next(inputs)), \
                redirect_stdout(io.StringIO()):
            values = cli.collect()
        self.assertEqual(values["ai_api_key"], "test-only-key")
        self.assertEqual(values["qr_owner_id"], "12345")
        self.assertEqual(values["base_url"], cli.DEFAULT_BASE_URL)
        self.assertTrue(values["accept_full_access"])
        cli.settings.validate(values)

    def test_defaults_are_visible_before_full_exec_consent(self):
        inputs = iter(["", "", "12345", "-12345", "123456:" + "x" * 30,
                       "test-only-key", "", "DONGY"])
        output = io.StringIO()
        with patch("builtins.input", side_effect=lambda _: next(inputs)), \
                redirect_stdout(output):
            values = cli.collect()
        self.assertEqual(values["member"], "member01")
        self.assertEqual(values["owner_ids"], "12345")
        self.assertEqual(values["qr_owner_id"], "12345")
        self.assertEqual(cli.DEFAULT_OWNERS, "")
        self.assertIn(cli.DEFAULT_BASE_URL, output.getvalue())
        cli.settings.validate(values)

    def test_advanced_settings_remain_editable(self):
        inputs = iter(["", "", "12345,67890", "-12345", "123456:" + "x" * 30,
                       "test-only-key", "y", "67890",
                       "https://example.com/v1", "GPT-6.1-terra", "19888",
                       "", "", "", "DONGY"])
        with patch("builtins.input", side_effect=lambda _: next(inputs)), \
                redirect_stdout(io.StringIO()):
            values = cli.collect()
        self.assertEqual(values["qr_owner_id"], "67890")
        self.assertEqual(values["base_url"], "https://example.com/v1")
        self.assertEqual(values["gateway_port"], "19888")
        cli.settings.validate(values)

    def test_user_must_explicitly_accept_full_exec(self):
        values = sample()
        values["accept_full_access"] = False
        output = io.StringIO()
        with patch.object(cli, "preflight"), patch.object(cli, "bootstrap_python"), \
                patch.object(cli, "collect", return_value=values), \
                patch.object(cli.runner, "install") as install, redirect_stderr(output):
            self.assertEqual(cli.main([]), 1)
        install.assert_not_called()
        self.assertIn("Chưa đồng ý", output.getvalue())

    def test_check_does_not_download_or_install(self):
        with patch.object(cli, "preflight") as preflight, patch.object(cli, "bootstrap_python") as bootstrap, \
                patch.object(cli.runner, "install") as install, redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["--check"]), 0)
        preflight.assert_called_once_with(interactive=False, require_user_service=True)
        bootstrap.assert_not_called()
        install.assert_not_called()

    def test_root_fails_before_prompts_and_missing_user_service_uses_fallback(self):
        with patch.object(cli.platform, "system", return_value="Linux"), \
                patch.object(cli.os, "geteuid", return_value=0, create=True), \
                patch.object(cli, "collect") as collect, redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main([]), 1)
        collect.assert_not_called()

        with patch.object(cli.platform, "system", return_value="Linux"), \
                patch.object(cli.os, "geteuid", return_value=1000, create=True), \
                patch.object(cli.service, "linux_user_service_available", return_value=False), \
                redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(["--check"]), 0)
        self.assertIn("process người dùng", output.getvalue())

    def test_codex_only_components_do_not_require_systemd(self):
        with patch.object(cli.platform, "system", return_value="Linux"), \
                patch.object(cli.os, "geteuid", return_value=1000, create=True), \
                patch.object(cli.service, "linux_user_service_available") as available:
            cli.preflight(interactive=False, require_user_service=False)
        available.assert_not_called()

        with patch.object(cli.platform, "system", return_value="Linux"), \
                patch.object(cli.os, "geteuid", return_value=1000, create=True), \
                patch.object(cli.service, "linux_user_service_available", return_value=True) as available:
            cli.preflight(interactive=False, require_user_service=True)
        available.assert_called_once()

    def test_error_redacts_both_credentials(self):
        values = sample()
        error = RuntimeError("bad " + values["telegram_token"] + " " + values["ai_api_key"])
        with patch.object(cli, "preflight"), patch.object(cli, "bootstrap_python"), \
                patch.object(cli, "collect", return_value=values), \
                patch.object(cli.runner, "install", side_effect=error), \
                redirect_stderr(io.StringIO()) as output:
            self.assertEqual(cli.main([]), 1)
        self.assertNotIn(values["telegram_token"], output.getvalue())
        self.assertNotIn(values["ai_api_key"], output.getvalue())

    def test_success_calls_shared_installer_and_reports_cli(self):
        result = {"root": "/home/test/.openclaw-member-member01", "gateway_port": 19789,
                  "cli": {"command": "openclaw", "directory": "/home/test/.local/bin",
                          "shell_path": {"updated": True}}}
        with patch.object(cli, "preflight"), patch.object(cli, "bootstrap_python"), \
                patch.object(cli, "collect", return_value=sample()), \
                patch.object(cli.runner, "install", return_value=result) as install, \
                redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main([]), 0)
        self.assertEqual(install.call_args.args[1], Path(cli.__file__).resolve().parent.parent)
        self.assertIn("openclaw status", output.getvalue())
        self.assertIn('export PATH="$PATH:$HOME/.local/bin"', output.getvalue())
        self.assertIn("/zaloqr", output.getvalue())

    def test_skipped_install_without_cli_does_not_crash(self):
        result = {"root": "/home/test/.openclaw-member-member01", "skipped": True, "cli": None}
        with patch.object(cli, "preflight"), patch.object(cli, "bootstrap_python"), \
                patch.object(cli, "collect", return_value=sample()), \
                patch.object(cli.runner, "install", return_value=result), \
                redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main([]), 0)
        self.assertIn("Không cài lại", output.getvalue())
        self.assertIn("openclaw status", output.getvalue())

    def test_shell_path_failure_is_reported(self):
        result = {"root": "/home/test/.openclaw-member-member01",
                  "cli": {"command": "openclaw", "directory": "/home/test/.local/bin",
                          "shell_path": {"updated": False, "reason": "unsafe-shell-config"}}}
        with patch.object(cli, "preflight"), patch.object(cli, "bootstrap_python"), \
                patch.object(cli, "collect", return_value=sample()), \
                patch.object(cli.runner, "install", return_value=result), redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main([]), 0)
        self.assertIn("unsafe-shell-config", output.getvalue())

    def test_old_python_is_reexecuted_using_private_runtime(self):
        target = Path("/home/test/dependencies/python/bin/python3")
        with patch.object(cli.python_runtime, "_verify", return_value=False), \
                patch.object(cli.python_runtime, "install", return_value=target), \
                patch.object(cli.os, "execve", side_effect=RuntimeError("exec called")) as execute, \
                redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "exec called"):
                cli.bootstrap_python()
        self.assertEqual(execute.call_args.args[0], str(target))
        self.assertTrue(execute.call_args.args[2]["PATH"].startswith(str(target.parent) + cli.os.pathsep))

    def test_collect_allows_skipping_telegram_and_defaults_gateway_token_to_emtroly(self):
        inputs = iter(["", "", "", "", "", "test-only-key", "", "DONGY"])
        output = io.StringIO()
        with patch("builtins.input", side_effect=lambda _: next(inputs)), redirect_stdout(output):
            values = cli.collect()
        self.assertEqual(values["telegram_token"], "")
        self.assertEqual(values["owner_ids"], "")
        self.assertEqual(values["gateway_token"], "emtroly")
        validated = cli.settings.validate(values)
        self.assertEqual(validated["gateway_token"], "emtroly")
        self.assertEqual(validated["owner_ids"], [])
        self.assertIn("gateway_token=emtroly", output.getvalue())


if __name__ == "__main__":
    unittest.main()
