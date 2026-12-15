"""End-to-end unit & component tests for the 8 real-world customer failure modes on Windows."""

from __future__ import annotations

import base64
import http.server
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
SHELL = (
    shutil.which("powershell.exe")
    or (str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"))
)
NODE = shutil.which("node.exe") or shutil.which("node")

TINY_PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="


def run_ps(command: str, env: dict | None = None, timeout: int = 45) -> subprocess.CompletedProcess:
    return subprocess.run(
        [SHELL, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", command],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


@unittest.skipUnless(os.name == "nt" and Path(SHELL).is_file(), "Requires Windows PowerShell")
class WindowsCustomerScenarioTests(unittest.TestCase):
    def test_item1_dirty_customer_inputs_normalized_and_pass_strict_validation(self):
        helpers = ROOT / "windows-installer/wizard-helpers.ps1"
        validation = ROOT / "windows-installer/validation.ps1"
        res = run_ps(
            f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{helpers}", [Text.Encoding]::UTF8)))\n'
            f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{validation}", [Text.Encoding]::UTF8)))\n'
            "$ErrorActionPreference = 'Stop'\n"
            "$dirty = [pscustomobject]@{\n"
            "  member = \"\u200b  EmTroLy  \ufeff\"\n"
            "  assistant_name = \"\u200b Trợ Lý Của Anh \u00a0\"\n"
            "  telegram_token = \"\u200bbot12345678:ABCDEFGHIJKLMNOPQRSTUVWX_12345\ufeff \"\n"
            "  ai_api_key = \"  sk-live-customer-key-99999\u200b \"\n"
            "  owner_ids = \" 8764883034 ; 8342048167,`r`n8764883034 \"\n"
            "  group_id = \" \u2013100 987 654 321 \"\n"
            "  base_url = '[Router](https://codex.anhlaptrinh.vn/v1/)'\n"
            "  model = ' gpt-6.2-sol '\n"
            "  gateway_port = '  '\n"
            "  qr_owner_id = ''\n"
            "  configure_zalo = $true\n"
            "  accept_full_access = $true\n"
            "}\n"
            "$clean = Normalize-EmTroLyCustomerInputs -Inputs $dirty\n"
            "if ($clean.telegram_token -cne '12345678:ABCDEFGHIJKLMNOPQRSTUVWX_12345') { throw ('bad-tok:' + $clean.telegram_token) }\n"
            "if ($clean.owner_ids -cne '8764883034,8342048167') { throw ('bad-owners:' + $clean.owner_ids) }\n"
            "if ($clean.group_id -cne '-100987654321') { throw ('bad-group:' + $clean.group_id) }\n"
            "if ($clean.base_url -cne 'https://codex.anhlaptrinh.vn/v1') { throw ('bad-url:' + $clean.base_url) }\n"
            "if ($clean.qr_owner_id -cne '8764883034') { throw ('bad-qr:' + $clean.qr_owner_id) }\n"
            "if ($clean.gateway_port -cne '0') { throw ('bad-port:' + $clean.gateway_port) }\n"
            "Test-MemberInstallerSettings -Settings $clean\n"
            "Write-Output 'ITEM1_NORMALIZE_OK'\n"
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("ITEM1_NORMALIZE_OK", res.stdout)

    def test_item2_telegram_privacy_warning_and_qr_dm_not_started_hint(self):
        helpers = ROOT / "windows-installer/wizard-helpers.ps1"
        res = run_ps(
            f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{helpers}", [Text.Encoding]::UTF8)))\n'
            "$ErrorActionPreference = 'Stop'\n"
            "function Invoke-RestMethod { param($Uri, $Method, $Headers, $TimeoutSec, $MaximumRedirection, [switch]$UseBasicParsing)\n"
            "  if ($Uri -like '*/getMe') {\n"
            "    return [pscustomobject]@{ ok = $true; result = [pscustomobject]@{ is_bot = $true; username = 'test_priv_bot'; can_read_all_group_messages = $false } }\n"
            "  }\n"
            "  if ($Uri -like '*/getUpdates*') {\n"
            "    return [pscustomobject]@{ ok = $true; result = @([pscustomobject]@{ message = [pscustomobject]@{ from = [pscustomobject]@{ id = 8764883034; is_bot = $false; first_name = 'Anh' }; chat = [pscustomobject]@{ id = -100112233; type = 'supergroup'; title = 'Team' } } }) }\n"
            "  }\n"
            "  if ($Uri -like '*/models') {\n"
            "    return [pscustomobject]@{ data = @([pscustomobject]@{ id = 'gpt-6.2-sol' }) }\n"
            "  }\n"
            "}\n"
            "$ids = Get-TelegramIdsFromBotUpdates -TelegramToken 'bot12345678:ABCDEFGHIJKLMNOPQRSTUVWX_12345'\n"
            "if (-not $ids.Ok -or $ids.CanReadAllGroupMessages -ne $false) { throw 'expected-privacy-false' }\n"
            "if ($ids.PrivacyWarning -notmatch '/setprivacy' -or $ids.Message -notmatch 'Disable') { throw ('missing-privacy-note:' + $ids.Message) }\n"
            "$live = Test-EmTroLyLiveCredentials -TelegramToken 'bot12345678:ABCDEFGHIJKLMNOPQRSTUVWX_12345' -ApiKey 'sk-test' -Model 'gpt-6.2-sol'\n"
            "if (-not $live.AllOk -or $live.Summary -notmatch '/setprivacy') { throw ('missing-live-privacy:' + $live.Summary) }\n"
            "Write-Output 'ITEM2_PS_PRIVACY_OK'\n"
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("ITEM2_PS_PRIVACY_OK", res.stdout)

        if NODE:
            # Verify index.mjs formatTelegramSendFailureHint & zalo-qr-session.mjs 400 chat not found handling
            with tempfile.TemporaryDirectory(prefix="emtroly-qr-dm-") as td:
                temp = Path(td)
                oc_root = temp / "openclaw"
                (oc_root / "runtime/2026.12.12/node_modules/openclaw").mkdir(parents=True)
                cli_mjs = oc_root / "runtime/2026.12.12/node_modules/openclaw/openclaw.mjs"
                cli_mjs.write_text(
                    'const args = process.argv.slice(2);\n'
                    'if (args[0] === "gateway" && args[1] === "call") {\n'
                    '  const method = args[2];\n'
                    '  if (method === "channels.status") { console.log(JSON.stringify({channels:{zalouser:{running:false}}})); process.exit(0); }\n'
                    f'  if (method === "web.login.start") {{ console.log(JSON.stringify({{qrDataUrl:"data:image/png;base64,{TINY_PNG_B64}"}})); process.exit(0); }}\n'
                    '  if (method === "web.login.wait") { console.log(JSON.stringify({connected:false, message:"expired"})); process.exit(0); }\n'
                    '}\n'
                    'process.exit(0);\n',
                    encoding="utf-8",
                )
                (oc_root / "openclaw.json").write_text(
                    json.dumps({"commands": {"ownerAllowFrom": ["telegram:8764883034"]}}),
                    encoding="utf-8",
                )
                (oc_root / "telegram.token").write_text("12345678:ABCDEFGHIJKLMNOPQRSTUVWX_12345\n", encoding="utf-8")

                class Tg400Handler(http.server.BaseHTTPRequestHandler):
                    def do_POST(self):
                        length = int(self.headers.get("Content-Length", "0"))
                        if length > 0:
                            _ = self.rfile.read(length)
                        body = json.dumps({"ok": False, "error_code": 400, "description": "Bad Request: chat not found"}).encode("utf-8")
                        self.send_response(400)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)

                    def log_message(self, *args):
                        pass

                server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Tg400Handler)
                port = server.server_address[1]
                t = threading.Thread(target=server.serve_forever, daemon=True)
                t.start()
                try:
                    state_file = temp / "state.json"
                    qr_png = temp / "qr.png"
                    env = {**os.environ, "EMTROLY_TELEGRAM_API_BASE": f"http://127.0.0.1:{port}"}
                    proc = subprocess.run(
                        [
                            NODE,
                            str(ROOT / "windows-installer/zalo-qr-session.mjs"),
                            "--root", str(oc_root),
                            "--state-file", str(state_file),
                            "--qr-out", str(qr_png),
                            "--force",
                            "--timeout-seconds", "8",
                        ],
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=20,
                    )
                    self.assertTrue(qr_png.is_file())
                    st = json.loads(state_file.read_text(encoding="utf-8"))
                    self.assertIn("/start", st.get("telegramNote", ""))
                    self.assertFalse(st.get("telegramSent", True))
                finally:
                    server.shutdown()
                    server.server_close()

                # Also verify index.mjs exported formatTelegramSendFailureHint
                skill_stage = temp / "skill"
                skill_stage.mkdir()
                shutil.copy2(ROOT / "native/skills/telegram-zalo-owner-login/assets/index.mjs", skill_stage / "index.mjs")
                (skill_stage / "settings.json").write_text(
                    json.dumps({"pluginId": "telegram-zalo-owner-login", "runtimeRoot": str(oc_root), "runtimeHome": str(temp), "telegramAccount": "emtroly", "zaloAccount": "default", "agentId": "main"}),
                    encoding="utf-8",
                )
                hint_proc = subprocess.run(
                    [
                        NODE,
                        "--input-type=module",
                        "-e",
                        f'import {{ formatTelegramSendFailureHint }} from {(skill_stage / "index.mjs").as_uri()!r};'
                        'const h = formatTelegramSendFailureHint("Forbidden: bot was blocked by the user", "8764883034");'
                        'if (!h.includes("/start")) process.exit(1);'
                        'console.log("HINT_OK");',
                    ],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertEqual(hint_proc.returncode, 0, hint_proc.stdout + hint_proc.stderr)
                self.assertIn("HINT_OK", hint_proc.stdout)

    def test_item3_incomplete_recovery_detection_and_1click_uninstall_instance(self):
        with tempfile.TemporaryDirectory(prefix="emtroly-uninst-") as td:
            temp = Path(td)
            home = temp / "home"
            local = temp / "local"
            startup = temp / "startup"
            for d in (home, local, startup):
                d.mkdir(parents=True)

            # 1. Verify recoverable vs protected openclaw directories
            oc = home / "openclaw"
            oc.mkdir()
            (oc / "user-data.txt").write_text("protect-me", encoding="utf-8")

            runner_txt = (ROOT / "windows-installer/run-native-install.ps1").read_text(encoding="utf-8-sig")
            fn_end = runner_txt.index("try {\n  try {") if "try {\n  try {" in runner_txt else runner_txt.index("try {\r\n  try {")
            # Extract Test-IsRecoverableIncompleteOpenClawDir directly
            fn_start = runner_txt.index("function Test-IsRecoverableIncompleteOpenClawDir")
            extracted_fns = runner_txt[fn_start:fn_end]
            fn_file = temp / "recover-fns.ps1"
            fn_file.write_text(extracted_fns, encoding="utf-8-sig")

            probe_res = run_ps(
                f'. "{fn_file}"\n'
                "$ErrorActionPreference = 'Stop'\n"
                f"if (Test-IsRecoverableIncompleteOpenClawDir '{oc}') {{ throw 'user-file-marked-recoverable' }}\n"
                f"Remove-Item -LiteralPath '{oc / 'user-data.txt'}' -Force\n"
                f"[void][IO.Directory]::CreateDirectory('{oc / 'runtime'}')\n"
                f"if (-not (Test-IsRecoverableIncompleteOpenClawDir '{oc}')) {{ throw 'partial-runtime-not-recoverable' }}\n"
                f"[IO.File]::WriteAllText('{oc / 'openclaw.json'}', '{{}}')\n"
                f"if (Test-IsRecoverableIncompleteOpenClawDir '{oc}') {{ throw 'complete-instance-marked-recoverable' }}\n"
                f"[IO.File]::WriteAllText('{oc / '.emtroly-installing.json'}', '{{}}')\n"
                f"if (-not (Test-IsRecoverableIncompleteOpenClawDir '{oc}')) {{ throw 'marker-instance-not-recoverable' }}\n"
                "Write-Output 'RECOVER_LOGIC_OK'\n"
            )
            self.assertEqual(probe_res.returncode, 0, probe_res.stdout + probe_res.stderr)
            self.assertIn("RECOVER_LOGIC_OK", probe_res.stdout)

            # 2. Verify 1-click uninstall-instance in manage-instance.ps1
            (oc / ".emtroly-installing.json").unlink()
            (oc / "workspace").mkdir(exist_ok=True)
            (oc / "openclaw.json").write_text('{"gateway":{"port":19789}}\n', encoding="utf-8")
            (oc / "workspace/CUSTOMER_PROFILE.md").write_text("Ten tro ly: Test\n", encoding="utf-8")
            (oc / "openclaw-instance.ps1").write_text("exit 0\n", encoding="utf-8-sig")
            vbs = startup / "OpenClaw-member-emtroly.vbs"
            vbs.write_text(f'CreateObject("WScript.Shell").Run "{oc}\\openclaw-instance.ps1", 0, False', encoding="utf-16")
            oc_bin = local / "OpenClaw/bin"
            oc_bin.mkdir(parents=True)
            (oc_bin / "openclaw.cmd").write_text(f'@echo off\r\nset "OPENCLAW_STATE_DIR={oc}"\r\n', encoding="utf-8")
            em_keep = local / "EmTroLy/Codex"
            em_keep.mkdir(parents=True)
            (em_keep / "config.toml").write_text('model = "gpt-6.2-sol"\n', encoding="utf-8")

            req_file = temp / "uninstall-req.json"
            status_file = temp / "uninstall-status.txt"
            req_file.write_text(json.dumps({"action": "uninstall-instance"}), encoding="utf-8")
            env = {
                **os.environ,
                "USERPROFILE": str(home),
                "LOCALAPPDATA": str(local),
                "EMTROLY_TEST_STARTUP_DIR": str(startup),
            }
            un_res = subprocess.run(
                [
                    SHELL, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", str(ROOT / "windows-installer/manage-instance.ps1"),
                    "-RunManageWorker",
                    "-WorkerRequestFile", str(req_file),
                    "-WorkerPayloadRoot", str(ROOT),
                    "-WorkerLogFile", str(status_file),
                ],
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            status_txt = status_file.read_text(encoding="utf-8") if status_file.exists() else ""
            self.assertEqual(un_res.returncode, 0, status_txt + un_res.stdout + un_res.stderr)
            self.assertIn("Hoàn tất:", status_txt)
            self.assertFalse(oc.exists())
            self.assertFalse(vbs.exists())
            self.assertFalse((oc_bin / "openclaw.cmd").exists())
            # Antigravity/Codex preserved & config backed up!
            self.assertTrue((em_keep / "config.toml").is_file())
            backups = list((local / "AnhLapTrinh/EmTroLy/backups").glob("uninstall-*/openclaw.json"))
            self.assertEqual(len(backups), 1)

    def test_item4_and_item6_emtroly_reuse_shortcut_fallback_and_disk_space_preflight(self):
        with tempfile.TemporaryDirectory(prefix="emtroly-item46-") as td:
            temp = Path(td)
            home = temp / "home"
            local = temp / "local"
            programs_dir = temp / "StartMenuPrograms"
            missing_desktop = temp / "MissingOneDriveDesktop"
            for d in (home, local, programs_dir):
                d.mkdir(parents=True)

            # A. Low disk space preflight in run-native-install.ps1
            settings_path = temp / "settings.json"
            log_path = temp / "status.txt"
            settings_path.write_text(
                json.dumps({
                    "member": "emtroly",
                    "assistant_name": "Trợ lý",
                    "owner_ids": "8764883034",
                    "group_id": "-100123456",
                    "telegram_token": "12345678:" + ("A" * 30),
                    "ai_api_key": "sk-test-123456",
                    "model": "gpt-6.2-sol",
                    "base_url": "https://codex.anhlaptrinh.vn/v1",
                    "gateway_port": "0",
                    "qr_owner_id": "8764883034",
                    "configure_zalo": True,
                    "skip_editor": False,
                    "accept_full_access": True,
                }),
                encoding="utf-8",
            )
            low_disk_env = {
                **os.environ,
                "USERPROFILE": str(home),
                "LOCALAPPDATA": str(local),
                "EMTROLY_MIN_FREE_BYTES": "3000000000",
                "EMTROLY_SIMULATE_FREE_BYTES": "100000000",
            }
            disk_res = subprocess.run(
                [
                    SHELL, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", str(ROOT / "windows-installer/run-native-install.ps1"),
                    "-SettingsFile", str(settings_path),
                    "-PayloadRoot", str(ROOT),
                    "-LogFile", str(log_path),
                ],
                env=low_disk_env,
                capture_output=True,
                text=True,
                timeout=25,
            )
            self.assertEqual(disk_res.returncode, 1)
            self.assertIn("insufficient-disk-space", log_path.read_text(encoding="utf-8"))

            # B. Completed %LOCALAPPDATA%\EmTroLy + Missing Desktop -> Start Menu fallback in repair-antigravity-shortcut.ps1
            job_id = "a" * 32
            em_base = local / "EmTroLy"
            (em_base / "Codex").mkdir(parents=True)
            (em_base / "Antigravity/UserData/User").mkdir(parents=True)
            ext_dir = em_base / "Antigravity/Extensions/openai.chatgpt-26.51111.21308/bin/windows-x86_64"
            ext_dir.mkdir(parents=True)
            (em_base / "installer-job.txt").write_text(job_id, encoding="utf-8")
            (em_base / "Codex/config.toml").write_text(
                'model_provider = "router"\nmodel = "gpt-6.2-sol"\n[model_providers.router]\nbase_url = "https://codex.anhlaptrinh.vn/v1"\nrequires_openai_auth = true\n',
                encoding="utf-8",
            )
            (em_base / "Codex/auth.json").write_text('{"OPENAI_API_KEY":"sk-old"}', encoding="utf-8")
            (em_base / "Antigravity/UserData/User/settings.json").write_text('{"update.mode":"none"}', encoding="utf-8")
            (em_base / "Antigravity/Extensions/openai.chatgpt-26.51111.21308/package.json").write_text(
                '{"publisher":"openai","name":"chatgpt","version":"26.51111.21308"}',
                encoding="utf-8",
            )
            (ext_dir / "codex.exe").write_text("bin", encoding="utf-8")

            app_dir = local / "Programs/Antigravity IDE"
            (app_dir / "bin").mkdir(parents=True)
            (app_dir / "resources/app").mkdir(parents=True)
            (app_dir / "Antigravity IDE.exe").write_text("exe", encoding="utf-8")
            (app_dir / "bin/antigravity-ide.cmd").write_text("@echo off\r\n", encoding="utf-8")
            (app_dir / "resources/app/product.json").write_text(
                '{"applicationName":"antigravity-ide","version":"1.107.0","ideVersion":"2.9.0"}',
                encoding="utf-8",
            )
            (em_base / "editor-app-path.txt").write_text(str(app_dir), encoding="utf-8")

            # Run repair-antigravity-shortcut.ps1 with Desktop redirected to non-existent OneDrive folder -> falls back to Start Menu!
            repair_src = (ROOT / "windows-installer/repair-antigravity-shortcut.ps1").read_text(encoding="utf-8-sig")
            patched_repair = repair_src.replace("[Environment]::GetFolderPath('Desktop')", "$env:TEST_MISSING_DESKTOP")
            staged_repair = temp / "repair-test.ps1"
            staged_repair.write_text(patched_repair, encoding="utf-8-sig")
            fb_env = {
                **os.environ,
                "USERPROFILE": str(home),
                "LOCALAPPDATA": str(local),
                "TEST_MISSING_DESKTOP": str(missing_desktop),
                "EMTROLY_TEST_PROGRAMS_DIR": str(programs_dir),
            }
            rep_proc = subprocess.run(
                [SHELL, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(staged_repair)],
                env=fb_env,
                capture_output=True,
                text=True,
                timeout=25,
            )
            self.assertEqual(rep_proc.returncode, 0, rep_proc.stdout + rep_proc.stderr)
            self.assertTrue((programs_dir / "Antigravity IDE.lnk").is_file())

    def test_item7_cmd_shims_execute_cleanly_with_vietnamese_spaces_ampersand_and_parentheses(self):
        sys.path.insert(0, str(ROOT / "native/skills/tao-tro-ly-openclaw-windows-macos-linux/scripts"))
        try:
            import install_windows_cli
        finally:
            sys.path.pop(0)

        with tempfile.TemporaryDirectory(prefix="emtroly-shim-") as td:
            tricky_base = Path(td) / "Nguyễn Văn Ánh (Kế Toán & Nhân Sự)"
            home = tricky_base / "Profile"
            local = tricky_base / "LocalAppData"
            em_codex = local / "EmTroLy/Codex"
            ext_bin = local / "EmTroLy/Antigravity/Extensions/openai.chatgpt-26.51111.21308/bin/windows-x86_64"
            for d in (home, local, em_codex, ext_bin):
                d.mkdir(parents=True, exist_ok=True)

            (em_codex / "config.toml").write_text('model = "gpt-6.2-sol"\n', encoding="utf-8")
            (em_codex / "auth.json").write_text('{"OPENAI_API_KEY":"sk-tricky"}', encoding="utf-8")

            if NODE:
                real_node = Path(NODE)
                fake_node = ext_bin / "node.exe"
                shutil.copy2(real_node, fake_node)
                cli_entry = tricky_base / "cli_echo.mjs"
                cli_entry.write_text(
                    'console.log(JSON.stringify({args: process.argv.slice(2), state: process.env.OPENCLAW_STATE_DIR}));\n',
                    encoding="utf-8",
                )
                env_map = install_windows_cli.instance_environment(tricky_base, home, "abc123def456", "member-emtroly")
                shim_bytes = install_windows_cli.shim_payload(fake_node, cli_entry, env_map, "abc123def456")
                self.assertFalse(shim_bytes.startswith(b"\xef\xbb\xbf"), "CMD shim must NOT start with UTF-8 BOM")
                oc_cmd = local / "openclaw-tricky.cmd"
                oc_cmd.write_bytes(shim_bytes)

                cmd_exe = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/cmd.exe")
                cmdline = f'{cmd_exe} /d /s /c ""{oc_cmd}" --hello "Xin chào & Kiểm tra (OK)""'
                exec_res = subprocess.run(
                    cmdline,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=20,
                )
                self.assertEqual(exec_res.returncode, 0, exec_res.stdout + exec_res.stderr)
                parsed = json.loads(exec_res.stdout.strip().splitlines()[-1])
                self.assertEqual(parsed["state"], str(tricky_base))
                self.assertEqual(parsed["args"], ["--hello", "Xin chào & Kiểm tra (OK)"])

            # Also verify Register-EmTroLyCodexCli succeeds with '&' and '()' in LOCALAPPDATA!
            (ext_bin / "codex.exe").write_text("dummy", encoding="utf-8")
            codex_ps1 = ROOT / "windows-installer/codex-cli.ps1"
            ps_env = {**os.environ, "USERPROFILE": str(home), "LOCALAPPDATA": str(local)}
            reg_res = run_ps(
                f'. "{codex_ps1}"\n'
                "$ErrorActionPreference = 'Stop'\n"
                "$r = Register-EmTroLyCodexCli\n"
                "if (-not $r.Registered) { throw 'codex-shim-not-registered' }\n"
                "$txt = [IO.File]::ReadAllText($r.Path, [Text.Encoding]::UTF8)\n"
                "if ($txt -notmatch 'DisableDelayedExpansion') { throw 'missing-disable-delayed-expansion' }\n"
                "Write-Output 'TRICKY_CODEX_SHIM_OK'\n",
                env=ps_env,
            )
            self.assertEqual(reg_res.returncode, 0, reg_res.stdout + reg_res.stderr)
            self.assertIn("TRICKY_CODEX_SHIM_OK", reg_res.stdout)

    @unittest.skipUnless(bool(NODE), "Requires Node.js")
    def test_item8_windows_gateway_watchdog_supervisor_auto_restarts_crash_and_stops_cleanly(self):
        with tempfile.TemporaryDirectory(prefix="emtroly-watchdog-") as td:
            root = Path(td)
            shutil.copy2(ROOT / "native/user-gateway.cjs", root / "user-gateway.cjs")
            shutil.copy2(ROOT / "native/user-gateway.ps1", root / "user-gateway.ps1")

            crash_marker = root / "crashed-once.txt"
            cli_entry = root / "mock-openclaw.mjs"
            cli_entry.write_text(
                'import fs from "node:fs";\n'
                'import path from "node:path";\n'
                'const args = process.argv.slice(2);\n'
                'if (args[0] === "gateway" && args[1] === "health") {\n'
                '  console.log(JSON.stringify({ok: true}));\n'
                '  process.exit(0);\n'
                '}\n'
                'if (args[0] === "gateway" && args[1] === "run") {\n'
                f'  const marker = {str(crash_marker)!r};\n'
                '  if (!fs.existsSync(marker)) {\n'
                '    fs.writeFileSync(marker, String(process.pid));\n'
                '    setTimeout(() => process.exit(1), 250);\n'
                '  } else {\n'
                '    setInterval(() => {}, 1000);\n'
                '  }\n'
                '}\n',
                encoding="utf-8",
            )
            (root / "installer-instance.json").write_text(
                json.dumps({
                    "root": str(root),
                    "profile": "member-watchdog",
                    "cli_entry": str(cli_entry),
                    "port": 19991,
                    "node": NODE,
                    "home": str(root),
                    "path": os.environ.get("PATH", ""),
                }),
                encoding="utf-8",
            )

            env = {**os.environ, "EMTROLY_SUPERVISOR_BACKOFF_MS": "200"}
            try:
                start_res = subprocess.run(
                    [NODE, str(root / "user-gateway.cjs"), "start"],
                    cwd=str(root),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertEqual(start_res.returncode, 0, start_res.stdout + start_res.stderr)

                # Wait for 1st child to crash (250ms) + supervisor backoff (200ms) + respawn
                deadline = time.time() + 8.0
                respawned_pid = None
                first_pid = None
                while time.time() < deadline:
                    if crash_marker.is_file() and (root / "user-gateway.pid.json").is_file():
                        first_pid = int(crash_marker.read_text(encoding="utf-8").strip())
                        rec = json.loads((root / "user-gateway.pid.json").read_text(encoding="utf-8"))
                        if rec.get("pid") and int(rec["pid"]) != first_pid:
                            respawned_pid = int(rec["pid"])
                            break
                    time.sleep(0.15)

                self.assertIsNotNone(first_pid, "First gateway child never ran")
                self.assertIsNotNone(respawned_pid, "Watchdog supervisor did not auto-restart crashed gateway!")
                self.assertNotEqual(first_pid, respawned_pid)
                gw_log = (root / "user-gateway.log").read_text(encoding="utf-8", errors="replace")
                self.assertIn("[emtroly-supervisor] gateway exited", gw_log)

                # Now invoke clean stop via user-gateway.ps1 and confirm supervisor does NOT respawn
                stop_res = run_ps(
                    f'. "{root / "user-gateway.ps1"}"\n'
                    "$ErrorActionPreference = 'Stop'\n"
                    f"Invoke-InstanceCli -Root '{root}' -CliEntry '{cli_entry}' -Arguments @('gateway', 'stop')\n"
                    "Write-Output 'CLEAN_STOP_OK'\n",
                    env=env,
                )
                self.assertEqual(stop_res.returncode, 0, stop_res.stdout + stop_res.stderr)
                self.assertIn("CLEAN_STOP_OK", stop_res.stdout)
                time.sleep(0.5)
                self.assertFalse((root / "user-gateway.pid.json").exists())
            finally:
                # Safety cleanup in case of assertion failure
                if (root / "user-gateway.pid.json").is_file():
                    try:
                        rec = json.loads((root / "user-gateway.pid.json").read_text(encoding="utf-8"))
                        for k in ("supervisorPid", "pid"):
                            if rec.get(k):
                                subprocess.run(["taskkill", "/PID", str(rec[k]), "/F"], capture_output=True)
                    except Exception:
                        pass

    def test_license_sign_out_locks_ui_only_and_preserves_running_openclaw_and_codex(self):
        helpers = ROOT / "windows-installer/wizard-helpers.ps1"
        codex_ps1 = ROOT / "windows-installer/codex-cli.ps1"
        manage_ps1 = ROOT / "windows-installer/manage-instance.ps1"
        with tempfile.TemporaryDirectory(prefix="emtroly-signout-") as td:
            temp = Path(td)
            home = temp / "home"
            local = temp / "local"
            (home / "openclaw").mkdir(parents=True)
            (local / "EmTroLy/Codex").mkdir(parents=True)

            # Pre-existing installed OpenClaw & Codex secrets that must keep running undisturbed
            (home / "openclaw/member-provider.secret").write_text("sk-keep-running-secret\n", encoding="utf-8")
            (local / "EmTroLy/Codex/auth.json").write_text('{"OPENAI_API_KEY":"sk-keep-running-secret"}', encoding="utf-8")
            (local / "EmTroLy/Codex/config.toml").write_text('model = "gpt-6.2-sol"\n', encoding="utf-8")

            env = {**os.environ, "USERPROFILE": str(home), "LOCALAPPDATA": str(local)}
            res = run_ps(
                f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{codex_ps1}", [Text.Encoding]::UTF8)))\n'
                f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{manage_ps1}", [Text.Encoding]::UTF8)))\n'
                f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{helpers}", [Text.Encoding]::UTF8)))\n'
                "$ErrorActionPreference = 'Stop'\n"
                "Save-EmTroLyLicenseKey -ApiKey 'sk-keep-running-secret'\n"
                "[void](Save-EmTroLySetupDraft -Draft @{ assistant_name = 'Trợ lý A'; owner_ids = '8764883034'; ai_api_key = 'sk-keep-running-secret' })\n"
                "if ((Get-EmTroLySavedLicenseKey) -cne 'sk-keep-running-secret') { throw 'initial-key-not-saved' }\n"
                "Invoke-EmTroLyLicenseSignOut\n"
                "if (-not (Test-EmTroLyLicenseSignedOut)) { throw 'signed-out-flag-missing' }\n"
                "# Must NOT fallback to openclaw/member-provider.secret or Codex/auth.json while signed out!\n"
                "if ((Get-EmTroLySavedLicenseKey) -ne '') { throw 'signed-out-bypassed-by-legacy-secret' }\n"
                "$draftAfter = Get-EmTroLySavedSetupDraft\n"
                "if ($draftAfter.ai_api_key -ne '' -or $draftAfter.owner_ids -cne '8764883034') { throw 'draft-not-scrubbed-properly' }\n"
                "# Background secrets MUST remain intact so running bots/CLI are undisturbed\n"
                "if (([IO.File]::ReadAllText((Join-Path $env:USERPROFILE 'openclaw\\member-provider.secret'))).Trim() -cne 'sk-keep-running-secret') { throw 'openclaw-secret-modified' }\n"
                "if (([IO.File]::ReadAllText((Join-Path $env:LOCALAPPDATA 'EmTroLy\\Codex\\auth.json'))) -notmatch 'sk-keep-running-secret') { throw 'codex-auth-modified' }\n"
                "# Re-authenticating with a new codex.anhlaptrinh.vn key clears signed-out state\n"
                "Save-EmTroLyLicenseKey -ApiKey 'sk-new-verified-codex-token'\n"
                "if (Test-EmTroLyLicenseSignedOut) { throw 'signed-out-flag-not-cleared' }\n"
                "if ((Get-EmTroLySavedLicenseKey) -cne 'sk-new-verified-codex-token') { throw 'relogin-key-mismatch' }\n"
                "Write-Output 'UI_LICENSE_SIGNOUT_OK'\n",
                env=env,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("UI_LICENSE_SIGNOUT_OK", res.stdout)

    def test_modular_installer_runs_codex_cli_and_ide_only_without_telegram_and_smoke_tests_gui(self):
        # 1. Verify wizard.ps1 -SmokeTest loads ViewModular + SignOut buttons cleanly
        smoke = subprocess.run(
            [
                SHELL, "-STA", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", str(ROOT / "windows-installer/wizard.ps1"),
                "-PayloadRoot", str(ROOT),
                "-SmokeTest",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(smoke.returncode, 0, smoke.stdout + smoke.stderr)

        # 2. Verify run-native-install.ps1 -Components 'codex-cli' succeeds WITHOUT Telegram/Owner/Group!
        class MockProviderModelsHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps({"data": [{"id": "gpt-6.2-sol"}, {"id": "gpt-6.2-astra"}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockProviderModelsHandler)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        td = tempfile.mkdtemp(prefix="emtroly-mod-win-")
        try:
            if True:
                temp = Path(td)
                home = temp / "home"
                local = temp / "local"
                (home / "Desktop").mkdir(parents=True)
                codex_bin_dir = local / "EmTroLy/Codex/bin"
                codex_bin_dir.mkdir(parents=True)
                (codex_bin_dir / "codex.exe").write_text("dummy-codex", encoding="utf-8")

                # Stage payload redirecting provider URL to local mock server for isolated test
                staged_runner = temp / "run-mod.ps1"
                runner_src = (ROOT / "windows-installer/run-native-install.ps1").read_text(encoding="utf-8-sig")
                runner_src = runner_src.replace(
                    'Uri "$baseUrl/models"',
                    f'Uri "http://127.0.0.1:{port}/v1/models"',
                )
                staged_runner.write_text(runner_src, encoding="utf-8-sig")

                settings_file = temp / "mod-settings.json"
                log_file = temp / "mod-status.txt"
                settings_file.write_text(
                    json.dumps({
                        "base_url": "https://codex.anhlaptrinh.vn/v1",
                        "model": "gpt-6.2-astra",
                        "ai_api_key": "sk-modular-only-key",
                        # Intentionally NO telegram_token, NO owner_ids, NO group_id!
                    }),
                    encoding="utf-8",
                )
                env = {**os.environ, "USERPROFILE": str(home), "LOCALAPPDATA": str(local), "TEST_MODE": "modular-unit"}
                mod_proc = subprocess.run(
                    [
                        SHELL, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-File", str(staged_runner),
                        "-SettingsFile", str(settings_file),
                        "-PayloadRoot", str(ROOT),
                        "-LogFile", str(log_file),
                        "-Components", "codex-cli",
                    ],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=35,
                )
                status_out = log_file.read_text(encoding="utf-8") if log_file.exists() else ""
                self.assertEqual(mod_proc.returncode, 0, status_out + mod_proc.stdout + mod_proc.stderr)
                self.assertIn("Hoàn tất: Đã cài đặt thành công phần đã chọn (Codex CLI)!", status_out)
                cfg_toml = (local / "EmTroLy/Codex/config.toml").read_text(encoding="utf-8")
                self.assertIn('model = "gpt-6.2-astra"', cfg_toml)
                self.assertTrue((local / "OpenClaw/bin/codex-emtroly.cmd").is_file())

                # 3. Verify Get-EmTroLyModularStatus reports CodexCliInstalled=True & OpenClawInstalled=False
                st_res = run_ps(
                    f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{ROOT / "windows-installer/codex-cli.ps1"}", [Text.Encoding]::UTF8)))\n'
                    f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{ROOT / "windows-installer/manage-instance.ps1"}", [Text.Encoding]::UTF8)))\n'
                    f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{ROOT / "windows-installer/wizard-helpers.ps1"}", [Text.Encoding]::UTF8)))\n'
                    "$ms = Get-EmTroLyModularStatus\n"
                    "if (-not $ms.CodexCliInstalled -or $ms.OpenClawInstalled) { throw 'modular-status-mismatch' }\n"
                    "Write-Output 'MODULAR_STATUS_OK'\n",
                    env=env,
                )
                self.assertEqual(st_res.returncode, 0, st_res.stdout + st_res.stderr)
                self.assertIn("MODULAR_STATUS_OK", st_res.stdout)

                # 4. Verify sign-release.ps1 no-op gracefully when no cert env vars are set
                dummy_exe = temp / "emtroly.exe"
                dummy_exe.write_bytes(b"MZ-test")
                sign_res = subprocess.run(
                    [
                        SHELL, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-File", str(ROOT / "windows-installer/sign-release.ps1"),
                        "-FilePath", str(dummy_exe),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertEqual(sign_res.returncode, 0, sign_res.stdout + sign_res.stderr)

                # 5. Verify Install-EmTroLyAppShortcut stages complete EmTroLyUI payload (including editor & runner) and handles self-root safely
                sc_res = run_ps(
                    f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{ROOT / "windows-installer/codex-cli.ps1"}", [Text.Encoding]::UTF8)))\n'
                    f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{ROOT / "windows-installer/manage-instance.ps1"}", [Text.Encoding]::UTF8)))\n'
                    f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{ROOT / "windows-installer/wizard-helpers.ps1"}", [Text.Encoding]::UTF8)))\n'
                    "$ErrorActionPreference = 'Stop'\n"
                    f"$r1 = Install-EmTroLyAppShortcut -PayloadRoot '{ROOT}'\n"
                    "$uiDir = Join-Path $env:LOCALAPPDATA 'EmTroLyUI'\n"
                    "foreach ($reqRel in @('windows-installer\\install-antigravity-codex.ps1', 'windows-installer\\run-native-install.ps1', 'windows-installer\\activation-probe\\test.js', 'install-native-windows.ps1', 'zalo\\onboard-zalouser-windows.ps1')) {\n"
                    "  if (-not (Test-Path -LiteralPath (Join-Path $uiDir $reqRel) -PathType Leaf)) { throw ('missing-ui-payload:' + $reqRel) }\n"
                    "}\n"
                    "# Self-sync from EmTroLyUI itself must not error on self-copy\n"
                    "[void](Install-EmTroLyAppShortcut -PayloadRoot $uiDir)\n"
                    "# Dashboard live status must report CodexExtensionInstalled=False until extension + shortcut exist\n"
                    "$dash = Get-EmTroLyLiveDashboardStatus\n"
                    "if ($dash.CodexExtensionInstalled) { throw 'expected-extension-false-before-install' }\n"
                    "# Ensure Set-Acl cmdlet (which requires SeSecurityPrivilege on non-elevated Windows users) is not used\n"
                    "foreach ($psCheck in Get-ChildItem (Join-Path $uiDir 'windows-installer') -Filter '*.ps1') {\n"
                    "  if ([IO.File]::ReadAllText($psCheck.FullName) -match '\\bSet-Acl\\b') { throw ('unsafe-set-acl:' + $psCheck.Name) }\n"
                    "}\n"
                    "Write-Output 'EMTROLY_UI_FULL_SYNC_OK'\n",
                    env=env,
                )
                self.assertEqual(sc_res.returncode, 0, sc_res.stdout + sc_res.stderr)
                self.assertIn("EMTROLY_UI_FULL_SYNC_OK", sc_res.stdout)
        finally:
            server.shutdown()
            server.server_close()
            for _ in range(6):
                shutil.rmtree(td, ignore_errors=True)
                if not os.path.exists(td):
                    break
                time.sleep(0.25)

    def test_factory_reset_wipes_all_emtroly_state_and_returns_ui_to_brand_new_user(self):
        with tempfile.TemporaryDirectory(prefix="emtroly-factory-reset-") as td:
            temp = Path(td)
            home = temp / "home"
            local = temp / "local"
            startup = temp / "startup"
            desktop = temp / "Desktop"
            programs_menu = temp / "ProgramsMenu"
            for d in (home, local, startup, desktop, programs_menu):
                d.mkdir(parents=True, exist_ok=True)

            # 1. Seed full OpenClaw + Zalo + Startup + CLI shims + Codex + Antigravity + Dependencies + Shortcuts + License + Draft
            oc = home / "openclaw"
            (oc / "workspace/skills/telegram-zalo-owner-login").mkdir(parents=True)
            (oc / "credentials/zalouser").mkdir(parents=True)
            (oc / "openclaw.json").write_text('{"gateway":{"port":19789}}\n', encoding="utf-8")
            (oc / "telegram.token").write_text("123456:SECRET_TG_TOKEN_ABCDEFGHIJKLMNOP\n", encoding="utf-8")
            (oc / "member-provider.secret").write_text("sk-reset-secret-key-999\n", encoding="utf-8")
            (oc / "workspace/CUSTOMER_PROFILE.md").write_text("Ten tro ly: Bot Cu\n", encoding="utf-8")
            (oc / "workspace/skills/telegram-zalo-owner-login/SKILL.md").write_text("# Zalo\n", encoding="utf-8")
            (oc / "credentials/zalouser/session.json").write_text('{"uid":"123"}\n', encoding="utf-8")
            (oc / "openclaw-instance.ps1").write_text("exit 0\n", encoding="utf-8-sig")

            vbs = startup / "OpenClaw-member-emtroly.vbs"
            vbs.write_text(f'CreateObject("WScript.Shell").Run "{oc}\\openclaw-instance.ps1", 0, False', encoding="utf-16")

            em_base = local / "EmTroLy"
            (em_base / "Codex/bin").mkdir(parents=True)
            (em_base / "Antigravity/UserData/User").mkdir(parents=True)
            (em_base / "Antigravity/Extensions/openai.chatgpt-26.51111.21308").mkdir(parents=True)
            (em_base / "Codex/config.toml").write_text('model = "gpt-6.2-sol"\n', encoding="utf-8")
            (em_base / "Codex/auth.json").write_text('{"OPENAI_API_KEY":"sk-reset-secret-key-999"}\n', encoding="utf-8")
            (em_base / "Codex/bin/codex.exe").write_text("bin", encoding="utf-8")
            (em_base / "installer-job.txt").write_text("a" * 32, encoding="utf-8")

            failed_em = local / "EmTroLy.failed-20261124-000000"
            failed_em.mkdir(parents=True)
            (failed_em / "partial.txt").write_text("x", encoding="utf-8")

            priv_ide = local / ("Programs/EmTroLy-Antigravity-IDE-" + ("a" * 32))
            priv_ide.mkdir(parents=True)
            (priv_ide / "Antigravity IDE.exe").write_text("priv-ide", encoding="utf-8")

            # Standalone user-owned Antigravity IDE outside EmTroLy-* MUST NOT be deleted!
            user_ide = local / "Programs/Antigravity IDE"
            user_ide.mkdir(parents=True)
            (user_ide / "Antigravity IDE.exe").write_text("user-personal-ide", encoding="utf-8")

            dep_dir = local / "MemberInstaller/dependencies/node-v24.21.0-win-x64"
            dep_dir.mkdir(parents=True)
            (dep_dir / "node.exe").write_text("node", encoding="utf-8")

            oc_bin = local / "OpenClaw/bin"
            oc_bin.mkdir(parents=True)
            (oc_bin / "openclaw.cmd").write_text(f'@echo off\r\nset "OPENCLAW_STATE_DIR={oc}"\r\n', encoding="utf-8")
            (oc_bin / "codex-emtroly.cmd").write_text('@echo off\r\nset "CODEX_HOME=..."\r\n', encoding="utf-8")
            (oc_bin / "codex.cmd").write_text('@echo off\r\nset "CODEX_HOME=..."\r\n', encoding="utf-8")
            (oc_bin / "emtroly-ui.cmd").write_text("@echo off\r\n", encoding="utf-8")

            (desktop / "EmTroLy - Antigravity.lnk").write_text("lnk1", encoding="utf-8")
            (desktop / "Em Tro Ly - Anh Lap Trinh.lnk").write_text("lnk2", encoding="utf-8")
            (programs_menu / "EmTroLy - Antigravity.lnk").write_text("lnk3", encoding="utf-8")
            (programs_menu / "Anh Lap Trinh").mkdir(parents=True)
            (programs_menu / "Anh Lap Trinh/Em Tro Ly - Anh Lap Trinh.lnk").write_text("lnk4", encoding="utf-8")

            env = {
                **os.environ,
                "USERPROFILE": str(home),
                "LOCALAPPDATA": str(local),
                "EMTROLY_TEST_STARTUP_DIR": str(startup),
                "EMTROLY_TEST_DESKTOP_DIR": str(desktop),
                "EMTROLY_TEST_PROGRAMS_DIR": str(programs_menu),
                "EMTROLY_SKIP_PROCESS_SWEEP": "1",
                "EMTROLY_SKIP_REGISTRY_CLEANUP": "1",
                "EMTROLY_SKIP_UNINSTALLER_EXEC": "1",
                "EMTROLY_ALLOW_MULTI_INSTANCE": "1",
            }

            # Seed DPAPI activation.dat, setup-draft.dat, and EmTroLyUI via wizard-helpers.ps1
            seed_res = run_ps(
                f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{ROOT / "windows-installer/wizard-helpers.ps1"}", [Text.Encoding]::UTF8)))\n'
                "$ErrorActionPreference = 'Stop'\n"
                f"[void](Install-EmTroLyAppShortcut -PayloadRoot '{ROOT}')\n"
                "Save-EmTroLyLicenseKey -ApiKey 'sk-reset-secret-key-999'\n"
                "[void](Save-EmTroLySetupDraft -Draft @{ telegram_token = '123456:SECRET_TG_TOKEN_ABCDEFGHIJKLMNOP'; ai_api_key = 'sk-reset-secret-key-999'; owner_ids = '8764883034'; group_id = '-100123456'; assistant_name = 'Bot Cu' })\n"
                "if (-not (Test-EmTroLyHasAnyFootprint)) { throw 'expected-footprint-before-reset' }\n"
                "if ((Get-EmTroLySavedLicenseKey) -cne 'sk-reset-secret-key-999') { throw 'license-not-seeded' }\n"
                "if ($null -eq (Get-EmTroLySavedSetupDraft)) { throw 'draft-not-seeded' }\n"
                "Write-Output 'SEED_OK'\n",
                env=env,
            )
            self.assertEqual(seed_res.returncode, 0, seed_res.stdout + seed_res.stderr)
            self.assertIn("SEED_OK", seed_res.stdout)

            # 2. Execute factory-reset via manage-instance.ps1 worker
            req_file = temp / "factory-reset-req.json"
            status_file = temp / "factory-reset-status.txt"
            req_file.write_text(json.dumps({"action": "factory-reset"}), encoding="utf-8")
            reset_proc = subprocess.run(
                [
                    SHELL, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", str(ROOT / "windows-installer/manage-instance.ps1"),
                    "-RunManageWorker",
                    "-WorkerRequestFile", str(req_file),
                    "-WorkerPayloadRoot", str(ROOT),
                    "-WorkerLogFile", str(status_file),
                ],
                env=env,
                capture_output=True,
                text=True,
                timeout=35,
            )
            status_txt = status_file.read_text(encoding="utf-8") if status_file.exists() else ""
            self.assertEqual(reset_proc.returncode, 0, status_txt + reset_proc.stdout + reset_proc.stderr)
            self.assertTrue(status_txt.startswith("Hoàn tất:"), status_txt)

            # 3. Verify 100% clean slate like a brand-new machine while preserving non-EmTroLy software
            self.assertFalse(oc.exists())
            self.assertFalse(vbs.exists())
            self.assertFalse(em_base.exists())
            self.assertFalse(failed_em.exists())
            self.assertFalse(priv_ide.exists())
            self.assertFalse((local / "MemberInstaller").exists())
            self.assertFalse((local / "EmTroLyUI").exists())
            self.assertFalse((local / "OpenClaw").exists())
            self.assertFalse((local / "AnhLapTrinh").exists())
            self.assertFalse((desktop / "EmTroLy - Antigravity.lnk").exists())
            self.assertFalse((desktop / "Em Tro Ly - Anh Lap Trinh.lnk").exists())
            self.assertFalse((programs_menu / "EmTroLy - Antigravity.lnk").exists())
            self.assertFalse((programs_menu / "Anh Lap Trinh").exists())
            self.assertTrue((user_ide / "Antigravity IDE.exe").is_file(), "Must preserve user's standalone Antigravity IDE")

            verify_clean = run_ps(
                f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{ROOT / "windows-installer/wizard-helpers.ps1"}", [Text.Encoding]::UTF8)))\n'
                "$ErrorActionPreference = 'Stop'\n"
                "if (Test-EmTroLyHasAnyFootprint) { throw 'footprint-still-detected-after-reset' }\n"
                "if ((Get-EmTroLySavedLicenseKey) -ne '') { throw 'license-key-survived-reset' }\n"
                "if ($null -ne (Get-EmTroLySavedSetupDraft)) { throw 'setup-draft-survived-reset' }\n"
                "Write-Output 'CLEAN_SLATE_VERIFIED'\n",
                env=env,
            )
            self.assertEqual(verify_clean.returncode, 0, verify_clean.stdout + verify_clean.stderr)
            self.assertIn("CLEAN_SLATE_VERIFIED", verify_clean.stdout)

            # 4. Verify fresh launch of wizard.ps1 after factory-reset starts at locked LicenseGateOverlay & blank SetupForm
            wiz_src = (ROOT / "windows-installer/wizard.ps1").read_text(encoding="utf-8-sig")
            probe_fresh = """
if ($script:isManageMode) { throw 'expected-fresh-mode-not-manage' }
if ($script:licenseVerified) { throw 'expected-license-unverified-like-new-user' }
if ($licenseGateOverlay.Visibility -ne [System.Windows.Visibility]::Visible) { throw 'license-gate-not-shown' }
if ($licenseResetAllBtn.Visibility -ne [System.Windows.Visibility]::Collapsed) { throw 'reset-btn-on-gate-should-hide-when-clean' }
if ($savedDraftBanner.Visibility -ne [System.Windows.Visibility]::Collapsed) { throw 'saved-draft-banner-should-be-hidden' }
if ($tokenBox.Text -ne '' -or $apiKeyBox.Text -ne '' -or $ownersBox.Text -ne '' -or $groupBox.Text -ne '') { throw 'inputs-not-blank' }
if ($sidebarStatusText.Text -cne 'Chưa cài đặt') { throw ('unexpected-sidebar-status:' + $sidebarStatusText.Text) }
$window.Close()
Write-Output 'WIZARD_BRAND_NEW_USER_UI_OK'
"""
            staged_wiz = temp / "wiz-fresh-check.ps1"
            staged_wiz.write_text(wiz_src.replace("[void]$window.ShowDialog()", probe_fresh), encoding="utf-8-sig")
            ui_res = subprocess.run(
                [SHELL, "-STA", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(staged_wiz), "-PayloadRoot", str(ROOT)],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=35,
            )
            # Closing a brand-new uninstalled wizard window exits with code 2 (not-yet-installed)
            self.assertEqual(ui_res.returncode, 2, ui_res.stdout + ui_res.stderr)
            self.assertIn("WIZARD_BRAND_NEW_USER_UI_OK", ui_res.stdout)

    def test_smart_version_check_preserves_higher_openclaw_and_antigravity_and_external_openclaw(self):
        with tempfile.TemporaryDirectory(prefix="emtroly-higher-ver-") as td:
            temp = Path(td)
            home = temp / "home"
            local = temp / "local"
            roaming = temp / "roaming"
            for d in (home, local, roaming):
                d.mkdir(parents=True, exist_ok=True)

            # 1. Seed higher Antigravity IDE (2.10.0 > 2.9.0) + Marketplace Codex Extension (26.1120.50957 > 26.51111.21308)
            ide_dir = local / "Programs/Antigravity IDE"
            (ide_dir / "bin").mkdir(parents=True)
            (ide_dir / "resources/app").mkdir(parents=True)
            (ide_dir / "Antigravity IDE.exe").write_text("exe", encoding="utf-8")
            (ide_dir / "bin/antigravity-ide.cmd").write_text("@echo off\r\n", encoding="utf-8")
            (ide_dir / "resources/app/product.json").write_text(
                json.dumps({"applicationName": "antigravity-ide", "version": "1.109.0", "ideVersion": "2.10.0"}),
                encoding="utf-8",
            )
            ext_dir = home / ".antigravity-ide/extensions/openai.chatgpt-26.1120.50957"
            (ext_dir / "bin/windows-x86_64").mkdir(parents=True)
            (ext_dir / "package.json").write_text(
                json.dumps({"publisher": "openai", "name": "chatgpt", "version": "26.1120.50957"}),
                encoding="utf-8",
            )
            (ext_dir / "bin/windows-x86_64/codex.exe").write_text("codex", encoding="utf-8")
            (home / ".codex").mkdir(parents=True)
            (home / ".codex/config.toml").write_text('model = "gpt-6.2-sol"\n', encoding="utf-8")
            (home / ".codex/auth.json").write_text('{"OPENAI_API_KEY":"sk-higher"}', encoding="utf-8")

            # 2. Seed higher OpenClaw (2027.1.0 > 2026.12.12)
            oc_root = home / "openclaw"
            rt_dir = oc_root / "runtime/2027.1.0/node_modules/openclaw"
            rt_dir.mkdir(parents=True)
            (oc_root / "openclaw.json").write_text('{"gateway":{"port":19789}}', encoding="utf-8")
            (oc_root / "openclaw-instance.ps1").write_text("# inst\r\n", encoding="utf-8")
            (oc_root / "installer-instance.json").write_text(
                json.dumps({"cli_entry": str(rt_dir / "openclaw.mjs")}),
                encoding="utf-8",
            )
            (rt_dir / "package.json").write_text(json.dumps({"version": "2027.1.0"}), encoding="utf-8")

            env = {
                **os.environ,
                "USERPROFILE": str(home),
                "EMTROLY_TEST_USERPROFILE": str(home),
                "LOCALAPPDATA": str(local),
                "APPDATA": str(roaming),
                "ProgramFiles": str(temp / "empty-pf"),
                "ProgramFiles(x86)": "",
            }
            check_res = run_ps(
                f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{ROOT / "windows-installer/codex-cli.ps1"}", [Text.Encoding]::UTF8)))\n'
                f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{ROOT / "windows-installer/manage-instance.ps1"}", [Text.Encoding]::UTF8)))\n'
                f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{ROOT / "windows-installer/wizard-helpers.ps1"}", [Text.Encoding]::UTF8)))\n'
                "$ErrorActionPreference = 'Stop'\n"
                "$ms = Get-EmTroLyModularStatus\n"
                "if (-not $ms.AntigravityInstalled -or $ms.AntigravityNeedsUpgrade -or -not $ms.AntigravityIsHigher) { throw ('bad-ide:' + ($ms | ConvertTo-Json -Compress)) }\n"
                "if (-not $ms.CodexExtensionInstalled -or $ms.CodexExtensionNeedsUpgrade -or -not $ms.CodexExtensionIsHigher) { throw ('bad-ext:' + ($ms | ConvertTo-Json -Compress)) }\n"
                "if (-not $ms.OpenClawInstalled -or $ms.OpenClawNeedsUpgrade -or -not $ms.OpenClawIsHigher) { throw ('bad-oc:' + ($ms | ConvertTo-Json -Compress)) }\n"
                "Write-Output 'HIGHER_VERSIONS_PRESERVED_OK'\n",
                env=env,
            )
            self.assertEqual(check_res.returncode, 0, check_res.stdout + check_res.stderr)
            self.assertIn("HIGHER_VERSIONS_PRESERVED_OK", check_res.stdout)

            # 3. Verify upgrade-openclaw worker skips without touching 2027.1.0 runtime
            req_file = temp / "upg.json"
            log_file = temp / "upg.log"
            req_file.write_text('{"action":"upgrade-openclaw"}', encoding="utf-8")
            upg_proc = subprocess.run(
                [
                    SHELL, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", str(ROOT / "windows-installer/manage-instance.ps1"),
                    "-RunManageWorker",
                    "-WorkerRequestFile", str(req_file),
                    "-WorkerPayloadRoot", str(ROOT),
                    "-WorkerLogFile", str(log_file),
                ],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=25,
            )
            self.assertEqual(upg_proc.returncode, 0, upg_proc.stdout + upg_proc.stderr)
            self.assertIn("cao hơn bản trong Em Trợ Lý", log_file.read_text(encoding="utf-8"))
            self.assertTrue((rt_dir / "package.json").is_file())

            # 4. Verify external manual OpenClaw (npm global) is also detected cleanly
            shutil.rmtree(oc_root)
            npm_global_pkg = roaming / "npm/node_modules/openclaw"
            npm_global_pkg.mkdir(parents=True)
            (npm_global_pkg / "package.json").write_text(json.dumps({"version": "2026.12.5"}), encoding="utf-8")
            ext_oc_res = run_ps(
                f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{ROOT / "windows-installer/wizard-helpers.ps1"}", [Text.Encoding]::UTF8)))\n'
                f'$v = Get-EmTroLyOpenClawVersionInfo -PayloadRoot "{ROOT}"\n'
                "if (-not $v.Installed -or -not $v.ExternalInstalled -or $v.NeedsUpgrade -or -not $v.IsHigherVersion) { throw ('bad-ext-oc:' + ($v | ConvertTo-Json -Compress)) }\n"
                "Write-Output 'EXTERNAL_OPENCLAW_DETECTED_OK'\n",
                env=env,
            )
            self.assertEqual(ext_oc_res.returncode, 0, ext_oc_res.stdout + ext_oc_res.stderr)
            self.assertIn("EXTERNAL_OPENCLAW_DETECTED_OK", ext_oc_res.stdout)

    def test_already_installed_emtroly_option_enters_dashboard_and_persists_windows_and_unix(self):
        # 1. Verify Unix assumed-installed persistence & factory-reset cleanup
        sys.path.insert(0, str(ROOT / "unix-installer"))
        try:
            import license_gate as unix_lic
            import uninstaller as unix_uninst

            gui_src = (ROOT / "unix-installer/gui.py").read_text(encoding="utf-8")
            compile(gui_src, str(ROOT / "unix-installer/gui.py"), "exec")
            self.assertIn("Đã Cài Em Trợ Lý", gui_src)
            self.assertIn("enter_installed_mode", gui_src)

            with tempfile.TemporaryDirectory(prefix="emtroly-unix-assumed-") as utd:
                uhome = Path(utd) / "home"
                ucfg = Path(utd) / "cfg"
                uhome.mkdir()
                ucfg.mkdir()
                old_xdg = os.environ.get("XDG_CONFIG_HOME")
                os.environ["XDG_CONFIG_HOME"] = str(ucfg)
                try:
                    self.assertFalse(unix_lic.is_assumed_installed())
                    unix_lic.set_assumed_installed()
                    self.assertTrue(unix_lic.is_assumed_installed())
                    self.assertTrue(unix_uninst.has_any_emtroly_footprint(home=uhome, config_home=ucfg))
                    unix_uninst.factory_reset_emtroly(home=uhome, config_home=ucfg)
                    self.assertFalse(unix_lic.is_assumed_installed())
                finally:
                    if old_xdg is None:
                        os.environ.pop("XDG_CONFIG_HOME", None)
                    else:
                        os.environ["XDG_CONFIG_HOME"] = old_xdg
        finally:
            sys.path.pop(0)

        if not (SHELL and os.name == "nt"):
            return

        # 2. Verify Windows helper discovery (.openclaw + assumed-installed) & live WPF UI flow
        with tempfile.TemporaryDirectory(prefix="emtroly-win-assumed-") as td:
            temp = Path(td)
            home = temp / "home"
            local = temp / "local"
            desktop = temp / "Desktop"
            programs_menu = temp / "ProgramsMenu"
            for d in (home, local, desktop, programs_menu):
                d.mkdir(parents=True, exist_ok=True)

            # Seed pre-existing ~/.openclaw/openclaw.json on the PC (not ~/openclaw)
            dot_oc = home / ".openclaw"
            dot_oc.mkdir(parents=True)
            (dot_oc / "openclaw.json").write_text(
                json.dumps(
                    {
                        "agents": {
                            "entries": {"main": {"name": "Trợ Lý Máy Cũ"}},
                            "defaults": {"model": {"primary": "customer/GPT-6.1-terra"}},
                        },
                        "models": {
                            "providers": {
                                "customer": {
                                    "baseUrl": "https://codex.anhlaptrinh.vn/v1",
                                    "apiKey": "sk-preinstalled-codex-key-888",
                                    "models": [{"id": "GPT-6.1-terra"}],
                                }
                            }
                        },
                        "channels": {
                            "telegram": {
                                "defaultAccount": "mainbot",
                                "accounts": {
                                    "mainbot": {
                                        "botToken": "123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ123456",
                                        "groups": {"-100999888": {"requireMention": False}},
                                    }
                                },
                            }
                        },
                        "commands": {"ownerAllowFrom": ["telegram:8764883034"]},
                        "gateway": {"port": 18789},
                    }
                ),
                encoding="utf-8",
            )

            env = {
                **os.environ,
                "USERPROFILE": str(home),
                "EMTROLY_TEST_USERPROFILE": str(home),
                "LOCALAPPDATA": str(local),
                "EMTROLY_TEST_DESKTOP_DIR": str(desktop),
                "EMTROLY_TEST_PROGRAMS_DIR": str(programs_menu),
                "EMTROLY_ALLOW_MULTI_INSTANCE": "1",
                "EMTROLY_DISABLE_AUTO_UPDATE_CHECK": "1",
                "EMTROLY_DISABLE_AUTO_OPENCLAW_UPGRADE": "1",
                "TEST_MODE": "assumed-ui-unit",
            }

            # Also seed an orphaned .emtroly-installing.json in ~/openclaw to ensure it never blocks selecting "Đã Cài Em Trợ Lý"
            orphan_oc = home / "openclaw"
            orphan_oc.mkdir(parents=True, exist_ok=True)
            (orphan_oc / ".emtroly-installing.json").write_text('{"pid":99999}', encoding="utf-8")

            # Verify pre-existing .openclaw key migration & state before/after clicking "Đã Cài Em Trợ Lý"
            hlp_res = run_ps(
                f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{ROOT / "windows-installer/codex-cli.ps1"}", [Text.Encoding]::UTF8)))\n'
                f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{ROOT / "windows-installer/manage-instance.ps1"}", [Text.Encoding]::UTF8)))\n'
                f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{ROOT / "windows-installer/wizard-helpers.ps1"}", [Text.Encoding]::UTF8)))\n'
                "$ErrorActionPreference = 'Stop'\n"
                "if (Test-EmTroLyAssumedInstalled) { throw 'expected-not-assumed-initially' }\n"
                "$st0 = Get-EmTroLyInstalledState\n"
                "if ($st0.OpenClawInstalled) { throw 'expected-false-before-choosing-assumed' }\n"
                "$migratedKey = Get-EmTroLySavedLicenseKey\n"
                "if ($migratedKey -cne 'sk-preinstalled-codex-key-888') { throw ('bad-migrated-key:' + $migratedKey) }\n"
                "[void](Set-EmTroLyAssumedInstalled)\n"
                "$st1 = Get-EmTroLyInstalledState\n"
                "if (-not $st1.OpenClawInstalled -or -not $st1.AssumedInstalled -or $st1.HasNativeConfig -or -not $st1.HasLocalConfig) { throw 'bad-assumed-flags' }\n"
                "if ($st1.AssistantName -cne 'Trợ Lý Máy Cũ' -or $st1.Model -cne 'GPT-6.1-terra' -or $st1.OwnerIds -cne '8764883034' -or -not $st1.HasTelegramToken) { throw ('bad-dot-oc-parse:' + ($st1 | ConvertTo-Json -Compress)) }\n"
                "Clear-EmTroLyAssumedInstalled\n"
                "if ((Get-EmTroLyInstalledState).OpenClawInstalled) { throw 'expected-cleared' }\n"
                "Write-Output 'ASSUMED_HELPER_OK'\n",
                env=env,
            )
            self.assertEqual(hlp_res.returncode, 0, hlp_res.stdout + hlp_res.stderr)
            self.assertIn("ASSUMED_HELPER_OK", hlp_res.stdout)

            # Verify live WPF UI: Launch 1 clicks "Đã Cài Em Trợ Lý" via real MouseButtonEventArgs -> enters ViewDashboard immediately; Launch 2 auto-opens ViewDashboard; clicking "← Cài đặt mới" returns to ViewSetupForm
            wiz_src = (ROOT / "windows-installer/wizard.ps1").read_text(encoding="utf-8-sig")
            probe_launch1 = """
if ($script:isManageMode) { throw 'launch1-expected-setup-mode' }
if (-not $comboInstalledOption) { throw 'missing-ComboInstalledOption' }
if ($headerAlreadyInstalledBtn.Visibility -ne [System.Windows.Visibility]::Visible) { throw 'expected-header-installed-btn-visible' }
$mouseEvt = New-Object System.Windows.Input.MouseButtonEventArgs([System.Windows.Input.Mouse]::PrimaryDevice, 0, [System.Windows.Input.MouseButton]::Left)
$mouseEvt.RoutedEvent = [System.Windows.UIElement]::PreviewMouseLeftButtonDownEvent
$comboInstalledOption.RaiseEvent($mouseEvt)
if (-not $script:isManageMode) { throw 'expected-manage-mode-after-click' }
if ($viewDashboard.Visibility -ne [System.Windows.Visibility]::Visible) { throw 'expected-dashboard-visible' }
if ($viewSetupForm.Visibility -ne [System.Windows.Visibility]::Collapsed) { throw 'expected-setup-collapsed' }
if ($headerAlreadyInstalledBtn.Visibility -ne [System.Windows.Visibility]::Collapsed) { throw 'expected-header-installed-btn-collapsed-in-manage' }
if ($dashBackToSetupBtn.Visibility -ne [System.Windows.Visibility]::Visible) { throw 'expected-back-to-setup-btn-visible' }
if ($dashHeroTitle.Text -notmatch 'Trợ Lý Máy Cũ') { throw ('unexpected-hero:' + $dashHeroTitle.Text) }
$window.Close()
Write-Output 'LAUNCH1_ENTER_INSTALLED_OK'
"""
            staged_w1 = temp / "wiz-assumed-1.ps1"
            staged_w1.write_text(wiz_src.replace("[void]$window.ShowDialog()", probe_launch1), encoding="utf-8-sig")
            r1 = subprocess.run(
                [SHELL, "-STA", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(staged_w1), "-PayloadRoot", str(ROOT)],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=35,
            )
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertIn("LAUNCH1_ENTER_INSTALLED_OK", r1.stdout)

            probe_launch2 = """
if (-not $script:isManageMode) { throw 'launch2-expected-persisted-manage-mode' }
if ($viewDashboard.Visibility -ne [System.Windows.Visibility]::Visible) { throw 'launch2-expected-dashboard-visible' }
Exit-InstalledEmTroLyMode
if ($script:isManageMode) { throw 'expected-exit-back-to-setup' }
if ($viewSetupForm.Visibility -ne [System.Windows.Visibility]::Visible) { throw 'expected-setup-visible-after-exit' }
$window.Close()
Write-Output 'LAUNCH2_PERSIST_AND_EXIT_OK'
"""
            staged_w2 = temp / "wiz-assumed-2.ps1"
            staged_w2.write_text(wiz_src.replace("[void]$window.ShowDialog()", probe_launch2), encoding="utf-8-sig")
            r2 = subprocess.run(
                [SHELL, "-STA", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(staged_w2), "-PayloadRoot", str(ROOT)],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=35,
            )
            self.assertEqual(r2.returncode, 2, r2.stdout + r2.stderr)
            self.assertIn("LAUNCH2_PERSIST_AND_EXIT_OK", r2.stdout)

    def test_step4_cli_probe_path_and_prebuilt_runtime_survive_node_security_stderr_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            temp = Path(tmp_str)
            bin_dir = temp / "bin"
            oc_root = temp / "openclaw"
            stage_archive_src = temp / "archive-src"
            runtime_dest = oc_root / "runtime" / "2026.12.12"
            local_dep = temp / "local" / "MemberInstaller" / "dependencies"
            bin_dir.mkdir(parents=True, exist_ok=True)
            oc_root.mkdir(parents=True, exist_ok=True)
            (stage_archive_src / "node_modules" / "openclaw").mkdir(parents=True, exist_ok=True)

            sec_warn = (
                "openclaw: SECURITY WARNING: Node.js 24.21.0 is below the recommended security patch level. "
                "TLS may trust certificates signed with keys compromised in the October 2026 eMudhra incident. "
                "Upgrade to Node 24.22.1+ on the 24.x line or Node 26.12.1+."
            )

            # 1. Simulate openclaw.cmd printing SECURITY WARNING to stderr on both --version and status
            shim_cmd = bin_dir / "openclaw.cmd"
            shim_cmd.write_text(
                "@echo off\r\n"
                f">&2 echo {sec_warn}\r\n"
                'if "%~1"=="--version" (\r\n'
                "  echo 2026.12.12\r\n"
                "  exit /b 0\r\n"
                ")\r\n"
                'if "%~1"=="status" (\r\n'
                "  if \"%FAKE_STATUS_FAIL%\"==\"1\" exit /b 1\r\n"
                "  echo OpenClaw status: running\r\n"
                "  exit /b 0\r\n"
                ")\r\n"
                "exit /b 0\r\n",
                encoding="ascii",
            )
            (oc_root / "windows-cli.json").write_text(
                json.dumps({"command": "openclaw", "path": str(shim_cmd), "default": True}),
                encoding="utf-8",
            )

            probe_script = ROOT / "windows-installer" / "verify-openclaw-command.ps1"
            base_env = {
                **os.environ,
                "TEST_MODE": "step4-stderr-sim",
                "EMTROLY_PROBE_ROOT": str(oc_root),
                "EMTROLY_PROBE_VERSION": "2026.12.12",
                "EMTROLY_PROBE_TEST_PATH": str(bin_dir) + ";" + os.environ.get("PATH", ""),
            }

            # Must exit 0 (previously failed with exit 12 = cli-probe-path!)
            ok_probe = subprocess.run(
                [SHELL, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(probe_script)],
                env=base_env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(ok_probe.returncode, 0, f"Expected exit 0 despite stderr warning, got {ok_probe.returncode}: {ok_probe.stdout} {ok_probe.stderr}")

            # Missing from PATH must still exit 12 (cli-probe-path)
            missing_env = {**base_env, "EMTROLY_PROBE_TEST_PATH": str(temp / "empty-bin")}
            miss_probe = subprocess.run(
                [SHELL, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(probe_script)],
                env=missing_env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(miss_probe.returncode, 12)

            # Version mismatch must exit 13 (not 12)
            bad_ver_env = {**base_env, "EMTROLY_PROBE_VERSION": "2099.99.9"}
            ver_probe = subprocess.run(
                [SHELL, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(probe_script)],
                env=bad_ver_env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(ver_probe.returncode, 13)

            # 2. Simulate Expand-PrebuiltOpenClawRuntime under $ErrorActionPreference='Stop' when openclaw.mjs writes SECURITY WARNING to stderr
            import tarfile

            (stage_archive_src / "node_modules" / ".bin").mkdir(parents=True, exist_ok=True)
            (stage_archive_src / "node_modules" / ".bin" / "openclaw.cmd").write_text("@echo off\r\nexit /b 0\r\n", encoding="ascii")
            (stage_archive_src / "package.json").write_text(json.dumps({"name": "openclaw-runtime", "version": "2026.12.12"}), encoding="utf-8")
            (stage_archive_src / "node_modules" / "openclaw" / "package.json").write_text(
                json.dumps({"name": "openclaw", "version": "2026.12.12"}), encoding="utf-8"
            )
            (stage_archive_src / "node_modules" / "openclaw" / "openclaw.mjs").write_text(
                f"process.stderr.write({json.dumps(sec_warn + chr(10))});\n"
                "process.stdout.write('2026.12.12\\n');\n"
                "process.exit(0);\n",
                encoding="utf-8",
            )
            mock_tar = temp / "openclaw-runtime-2026.12.12-win-x64.tar.gz"
            with tarfile.open(mock_tar, "w:gz") as tf:
                tf.add(stage_archive_src / "package.json", arcname="package.json")
                tf.add(stage_archive_src / "node_modules", arcname="node_modules")

            # Also verify Optimize-UserDependencyPath puts node-v24.23.0-win-x64 ahead of legacy node-v24.21.0-win-x64
            (local_dep / "node-v24.21.0-win-x64").mkdir(parents=True, exist_ok=True)
            (local_dep / "node-v24.23.0-win-x64").mkdir(parents=True, exist_ok=True)

            # Locate a usable node.exe on the test machine (or mock one via cmd/powershell if absent)
            ps_res = run_ps(
                "$ErrorActionPreference = 'Stop'\n"
                f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{ROOT / "native/openclaw-npm.ps1"}", [Text.Encoding]::UTF8)))\n'
                f'. ([ScriptBlock]::Create([IO.File]::ReadAllText("{ROOT / "native/user-dependencies.ps1"}", [Text.Encoding]::UTF8)))\n'
                f"$env:LOCALAPPDATA = '{temp / 'local'}'\n"
                "Optimize-UserDependencyPath\n"
                "$idx23 = $env:Path.IndexOf('node-v24.23.0-win-x64', [StringComparison]::OrdinalIgnoreCase)\n"
                "$idx21 = $env:Path.IndexOf('node-v24.21.0-win-x64', [StringComparison]::OrdinalIgnoreCase)\n"
                "if ($idx23 -lt 0 -or $idx21 -lt 0 -or $idx23 -gt $idx21) { throw ('bad-node-priority-order:' + $env:Path) }\n"
                "$nodeFound = @(Get-Command node.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1)\n"
                "if ($nodeFound.Count -gt 0) {\n"
                f"  $ok = Expand-PrebuiltOpenClawRuntime -ArchivePath '{mock_tar}' -RuntimeDir '{runtime_dest}' -OpenClawVersion '2026.12.12'\n"
                "  if (-not $ok) { throw 'expected-prebuilt-expand-true' }\n"
                f"  if (-not (Test-Path -LiteralPath '{runtime_dest / 'node_modules/openclaw/openclaw.mjs'}' -PathType Leaf)) {{ throw 'missing-expanded-mjs' }}\n"
                "}\n"
                "Write-Output 'STEP4_STDERR_SIMULATION_OK'\n"
            )
            self.assertEqual(ps_res.returncode, 0, ps_res.stdout + ps_res.stderr)
            self.assertIn("STEP4_STDERR_SIMULATION_OK", ps_res.stdout)


if __name__ == "__main__":
    unittest.main()
