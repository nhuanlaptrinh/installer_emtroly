import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
MANAGE = ROOT / "windows-installer/manage-instance.ps1"
WIN_POWERSHELL = (
    Path(os.environ.get("SystemRoot", r"C:\Windows"))
    / "System32/WindowsPowerShell/v1.0/powershell.exe"
)
SHELL = str(WIN_POWERSHELL) if WIN_POWERSHELL.is_file() else (os.environ.get("PWSH") or shutil.which("pwsh"))


@unittest.skipUnless(SHELL and os.name == "nt", "Requires Windows PowerShell")
class ManageInstanceTests(unittest.TestCase):
    def _create_fixture_instance(self, home: Path, local_app: Path):
        oc = home / "openclaw"
        (oc / "workspace").mkdir(parents=True)
        runtime = oc / "runtime/2026.12.12/node_modules/openclaw"
        runtime.mkdir(parents=True)

        cli_mjs = runtime / "openclaw.mjs"
        cli_mjs.write_text(
            "const args = process.argv.slice(2);\n"
            "if (args[0] === 'approvals' && args[1] === 'set') process.exit(0);\n"
            "if (args[0] === 'approvals' && args[1] === 'get') {\n"
            "  console.log(JSON.stringify({file:{agents:{main:{security:'full',ask:'off',askFallback:'full'}}}}));\n"
            "  process.exit(0);\n"
            "}\n"
            "if (args[0] === 'config' && args[1] === 'validate') { console.log('{}'); process.exit(0); }\n"
            "process.exit(0);\n",
            encoding="utf-8",
        )

        (oc / "installer-instance.json").write_text(
            json.dumps({"root": str(oc), "profile": "member-emtroly", "cli_entry": str(cli_mjs)}),
            encoding="utf-8",
        )
        (oc / "openclaw-instance.ps1").write_text(
            "if ($args[0] -eq 'gateway' -and $args[1] -eq 'restart') { "
            "[IO.File]::WriteAllText((Join-Path $PSScriptRoot 'restarted.marker'), 'yes'); exit 0 }\n"
            "if ($args[0] -eq 'gateway' -and $args[1] -eq 'status') { "
            "Write-Output '{\"ok\":true,\"plugins\":{\"loaded\":[\"zalouser\"]}}'; exit 0 }\n"
            "exit 0\n",
            encoding="utf-8-sig",
        )
        (oc / "telegram.token").write_text("111111:OLD_SECRET_TELEGRAM_TOKEN_123456789\n", encoding="utf-8")
        (oc / "member-provider.secret").write_text("sk-old-provider-key-999\n", encoding="utf-8")
        (oc / "workspace/CUSTOMER_PROFILE.md").write_text(
            "# Ho so tro ly\n\nTen tro ly: Tro Ly Cu\n\nDoi tuong phuc vu: Khach hang\n\nCach xung ho: anh - em\n\nPhong cach tra loi: Ngan gon\n",
            encoding="utf-8",
        )
        initial_cfg = {
            "gateway": {"mode": "local", "bind": "loopback", "port": 19789},
            "models": {
                "providers": {
                    "customer": {
                        "baseUrl": "https://codex.anhlaptrinh.vn/v1",
                        "models": [{"id": "gpt-6.2-sol", "name": "gpt-6.2-sol"}],
                    },
                    "openai": {"baseUrl": "https://codex.anhlaptrinh.vn/v1"},
                }
            },
            "agents": {
                "defaults": {"model": {"primary": "customer/gpt-6.2-sol"}},
                "entries": {
                    "main": {
                        "name": "Tro Ly Cu",
                        "tools": {"exec": {"host": "gateway", "mode": "full", "strictInlineEval": False}},
                    }
                },
            },
            "channels": {
                "telegram": {
                    "enabled": True,
                    "defaultAccount": "emtroly",
                    "allowFrom": ["111111111"],
                    "execApprovals": {"approvers": ["111111111"]},
                    "accounts": {
                        "emtroly": {
                            "enabled": True,
                            "allowFrom": ["111111111"],
                            "execApprovals": {"approvers": ["111111111"]},
                            "groups": {"-100111111": {"groupPolicy": "allowlist"}},
                        }
                    },
                }
            },
            "approvals": {
                "exec": {
                    "enabled": True,
                    "mode": "targets",
                    "agentFilter": ["main"],
                    "targets": [{"channel": "telegram", "accountId": "emtroly", "to": "111111111"}],
                },
                "plugin": {
                    "enabled": True,
                    "mode": "targets",
                    "agentFilter": ["main"],
                    "targets": [{"channel": "telegram", "accountId": "emtroly", "to": "111111111"}],
                },
            },
            "commands": {"ownerAllowFrom": ["telegram:111111111"]},
            "tools": {"exec": {"host": "gateway", "mode": "full", "strictInlineEval": False}},
            "bindings": [{"agentId": "main", "match": {"channel": "telegram", "accountId": "emtroly"}}],
        }
        (oc / "openclaw.json").write_text(json.dumps(initial_cfg, indent=2), encoding="utf-8")

        em_codex = local_app / "EmTroLy/Codex"
        em_codex.mkdir(parents=True)
        (em_codex / "config.toml").write_text('model = "gpt-6.2-sol"\n', encoding="utf-8")
        (em_codex / "auth.json").write_text('{"OPENAI_API_KEY":"sk-old-provider-key-999"}', encoding="utf-8")
        return oc, em_codex

    def test_reads_existing_state_and_updates_owners_without_requiring_secrets(self):
        with tempfile.TemporaryDirectory(prefix="emtroly-manage-") as temporary:
            temp = Path(temporary)
            home = temp / "home"
            local_app = temp / "local"
            oc, em_codex = self._create_fixture_instance(home, local_app)

            staged_manage = temp / "manage-instance.ps1"
            staged_manage.write_text(MANAGE.read_text(encoding="utf-8-sig"), encoding="utf-8-sig")

            # 1. Verify Get-EmTroLyInstalledState reads pre-filled fields accurately
            state_json = temp / "state-out.json"
            probe_ps = temp / "probe.ps1"
            probe_ps.write_text(
                "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n"
                f'. "{staged_manage}"\n'
                "$st = Get-EmTroLyInstalledState\n"
                f'[IO.File]::WriteAllText("{state_json}", ($st | ConvertTo-Json -Compress), (New-Object System.Text.UTF8Encoding($false)))\n',
                encoding="utf-8-sig",
            )
            env = {**os.environ, "USERPROFILE": str(home), "LOCALAPPDATA": str(local_app)}
            probe_res = subprocess.run(
                [SHELL, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(probe_ps)],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
            )
            self.assertEqual(probe_res.returncode, 0, (probe_res.stdout or "") + (probe_res.stderr or ""))
            state = json.loads(state_json.read_text(encoding="utf-8"))
            self.assertTrue(state["OpenClawInstalled"])
            self.assertEqual(state["AssistantName"], "Tro Ly Cu")
            self.assertEqual(state["OwnerIds"], "111111111")
            self.assertEqual(state["GroupId"], "-100111111")
            self.assertEqual(state["Addressing"], "anh - em")
            self.assertTrue(state["HasTelegramToken"])

            # 2. Update Owner ID (replacing 111111111 -> 222222222,333333333) & Model while leaving secrets BLANK
            req_file = temp / "req.json"
            status_file = temp / "status.txt"
            req_file.write_text(
                json.dumps(
                    {
                        "action": "update-config",
                        "assistant_name": "Trợ Lý Mới",
                        "base_url": "https://codex.anhlaptrinh.vn/v1",
                        "model": "GPT-6.1-terra",
                        "owner_ids": "222222222,333333333",
                        "group_id": "-100999999",
                        "gateway_port": "19789",
                        "audience": "Học viên",
                        "addressing": "thầy - bạn",
                        "style": "Thân thiện",
                        "telegram_token": "",
                        "ai_api_key": "",
                    }
                ),
                encoding="utf-8",
            )
            run_res = subprocess.run(
                [
                    SHELL,
                    "-NoLogo",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(staged_manage),
                    "-RunManageWorker",
                    "-WorkerRequestFile",
                    str(req_file),
                    "-WorkerPayloadRoot",
                    str(ROOT),
                    "-WorkerLogFile",
                    str(status_file),
                ],
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            status_text = status_file.read_text(encoding="utf-8") if status_file.exists() else ""
            self.assertEqual(run_res.returncode, 0, status_text + run_res.stdout + run_res.stderr)
            self.assertFalse(req_file.exists())
            self.assertIn("Hoàn tất:", status_text)

            updated_cfg = json.loads((oc / "openclaw.json").read_text(encoding="utf-8"))
            self.assertEqual(updated_cfg["agents"]["entries"]["main"]["name"], "Trợ Lý Mới")
            self.assertEqual(updated_cfg["agents"]["defaults"]["model"]["primary"], "customer/GPT-6.1-terra")
            self.assertEqual(
                updated_cfg["commands"]["ownerAllowFrom"],
                ["telegram:222222222", "telegram:333333333"],
            )
            self.assertNotIn("111111111", updated_cfg["channels"]["telegram"]["allowFrom"])
            self.assertIn("-100999999", updated_cfg["channels"]["telegram"]["accounts"]["emtroly"]["groups"])
            # Old secrets kept untouched because fields were left blank
            self.assertEqual(
                (oc / "telegram.token").read_text(encoding="utf-8").strip(),
                "111111:OLD_SECRET_TELEGRAM_TOKEN_123456789",
            )
            self.assertEqual(
                (oc / "member-provider.secret").read_text(encoding="utf-8").strip(),
                "sk-old-provider-key-999",
            )
            self.assertIn('model = "GPT-6.1-terra"', (em_codex / "config.toml").read_text(encoding="utf-8"))
            self.assertTrue((oc / "restarted.marker").is_file())
            self.assertEqual(len(list((oc / "backups").glob("quick-edit-*"))), 1)

            # 3. Clearing group_id to "" is allowed (Telegram Group ID is optional) and leaves groups={} with no "" key
            req_file.write_text(
                json.dumps(
                    {
                        "action": "update-config",
                        "assistant_name": "Trợ Lý Mới",
                        "base_url": "https://codex.anhlaptrinh.vn/v1",
                        "model": "GPT-6.1-terra",
                        "owner_ids": "222222222",
                        "group_id": "",
                        "gateway_port": "19789",
                        "audience": "Học viên",
                        "addressing": "thầy - bạn",
                        "style": "Thân thiện",
                        "telegram_token": "",
                        "ai_api_key": "",
                    }
                ),
                encoding="utf-8",
            )
            run_empty_grp = subprocess.run(
                [
                    SHELL,
                    "-NoLogo",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(staged_manage),
                    "-RunManageWorker",
                    "-WorkerRequestFile",
                    str(req_file),
                    "-WorkerPayloadRoot",
                    str(ROOT),
                    "-WorkerLogFile",
                    str(status_file),
                ],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            self.assertEqual(run_empty_grp.returncode, 0, (run_empty_grp.stdout or "") + (run_empty_grp.stderr or ""))
            cleared_cfg = json.loads((oc / "openclaw.json").read_text(encoding="utf-8"))
            self.assertEqual(cleared_cfg["channels"]["telegram"]["accounts"]["emtroly"]["groups"], {})
            self.assertNotIn("", cleared_cfg["channels"]["telegram"]["accounts"]["emtroly"]["groups"])
            probe_res2 = subprocess.run(
                [SHELL, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(probe_ps)],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
            )
            self.assertEqual(probe_res2.returncode, 0, (probe_res2.stdout or "") + (probe_res2.stderr or ""))
            self.assertEqual(json.loads(state_json.read_text(encoding="utf-8"))["GroupId"], "")

    def test_updates_token_and_api_key_when_provided_and_syncs_codex_auth(self):
        with tempfile.TemporaryDirectory(prefix="emtroly-manage-secrets-") as temporary:
            temp = Path(temporary)
            home = temp / "home"
            local_app = temp / "local"
            oc, em_codex = self._create_fixture_instance(home, local_app)

            staged_manage = temp / "manage-instance.ps1"
            staged_manage.write_text(MANAGE.read_text(encoding="utf-8-sig"), encoding="utf-8-sig")

            driver = temp / "driver.ps1"
            driver.write_text(
                r"""
param($ManageScript, $ReqFile, $PayloadDir, $LogFile)
function global:Invoke-RestMethod {
  param([switch]$UseBasicParsing, $Method, $Uri, $Headers, $TimeoutSec, $MaximumRedirection)
  if ($Uri -match '/getMe$') { return @{ ok = $true; result = @{ is_bot = $true; username = 'new_bot' } } }
  if ($Uri -match '/models$') { return @{ data = @(@{ id = 'gpt-6.2-astra' }) } }
  throw "unexpected-uri: $Uri"
}
& $ManageScript -RunManageWorker -WorkerRequestFile $ReqFile -WorkerPayloadRoot $PayloadDir -WorkerLogFile $LogFile
exit $LASTEXITCODE
""",
                encoding="utf-8-sig",
            )
            req_file = temp / "req.json"
            status_file = temp / "status.txt"
            new_token = "999999:NEW_TELEGRAM_BOT_TOKEN_ABCDEFGHIJKLMNOP"
            new_key = "sk-new-synced-api-key-777"
            mc_env = local_app / "EmTroLy" / "Apps" / "mc-video" / "raw-editor" / ".env"
            mc_env.parent.mkdir(parents=True, exist_ok=True)
            mc_env.write_text("PBAI_CODEX_API_KEY=sk-old-provider-key-999\nPBAI_CODEX_BASE_URL=https://codex.anhlaptrinh.vn/v1\n", encoding="utf-8")
            vf_env = oc / "video-factory" / ".env"
            vf_env.parent.mkdir(parents=True, exist_ok=True)
            vf_env.write_text("TOKEN_CODEX_API_KEY=sk-old-provider-key-999\nPEXELS_API_KEY=keep-me\n", encoding="utf-8")
            req_file.write_text(
                json.dumps(
                    {
                        "action": "update-config",
                        "assistant_name": "Bot Mới",
                        "base_url": "https://codex.anhlaptrinh.vn/v1",
                        "model": "gpt-6.2-astra",
                        "owner_ids": "555555555",
                        "group_id": "-100555555",
                        "gateway_port": "19789",
                        "audience": "",
                        "addressing": "",
                        "style": "",
                        "telegram_token": new_token,
                        "ai_api_key": new_key,
                    }
                ),
                encoding="utf-8",
            )
            env = {**os.environ, "USERPROFILE": str(home), "LOCALAPPDATA": str(local_app)}
            res = subprocess.run(
                [
                    SHELL,
                    "-NoLogo",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(driver),
                    "-ManageScript",
                    str(staged_manage),
                    "-ReqFile",
                    str(req_file),
                    "-PayloadDir",
                    str(ROOT),
                    "-LogFile",
                    str(status_file),
                ],
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertEqual((oc / "telegram.token").read_text(encoding="utf-8").strip(), new_token)
            self.assertEqual((oc / "member-provider.secret").read_text(encoding="utf-8").strip(), new_key)
            codex_auth = json.loads((em_codex / "auth.json").read_text(encoding="utf-8"))
            self.assertEqual(codex_auth["OPENAI_API_KEY"], new_key)
            self.assertIn(f"PBAI_CODEX_API_KEY={new_key}", mc_env.read_text(encoding="utf-8"))
            vf_env_txt = vf_env.read_text(encoding="utf-8")
            self.assertIn(f"TOKEN_CODEX_API_KEY={new_key}", vf_env_txt)
            self.assertIn("PEXELS_API_KEY=keep-me", vf_env_txt)

    def test_gateway_restart_does_not_deadlock_on_detached_background_daemon(self):
        with tempfile.TemporaryDirectory(prefix="emtroly-manage-daemon-") as temporary:
            temp = Path(temporary)
            home = temp / "home"
            local_app = temp / "local"
            oc, _ = self._create_fixture_instance(home, local_app)
            pid_file = oc / "dummy-daemon.pid"

            # Simulate real user-gateway.cjs spawning a long-lived background daemon on gateway restart
            (oc / "openclaw-instance.ps1").write_text(
                "if ($args[0] -eq 'gateway' -and $args[1] -eq 'restart') {\n"
                "  $p = Start-Process -FilePath (Join-Path $PSHOME 'powershell.exe') "
                "-ArgumentList '-NoLogo -NoProfile -Command Start-Sleep -Seconds 60' -WindowStyle Hidden -PassThru\n"
                f"  [IO.File]::WriteAllText('{pid_file}', [string]$p.Id)\n"
                "  exit 0\n"
                "}\n"
                "if ($args[0] -eq 'gateway' -and $args[1] -eq 'status') {\n"
                "  Write-Output '{\"ok\":true,\"plugins\":{\"loaded\":[\"zalouser\"]}}'; exit 0\n"
                "}\n"
                "exit 0\n",
                encoding="utf-8-sig",
            )
            staged_manage = temp / "manage-instance.ps1"
            staged_manage.write_text(MANAGE.read_text(encoding="utf-8-sig"), encoding="utf-8-sig")
            req_file = temp / "req.json"
            status_file = temp / "status.txt"
            req_file.write_text(json.dumps({"action": "health-restart"}), encoding="utf-8")
            env = {**os.environ, "USERPROFILE": str(home), "LOCALAPPDATA": str(local_app)}
            try:
                res = subprocess.run(
                    [
                        SHELL, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-File", str(staged_manage),
                        "-RunManageWorker",
                        "-WorkerRequestFile", str(req_file),
                        "-WorkerPayloadRoot", str(ROOT),
                        "-WorkerLogFile", str(status_file),
                    ],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=18,
                )
                status_text = status_file.read_text(encoding="utf-8") if status_file.exists() else ""
                self.assertEqual(res.returncode, 0, status_text + res.stdout + res.stderr)
                self.assertIn("Hoàn tất:", status_text)
                self.assertTrue(pid_file.is_file())
            finally:
                if pid_file.is_file():
                    try:
                        pid = int(pid_file.read_text(encoding="utf-8").strip())
                        subprocess.run(
                            ["taskkill.exe", "/PID", str(pid), "/T", "/F"],
                            capture_output=True,
                            timeout=5,
                        )
                    except Exception:
                        pass


    def test_multi_group_update_sets_require_mention_false_on_all_declared_groups(self):
        with tempfile.TemporaryDirectory(prefix="emtroly-manage-multigrp-") as temporary:
            temp = Path(temporary)
            home = temp / "home"
            local_app = temp / "local"
            oc, em_codex = self._create_fixture_instance(home, local_app)
            staged_manage = temp / "manage-instance.ps1"
            staged_manage.write_text(MANAGE.read_text(encoding="utf-8-sig"), encoding="utf-8-sig")

            req_file = temp / "req.json"
            status_file = temp / "status.txt"
            req_file.write_text(
                json.dumps(
                    {
                        "action": "update-config",
                        "assistant_name": "Em Trợ Lý",
                        "base_url": "https://codex.anhlaptrinh.vn/v1",
                        "model": "gpt-6.2-sol",
                        "owner_ids": "111111111,222222222",
                        "group_id": " -100111222 , \u2013100 333 444; -100111222 ",
                        "gateway_port": "19789",
                        "audience": "",
                        "addressing": "",
                        "style": "",
                        "telegram_token": "",
                        "ai_api_key": "",
                    }
                ),
                encoding="utf-8",
            )
            env = {**os.environ, "USERPROFILE": str(home), "LOCALAPPDATA": str(local_app)}
            res = subprocess.run(
                [
                    SHELL, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", str(staged_manage),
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
            status_text = status_file.read_text(encoding="utf-8") if status_file.exists() else ""
            self.assertEqual(res.returncode, 0, status_text + res.stdout + res.stderr)

            cfg = json.loads((oc / "openclaw.json").read_text(encoding="utf-8"))
            acc = cfg["channels"]["telegram"]["accounts"]["emtroly"]
            self.assertEqual(set(acc["groups"].keys()), {"-100111222", "-100333444"})
            for gid in ("-100111222", "-100333444"):
                self.assertEqual(acc["groups"][gid]["groupPolicy"], "allowlist")
                self.assertIs(acc["groups"][gid]["requireMention"], False)
                self.assertEqual(acc["groups"][gid]["tools"], {"allow": ["*"]})
                self.assertEqual(acc["groups"][gid]["toolsBySender"]["*"]["alsoAllow"], ["exec", "process"])
            self.assertNotIn("*", acc["groups"])

            state_json = temp / "state.json"
            res_state = subprocess.run(
                [
                    SHELL, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-Command",
                    f'. "{staged_manage}"; (Get-EmTroLyInstalledState) | ConvertTo-Json -Depth 6 | Set-Content -Path "{state_json}" -Encoding UTF8',
                ],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(res_state.returncode, 0, res_state.stdout + res_state.stderr)
            self.assertEqual(json.loads(state_json.read_text(encoding="utf-8-sig"))["GroupId"], "-100111222,-100333444")

    def test_upgrade_openclaw_handles_doctor_stderr_and_recovers_gateway_on_genuine_migration_failure(self):
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("Requires Node.js")
        with tempfile.TemporaryDirectory(prefix="emtroly-manage-upg-mig-") as temporary:
            import base64

            temp = Path(temporary)
            home = temp / "home"
            local_app = temp / "local"
            oc, _ = self._create_fixture_instance(home, local_app)

            # Downgrade fixture to 2026.11.13 so upgrade-openclaw runs against target 2026.12.12
            shutil.rmtree(oc / "runtime")
            rt_old = oc / "runtime/2026.11.13/node_modules/openclaw"
            rt_old.mkdir(parents=True)
            (rt_old / "package.json").write_text(json.dumps({"name": "openclaw", "version": "2026.11.13"}), encoding="utf-8")
            (rt_old / "openclaw.mjs").write_text("console.log('OpenClaw 2026.11.13');\n", encoding="utf-8")
            (oc / "user-gateway.cjs").write_text("// user gateway\n", encoding="utf-8")
            (oc / "installer-instance.json").write_text(
                json.dumps({"root": str(oc), "profile": "member-emtroly", "cli_entry": str(rt_old / "openclaw.mjs"), "port": 19789, "mode": "user"}),
                encoding="utf-8",
            )
            gw_events = temp / "gw-events.log"
            (oc / "openclaw-instance.ps1").write_text(
                f"Add-Content -LiteralPath '{gw_events}' -Value ($args -join ' ')\nexit 0\n",
                encoding="utf-8-sig",
            )

            payload = temp / "payload"
            (payload / "windows-installer").mkdir(parents=True)
            (payload / "native").mkdir(parents=True)
            shutil.copy2(ROOT / "MANIFEST.txt", payload / "MANIFEST.txt")
            for name in ("validation.ps1", "codex-cli.ps1", "auto-heal-codex.ps1", "wizard-helpers.ps1", "manage-instance.ps1"):
                shutil.copy2(ROOT / "windows-installer" / name, payload / "windows-installer" / name)

            fail_flag = temp / "force-doctor-fail.flag"
            fail_flag.write_text("1", encoding="utf-8")
            new_cli_js = (
                "import fs from 'fs';\n"
                "const args = process.argv.slice(2);\n"
                "if (args[0] === 'doctor') {\n"
                "  process.stderr.write('Doctor: startup\\nDoctor: database migrations\\n');\n"
                f"  if (fs.existsSync({json.dumps(str(fail_flag))})) {{\n"
                "    fs.writeFileSync(process.env.OPENCLAW_CONFIG_PATH, '{\"corrupted\":true}');\n"
                "    process.stderr.write('Doctor blocked; required repairs remain incomplete. token=111111:OLD_SECRET_TELEGRAM_TOKEN_123456789 key=sk-old-provider-key-999\\n');\n"
                "    process.exit(1);\n"
                "  }\n"
                "  console.log('Upgraded agent database schema v42 -> v43.\\nDoctor complete.');\n"
                "  process.exit(0);\n"
                "}\n"
                "process.exit(0);\n"
            )
            b64_js = base64.b64encode(new_cli_js.encode("utf-8")).decode("ascii")
            (payload / "native/openclaw-npm.ps1").write_text(
                f"function Invoke-OpenClawNpmInstall {{ param([string]$RuntimeDir,[string]$OpenClawRoot,[string]$OpenClawVersion,[string]$LogsDir,[string]$NpmCacheRoot,[string]$PayloadRoot,[scriptblock]$StatusCallback,[scriptblock]$LogCallback)\n"
                f"  $modDir = Join-Path $RuntimeDir 'node_modules\\openclaw'\n"
                f"  $binDir = Join-Path $RuntimeDir 'node_modules\\.bin'\n"
                f"  New-Item -ItemType Directory -Force -Path $modDir, $binDir | Out-Null\n"
                f"  [IO.File]::WriteAllText((Join-Path $modDir 'package.json'), '{{\"name\":\"openclaw\",\"version\":\"2026.12.12\"}}')\n"
                f"  [IO.File]::WriteAllText((Join-Path $modDir 'openclaw.mjs'), [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{b64_js}')))\n"
                f"  [IO.File]::WriteAllText((Join-Path $binDir 'openclaw.cmd'), '@echo off')\n"
                f"  return [pscustomobject]@{{ UsedNodeExe = '{node_bin}' }}\n"
                f"}}\n",
                encoding="utf-8-sig",
            )

            env = {
                **os.environ,
                "USERPROFILE": str(home),
                "LOCALAPPDATA": str(local_app),
                "EMTROLY_SKIP_PROCESS_SWEEP": "1",
            }

            # Case 1: Genuine doctor --fix failure restores config, clears stop sentinel, restarts old gateway, and redacts secrets in .diag.json
            req_file = temp / "req1.json"
            status_file = temp / "status1.txt"
            req_file.write_text(json.dumps({"action": "upgrade-openclaw"}), encoding="utf-8")
            res_fail = subprocess.run(
                [
                    SHELL, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", str(payload / "windows-installer/manage-instance.ps1"),
                    "-RunManageWorker",
                    "-WorkerRequestFile", str(req_file),
                    "-WorkerPayloadRoot", str(payload),
                    "-WorkerLogFile", str(status_file),
                ],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            self.assertEqual(res_fail.returncode, 1)
            self.assertFalse((oc / "user-gateway.stop").exists())
            restored_cfg = json.loads((oc / "openclaw.json").read_text(encoding="utf-8"))
            self.assertIn("channels", restored_cfg)
            self.assertNotIn("corrupted", restored_cfg)
            events_txt = gw_events.read_text(encoding="utf-8")
            self.assertIn("gateway stop", events_txt)
            self.assertIn("gateway restart", events_txt)
            diag = json.loads(Path(f"{status_file}.diag.json").read_text(encoding="utf-8"))
            self.assertEqual(diag["code"], "openclaw-state-migration-failed")
            self.assertIn("Doctor blocked", diag["technicalDetail"])
            self.assertNotIn("OLD_SECRET_TELEGRAM_TOKEN", diag["technicalDetail"])
            self.assertNotIn("sk-old-provider-key-999", diag["technicalDetail"])

            # Case 2: Doctor writes progress lines to stderr and exits 0 -> upgrade succeeds cleanly!
            fail_flag.unlink()
            req_file2 = temp / "req2.json"
            status_file2 = temp / "status2.txt"
            req_file2.write_text(json.dumps({"action": "upgrade-openclaw"}), encoding="utf-8")
            res_ok = subprocess.run(
                [
                    SHELL, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", str(payload / "windows-installer/manage-instance.ps1"),
                    "-RunManageWorker",
                    "-WorkerRequestFile", str(req_file2),
                    "-WorkerPayloadRoot", str(payload),
                    "-WorkerLogFile", str(status_file2),
                ],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            status2_txt = status_file2.read_text(encoding="utf-8") if status_file2.exists() else ""
            self.assertEqual(res_ok.returncode, 0, status2_txt + res_ok.stdout + res_ok.stderr)
            self.assertIn("Hoàn tất:", status2_txt)
            self.assertFalse((oc / "user-gateway.stop").exists())
            self.assertTrue((oc / "logs/upgrade-doctor-latest.log").is_file())
            inst_after = json.loads((oc / "installer-instance.json").read_text(encoding="utf-8"))
            self.assertIn("2026.12.12", inst_after["cli_entry"])

    def test_multi_owner_five_layers_and_zalo_co_owners_preserved_across_updates(self):
        with tempfile.TemporaryDirectory(prefix="emtroly-multi-owner-") as temporary:
            temp = Path(temporary)
            home = temp / "home"
            local_app = temp / "local"
            oc, _ = self._create_fixture_instance(home, local_app)

            # Seed an existing Zalo Personal owner before running GUI update-config with 2 Telegram owners
            cfg0 = json.loads((oc / "openclaw.json").read_text(encoding="utf-8"))
            cfg0["commands"]["ownerAllowFrom"] = ["telegram:111111111", "zalouser:84901234567"]
            (oc / "openclaw.json").write_text(json.dumps(cfg0, indent=2), encoding="utf-8")

            staged_manage = temp / "manage-instance.ps1"
            staged_manage.write_text(MANAGE.read_text(encoding="utf-8-sig"), encoding="utf-8-sig")
            req_file = temp / "req.json"
            status_file = temp / "status.txt"
            req_file.write_text(
                json.dumps(
                    {
                        "action": "update-config",
                        "assistant_name": "Em Trợ Lý Đa Chủ Sở Hữu",
                        "base_url": "https://codex.anhlaptrinh.vn/v1",
                        "model": "gpt-6.2-sol",
                        "owner_ids": "222222222,333333333",
                        "group_id": "",
                        "gateway_port": "19789",
                        "audience": "",
                        "addressing": "",
                        "style": "",
                        "telegram_token": "",
                        "ai_api_key": "",
                    }
                ),
                encoding="utf-8",
            )
            env = {**os.environ, "USERPROFILE": str(home), "LOCALAPPDATA": str(local_app)}
            res = subprocess.run(
                [
                    SHELL, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", str(staged_manage),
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
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            cfg = json.loads((oc / "openclaw.json").read_text(encoding="utf-8"))
            self.assertEqual(
                cfg["commands"]["ownerAllowFrom"],
                ["telegram:222222222", "telegram:333333333", "zalouser:84901234567"],
            )
            self.assertEqual(cfg["tools"]["elevated"]["allowFrom"]["telegram"], ["222222222", "333333333"])
            self.assertEqual(cfg["tools"]["elevated"]["allowFrom"]["zalouser"], ["84901234567"])
            tbs = cfg["agents"]["entries"]["main"]["tools"]["toolsBySender"]
            for tg_id in ("222222222", "333333333"):
                self.assertEqual(tbs[f"id:{tg_id}"], {})
                self.assertEqual(tbs[f"channel:telegram:{tg_id}"], {})
            self.assertEqual(tbs["id:84901234567"], {})
            self.assertEqual(tbs["channel:zalouser:84901234567"], {})
            self.assertNotIn("id:111111111", tbs)
            self.assertNotIn("channel:telegram:111111111", tbs)
            self.assertEqual(cfg["gateway"]["auth"], {"mode": "token", "token": "emtroly"})

    def test_telegramless_instance_updates_model_and_enforces_emtroly_gateway_token(self):
        with tempfile.TemporaryDirectory(prefix="emtroly-manage-notg-") as temporary:
            temp = Path(temporary)
            home = temp / "home"
            local_app = temp / "local"
            oc, em_codex = self._create_fixture_instance(home, local_app)

            # Convert fixture into a Telegram-less OpenClaw instance
            (oc / "telegram.token").unlink()
            notg_cfg = json.loads((oc / "openclaw.json").read_text(encoding="utf-8"))
            notg_cfg.pop("channels", None)
            notg_cfg.pop("bindings", None)
            notg_cfg.pop("approvals", None)
            notg_cfg.pop("commands", None)
            notg_cfg["gateway"] = {"mode": "local", "bind": "loopback", "port": 19789, "auth": {"mode": "token", "token": "emtroly"}}
            (oc / "openclaw.json").write_text(json.dumps(notg_cfg, indent=2), encoding="utf-8")

            staged_manage = temp / "manage-instance.ps1"
            staged_manage.write_text(MANAGE.read_text(encoding="utf-8-sig"), encoding="utf-8-sig")
            req_file = temp / "req.json"
            status_file = temp / "status.txt"
            req_file.write_text(
                json.dumps(
                    {
                        "action": "update-config",
                        "assistant_name": "Em Trợ Lý Local",
                        "base_url": "https://codex.anhlaptrinh.vn/v1",
                        "model": "gpt-6.2-astra",
                        "owner_ids": "",
                        "group_id": "",
                        "gateway_port": "19789",
                        "audience": "Cá nhân",
                        "addressing": "anh - em",
                        "style": "Rõ ràng",
                        "telegram_token": "",
                        "ai_api_key": "",
                    }
                ),
                encoding="utf-8",
            )
            env = {**os.environ, "USERPROFILE": str(home), "LOCALAPPDATA": str(local_app)}
            res = subprocess.run(
                [
                    SHELL, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", str(staged_manage),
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
            status_text = status_file.read_text(encoding="utf-8") if status_file.exists() else ""
            self.assertEqual(res.returncode, 0, status_text + res.stdout + res.stderr)
            self.assertIn("Hoàn tất:", status_text)

            updated_cfg = json.loads((oc / "openclaw.json").read_text(encoding="utf-8"))
            self.assertEqual(updated_cfg["gateway"]["auth"], {"mode": "token", "token": "emtroly"})
            self.assertEqual(updated_cfg["agents"]["entries"]["main"]["name"], "Em Trợ Lý Local")
            self.assertEqual(updated_cfg["agents"]["defaults"]["model"]["primary"], "customer/gpt-6.2-astra")
            self.assertNotIn("telegram", updated_cfg.get("channels", {}))
            self.assertFalse((oc / "telegram.token").exists())


if __name__ == "__main__":
    unittest.main()
