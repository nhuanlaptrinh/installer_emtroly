import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


RELEASE = Path(__file__).resolve().parents[1]


def _resolve_powershell():
    configured = os.environ.get("PWSH")
    if configured:
        return configured
    if os.name == "nt":
        system_powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        if system_powershell.is_file():
            return str(system_powershell)
    return shutil.which("pwsh")


PWSH = _resolve_powershell()
TOKEN = "123456:TEST_TELEGRAM_TOKEN_1234567890"
API_KEY = "unit-test-private-api-key"

DRIVER = r"""
param($Runner, $Settings, $Payload, $Log)
function global:Invoke-RestMethod {
    param([switch]$UseBasicParsing, $Method, $Uri, $Headers, $TimeoutSec, $MaximumRedirection, $ContentType, $Body)
    if ($MaximumRedirection -ne 0) { throw 'unexpected-redirect-policy' }
    if ($Uri -eq 'https://provider.example/v1/models') {
        if ($env:TEST_MODE -eq 'missing-model') { return @{ data = @(@{ id = 'different-model' }) } }
        return @{ data = @(@{ id = 'GPT-6.2-SOL' }) }
    }
    if ($Uri -match '^https://api\.telegram\.org/bot') {
        if ($env:EXPECT_NO_TELEGRAM -eq '1') { throw 'unexpected-telegram-call-when-optional' }
        if ($Uri -match '/getMe$') { return @{ ok = $true; result = @{ is_bot = $true } } }
        if ($Uri -match '/getMyCommands$') {
            if (-not (Test-Path -LiteralPath (Join-Path $env:USERPROFILE 'cli-verified'))) { throw 'menu-before-path-check' }
            if ($env:TEST_MODE -in @('missing-menu','menu-write-error') -and -not $global:menuUpdated) {
                return @{ ok = $true; result = @(@{command='help'; description='Help'}) }
            }
            return @{ ok = $true; result = @(
                @{ command = 'zaloqr'; description = 'Tao QR dang nhap Zalo' },
                @{ command = 'zalostatus'; description = 'Kiem tra trang thai Zalo' }
            ) }
        }
        if ($Uri -match '/setMyCommands$') {
            if ($env:TEST_MODE -ne 'missing-menu') { throw 'unexpected-menu-write' }
            $names = @(($Body | ConvertFrom-Json).commands.command)
            foreach ($name in @('help','zaloqr','zalostatus')) { if ($name -notin $names) { throw 'incomplete-menu' } }
            $global:menuUpdated = $true
            return @{ ok = $true; result = $true }
        }
        if ($Uri -match '/sendMessage$') {
            $rawJson = if ($Body -is [byte[]]) { [Text.Encoding]::UTF8.GetString($Body) } else { [string]$Body }
            [IO.File]::AppendAllText((Join-Path $env:USERPROFILE 'telegram-notices.jsonl'), ($rawJson + "`n"), (New-Object Text.UTF8Encoding($false)))
            return @{ ok = $true; result = @{ message_id = 1001 } }
        }
        throw 'unexpected-telegram-method'
    }
    throw 'unexpected-uri'
}
& $Runner -SettingsFile $Settings -PayloadRoot $Payload -LogFile $Log
exit $LASTEXITCODE
"""

FAKE_INSTALLER = r"""
param($Name, $OwnerIds, $GroupId, $AssistantName, $BaseUrl, $Model, $Profile,
      $Modules, $QrOwnerId, $OpenClawVersion, $InstallMode, $InstallRoot, $GatewayPort,
      $Audience, $Addressing, $Style, [switch]$UserInstall, $CredentialData)
$expectedProfile = if ([bool]$CredentialData.configure_zalo) { 'installer-basic' } else { 'installer-core' }
if (-not $UserInstall -or $InstallMode -ne 'new' -or $Model -cne 'GPT-6.2-SOL' -or $Profile -cne $expectedProfile) { throw 'invalid-installer-arguments' }
if ($OwnerIds -ne $CredentialData.owner_ids) { throw 'invalid-owner-arguments' }
if ([bool]$CredentialData.configure_zalo) {
    if ($Modules.Count -ne 1 -or $Modules[0] -ne 'zalo-qr-basic' -or $QrOwnerId -ne $CredentialData.qr_owner_id) { throw 'invalid-zalo-arguments' }
} elseif ($Modules.Count -ne 0) { throw 'unexpected-zalo-module' }
if ($CredentialData.ai_api_key -ne $env:TEST_API_KEY) { throw 'invalid-credential-handoff' }
if ($env:EXPECT_NO_TELEGRAM -eq '1') {
    if (-not [string]::IsNullOrWhiteSpace([string]$CredentialData.telegram_token)) { throw 'expected-empty-telegram-token' }
} elseif ($CredentialData.telegram_token -ne $env:TEST_TOKEN) {
    throw 'invalid-credential-handoff'
}
if ($env:TEST_MODE -eq 'zalo-stage-error') {
    [IO.File]::WriteAllText($env:MEMBER_INSTALL_ZALO_STAGE_FILE, 'qr-install')
    throw 'fixture-private-error'
}
if ($env:TEST_MODE -eq 'zalo-detail-error') {
    [IO.File]::WriteAllText($env:MEMBER_INSTALL_ZALO_STAGE_FILE, 'plugin-enable')
    [IO.File]::WriteAllText(($env:MEMBER_INSTALL_ZALO_STAGE_FILE + '.detail'), 'approval-required')
    throw 'fixture-private-error'
}
if ($env:TEST_MODE -eq 'zalo-unsafe-detail') {
    [IO.File]::WriteAllText($env:MEMBER_INSTALL_ZALO_STAGE_FILE, 'plugin-enable')
    [IO.File]::WriteAllText(($env:MEMBER_INSTALL_ZALO_STAGE_FILE + '.detail'), 'fixture-private-error')
    throw 'fixture-private-error'
}
$root = Join-Path $env:USERPROFILE 'openclaw'
if ($InstallRoot -ne $root) { throw 'invalid-install-root' }
foreach ($item in @('openclaw.json', 'installer-instance.json', 'openclaw-instance.ps1', 'windows-cli.json',
    'workspace\skills\openclaw-telegram-zalo-qr-delivery\SKILL.md',
    'workspace\skills\telegram-zalo-owner-login\SKILL.md',
    'workspace\skills\core-openclaw-zalo\SKILL.md',
    'workspace\skills\openclaw-zalo-qr-login\SKILL.md',
    'workspace\skills\core-openclaw-telegram\SKILL.md',
    'workspace\skills\cap-full-quyen-telegram-openclaw\SKILL.md',
    'workspace\skills\reliable-media-delivery\SKILL.md',
    'workspace\skills\imagegen\SKILL.md',
    'workspace\skills\core-openclaw-media\SKILL.md',
    'workspace\skills\openclaw-docx-reader\SKILL.md',
    'workspace\skills\openclaw-python-docx-telegram\SKILL.md')) {
    $path = Join-Path $root $item
    New-Item -ItemType Directory -Path (Split-Path -Parent $path) -Force | Out-Null
    [IO.File]::WriteAllText($path, 'fixture')
}
$owners = @($OwnerIds -split ',' | Where-Object { $_ })
$exec = @{ host = 'gateway'; mode = 'full'; strictInlineEval = $false }
$hasTgFake = (-not [string]::IsNullOrWhiteSpace([string]$CredentialData.telegram_token))
$config = @{
    gateway = @{ mode = 'local'; bind = 'loopback'; port = 19789; auth = @{ mode = 'token'; token = 'emtroly' } }
    tools = @{ exec = $exec }
    agents = @{ entries = @{ main = @{ tools = @{ exec = $exec.Clone() } } } }
}
if ($hasTgFake) {
    $targets = @($owners | ForEach-Object { @{ channel = 'telegram'; accountId = $Name; to = $_ } })
    $config.commands = @{ ownerAllowFrom = @($owners | ForEach-Object { "telegram:$_" }) }
    $config.channels = @{ telegram = @{
        allowFrom = $owners; execApprovals = @{ approvers = $owners }
        accounts = @{ $Name = @{ allowFrom = $owners; execApprovals = @{ approvers = $owners } } }
    } }
    $config.approvals = @{
        exec = @{ enabled = $true; mode = 'targets'; agentFilter = @('main'); targets = $targets }
        plugin = @{ enabled = $true; mode = 'targets'; agentFilter = @('main'); targets = $targets }
    }
    $config.bindings = @(@{ agentId = 'main'; match = @{ channel = 'telegram'; accountId = $Name } })
}
switch ($env:TEST_MODE) {
    'missing-owner' { $config.commands.ownerAllowFrom = @("telegram:$($owners[0])") }
    'missing-approver' { $config.channels.telegram.accounts[$Name].execApprovals.approvers = @($owners[0]) }
    'missing-plugin-target' { $config.approvals.plugin.targets = @($targets[0]) }
    'bad-binding' { $config.bindings[0].agentId = 'other' }
    'bad-exec' { $config.agents.entries.main.tools.exec.mode = 'auto' }
}
[IO.File]::WriteAllText((Join-Path $root 'openclaw.json'), ($config | ConvertTo-Json -Depth 20))
$runtime = Join-Path $root 'runtime\2026.12.12\node_modules\openclaw'
New-Item -ItemType Directory -Path $runtime -Force | Out-Null
[IO.File]::WriteAllText((Join-Path $runtime 'openclaw.mjs'), @'
const args = process.argv.slice(2);
if (args[0] === '--version') console.log('OpenClaw 2026.12.12 (fixture)');
else if (args[0] === 'approvals') console.log(JSON.stringify({file:{agents:{main:{security:'full',ask:'off',askFallback:process.env.TEST_MODE === 'bad-fallback' ? 'deny' : 'full'}}}}));
else if (args[0] === 'gateway' && args[1] === 'health') console.log(JSON.stringify({ok:true,plugins:{loaded:[
  ...(process.env.TEST_MODE === 'gateway-missing-zalouser' || process.env.TEST_MODE === 'missing-zalouser' || process.env.TEST_MODE === 'missing-zalo-plugin' ? [] : ['zalouser']),
  ...(process.env.TEST_MODE === 'gateway-missing-zaloqr' ? [] : ['telegram-zalo-owner-login'])
]}}));
else if (args[0] === 'plugins' && args[1] === 'list') console.log(JSON.stringify({plugins:[
  ...(process.env.TEST_MODE === 'missing-zalouser' ? [] : [{id:'zalouser',status:'loaded',enabled:true}]),
  ...(process.env.TEST_MODE === 'missing-zalo-plugin' ? [] : [{id:'telegram-zalo-owner-login',status:'loaded',enabled:true}])
]}));
else if (args[0] === 'plugins' && args[1] === 'inspect') console.log(JSON.stringify({plugin:{status:'loaded',enabled:true,toolNames:['telegram_zalo_login_qr']},commands:process.env.TEST_MODE === 'missing-zaloqr-command' ? [] : process.env.TEST_MODE === 'missing-zalostatus-command' ? ['zaloqr'] : ['zaloqr','zalostatus']}));
else process.exit(2);
'@)
$manifest = @{ profile = 'member-fixture' } | ConvertTo-Json
[IO.File]::WriteAllText((Join-Path $root 'installer-instance.json'), $manifest)
$global:LASTEXITCODE = 0
"""


@unittest.skipUnless(PWSH, "PowerShell is unavailable")
class RunnerTests(unittest.TestCase):
    def execute(self, mode="success", overrides=None, retry=False):
        with tempfile.TemporaryDirectory(prefix="member-wizard-test-") as temporary:
            root = Path(temporary)
            payload = root / "payload"
            (payload / "windows-installer").mkdir(parents=True)
            shutil.copy2(RELEASE / "windows-installer/validation.ps1", payload / "windows-installer")
            (payload / "windows-installer/verify-openclaw-command.ps1").write_text(
                "if ($env:TEST_MODE -eq 'cli-conflict') { exit 11 }; "
                "if ($env:TEST_MODE -eq 'cli-path') { exit 12 }; "
                "if ($env:TEST_MODE -eq 'cli-version') { exit 13 }; "
                "if ($env:TEST_MODE -eq 'cli-status') { exit 14 }; "
                "[IO.File]::WriteAllText((Join-Path $env:USERPROFILE 'cli-verified'), 'ok'); exit 0", encoding="utf-8")
            (payload / "windows-installer/install-antigravity-codex.ps1").write_text(
                "param($Settings, $StatusFile, [switch]$CheckOnly)\n"
                "if ($Settings.ai_api_key -ne $env:TEST_API_KEY) { throw 'fixture-private-error' }\n"
                "if ($env:EDITOR_ONLY_RETRY -ne '1' -and (Test-Path -LiteralPath (Join-Path $env:USERPROFILE 'openclaw/openclaw.json'))) { throw 'bot-installed-before-editor' }\n"
                "if ($env:EDITOR_ONLY_RETRY -eq '1' -and -not (Test-Path -LiteralPath (Join-Path $env:USERPROFILE 'openclaw/installer-codex-pending.json'))) { throw 'missing-pending-editor-job' }\n"
                "if ($env:TEST_MODE -eq 'editor-existing') { throw 'editor-data-exists' }\n"
                "if (-not $CheckOnly -and $env:TEST_MODE -eq 'editor-failure') { throw 'editor-codex-probe-failed' }\n"
                "if (-not $CheckOnly -and $env:TEST_MODE -eq 'editor-activation-failure') { throw 'editor-activation-failed' }\n"
                "if (-not $CheckOnly) { [IO.File]::WriteAllText((Join-Path $env:USERPROFILE 'editor-verified'), 'ok') }\n",
                encoding="utf-8")
            (payload / "install-native-windows.ps1").write_text(FAKE_INSTALLER, encoding="utf-8")
            driver = root / "driver.ps1"
            driver.write_text(DRIVER, encoding="utf-8")
            settings = {
                "member": "fixture", "assistant_name": "Fixture", "base_url": "https://provider.example/v1",
                "model": "gpt-6.2-sol", "owner_ids": "123456789,987654321", "group_id": "-1001234567890",
                "gateway_port": "0", "audience": "", "addressing": "", "style": "",
                "accept_full_access": True, "configure_zalo": True, "qr_owner_id": "123456789",
                "telegram_token": TOKEN, "ai_api_key": API_KEY,
            }
            settings.update(overrides or {})
            if settings.get("skip_editor"):
                (payload / "windows-installer/install-antigravity-codex.ps1").unlink()
            secret_file = root / "settings.json"
            secret_file.write_text(json.dumps(settings), encoding="utf-8")
            log = root / "status.txt"
            user_home = root / "home"
            user_home.mkdir()
            local_app = root / "local"
            local_app.mkdir()
            if mode == "existing-root":
                existing = user_home / "openclaw"
                existing.mkdir()
                (existing / "user-data.txt").write_text("do-not-overwrite", encoding="utf-8")
            if mode == "incomplete-foreign":
                existing = user_home / "openclaw"
                existing.mkdir()
                (existing / "openclaw.json").write_text("{}", encoding="utf-8")
                (existing / "user-data.txt").write_text("do-not-overwrite", encoding="utf-8")
            if mode == "external-dot-openclaw":
                foreign = user_home / ".openclaw"
                foreign.mkdir()
                (foreign / "openclaw.json").write_text("{}", encoding="utf-8")
            clean_path = os.pathsep.join(
                p
                for p in os.environ.get("PATH", "").split(os.pathsep)
                if p
                and not (Path(p) / "openclaw.cmd").exists()
                and not (Path(p) / "openclaw.exe").exists()
                and not (Path(p) / "openclaw.ps1").exists()
            )
            environment = {**os.environ, "PATH": clean_path, "USERPROFILE": str(user_home), "LOCALAPPDATA": str(local_app),
                           "TEST_MODE": mode, "TEST_TOKEN": TOKEN, "TEST_API_KEY": API_KEY,
                           "EXPECT_NO_TELEGRAM": "1" if not str(settings.get("telegram_token", "")).strip() else "0"}
            process = subprocess.run(
                [PWSH, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(driver),
                 "-Runner", str(RELEASE / "windows-installer/run-native-install.ps1"),
                 "-Settings", str(secret_file), "-Payload", str(payload), "-Log", str(log)],
                env=environment, capture_output=True, text=True, timeout=30,
            )
            if retry:
                self.assertEqual(process.returncode, 3)
                pending = user_home / "openclaw/installer-codex-pending.json"
                self.assertEqual(set(json.loads(pending.read_text())), {"id", "model"})
                (payload / "install-native-windows.ps1").unlink()
                secret_file.write_text(json.dumps({"ai_api_key": API_KEY}))
                proc_args = [PWSH, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(RELEASE / "windows-installer/run-native-install.ps1"),
                             "-SettingsFile", str(secret_file), "-PayloadRoot", str(payload), "-LogFile", str(log), "-EditorOnly"]
                process = subprocess.run(proc_args, env={**environment, "TEST_MODE": "success", "EDITOR_ONLY_RETRY": "1"},
                                         capture_output=True, text=True, timeout=30)
                self.assertFalse(pending.exists(), log.read_text(encoding="utf-8"))
            text = (log.read_text(encoding="utf-8") if log.exists() else "") + process.stdout + process.stderr
            self.assertNotIn(TOKEN, text)
            self.assertNotIn(API_KEY, text)
            self.assertFalse(secret_file.exists())
            if mode in {"existing-root", "incomplete-foreign"}:
                self.assertEqual((user_home / "openclaw" / "user-data.txt").read_text(), "do-not-overwrite")
            notices_file = user_home / "telegram-notices.jsonl"
            notices = (
                [json.loads(line) for line in notices_file.read_text(encoding="utf-8").splitlines() if line.strip()]
                if notices_file.is_file()
                else []
            )
            self._last_notices = notices
            return process.returncode, text, (user_home / "openclaw").exists()

    def test_retry_after_editor_failure_does_not_need_bot_token_or_installer(self):
        code, text, created = self.execute("editor-failure", retry=True)
        self.assertEqual(code, 0, text)
        self.assertTrue(created)
        self.assertIn("Hoàn tất", text)

    def test_success_passes_credentials_in_memory_and_verifies_artifacts(self):
        code, text, created = self.execute()
        self.assertEqual(code, 0, text)
        self.assertTrue(created)
        self.assertIn("Hoàn tất", text)
        self.assertEqual([n["chat_id"] for n in self._last_notices], ["123456789", "987654321"])
        for notice in self._last_notices:
            self.assertIn("đã cài xong, xin mời sử dụng", notice["text"])

    def test_skip_editor_requires_no_editor_module_but_still_verifies_openclaw(self):
        code, text, created = self.execute(overrides={"skip_editor": True})
        self.assertEqual(code, 0, text)
        self.assertTrue(created)
        self.assertIn("/zaloqr", text)
        self.assertNotIn("Codex", text)
        code, text, _ = self.execute("missing-zaloqr-command", overrides={"skip_editor": True})
        self.assertNotEqual(code, 0)
        self.assertNotIn("Hoàn tất", text)

    def test_existing_openclaw_directory_is_never_overwritten(self):
        code, text, created = self.execute("existing-root")
        self.assertNotEqual(code, 0)
        self.assertTrue(created)
        self.assertNotIn("Hoàn tất", text)

    def test_incomplete_openclaw_with_foreign_file_never_reports_success(self):
        code, text, created = self.execute("incomplete-foreign")
        self.assertNotEqual(code, 0)
        self.assertTrue(created)
        self.assertNotIn("Hoàn tất", text)

    def test_foreign_dot_openclaw_does_not_skip_emtroly_install(self):
        code, text, created = self.execute("external-dot-openclaw")
        self.assertEqual(code, 0, text)
        self.assertTrue(created)
        self.assertIn("Hoàn tất", text)

    def test_command_probe_failures_never_report_success(self):
        for mode in ("cli-conflict", "cli-path", "cli-version", "cli-status"):
            with self.subTest(mode=mode):
                code, text, created = self.execute(mode)
                self.assertNotEqual(code, 0)
                self.assertTrue(created)
                self.assertNotIn("Hoàn tất", text)

    def test_editor_failure_reports_working_bot(self):
        for mode in ("editor-failure", "editor-activation-failure"):
            with self.subTest(mode=mode):
                code, text, created = self.execute(mode)
                self.assertEqual(code, 3, text)
                self.assertTrue(created)
                self.assertIn("Trợ lý đã sẵn sàng", text)
                self.assertNotIn("Hoàn tất", text)
                self.assertIn("Codex", text)

    def test_missing_telegram_menu_is_repaired_and_verified(self):
        code, text, created = self.execute("missing-menu")
        self.assertEqual(code, 0, text)
        self.assertTrue(created)
        code, text, created = self.execute("menu-write-error")
        self.assertNotEqual(code, 0)
        self.assertNotIn("Hoàn tất", text)
        self.assertIn("telegram-command-menu-not-registered", text)

    def test_editor_conflict_preserves_verified_openclaw(self):
        code, text, created = self.execute("editor-existing")
        self.assertEqual(code, 3, text)
        self.assertTrue(created)
        self.assertNotIn("Hoàn tất", text)

    def test_reports_only_safe_zalo_stage_on_failure(self):
        code, text, created = self.execute("zalo-stage-error")
        self.assertNotEqual(code, 0)
        self.assertFalse(created)
        self.assertIn("qr-install", text)
        self.assertNotIn("fixture-private-error", text)

    def test_zalo_detail_is_allowlisted_and_safe(self):
        code, text, created = self.execute("zalo-detail-error")
        self.assertNotEqual(code, 0)
        self.assertFalse(created)
        self.assertIn("plugin-enable", text)
        self.assertIn("approval-required", text)
        self.assertNotIn("fixture-private-error", text)
        code, text, _ = self.execute("zalo-unsafe-detail")
        self.assertNotEqual(code, 0)
        self.assertIn("plugin-enable", text)
        self.assertNotIn("fixture-private-error", text)

    def test_missing_zalo_plugin_does_not_report_success(self):
        code, text, created = self.execute("missing-zalo-plugin")
        self.assertNotEqual(code, 0)
        self.assertTrue(created)
        self.assertIn("Zalo Personal", text)
        self.assertIn("zalo-plugin-not-loaded", text)

    def test_missing_channel_or_command_never_reports_success(self):
        for mode in ("missing-zalouser", "missing-zaloqr-command", "missing-zalostatus-command", "gateway-missing-zalouser", "gateway-missing-zaloqr"):
            with self.subTest(mode=mode):
                code, text, created = self.execute(mode)
                self.assertNotEqual(code, 0)
                self.assertTrue(created)
                self.assertNotIn("Hoàn tất", text)

    def test_native_dry_run_preserves_provider_model_case(self):
        with tempfile.TemporaryDirectory(prefix="member-native-test-") as temporary:
            environment = {**os.environ, "USERPROFILE": temporary}
            process = subprocess.run(
                [PWSH, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(RELEASE / "install-native-windows.ps1"),
                 "-Name", "fixture", "-OwnerIds", "123456789", "-GroupId", "-1001234567890",
                 "-InstallMode", "new", "-UserInstall", "-DryRun", "-Model", "GPT-6.2-SOL"],
                env=environment, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
            self.assertIn("model: GPT-6.2-SOL", process.stdout)
            self.assertFalse((Path(temporary) / ".openclaw-member-fixture").exists())

    def test_provider_must_advertise_selected_model(self):
        code, text, created = self.execute("missing-model")
        self.assertNotEqual(code, 0)
        self.assertFalse(created)
        self.assertIn("không công bố mô hình", text.lower())

    def test_invalid_owner_rejected_before_network_and_install(self):
        code, text, created = self.execute(overrides={"owner_ids": "not-a-telegram-id"})
        self.assertNotEqual(code, 0)
        self.assertFalse(created)
        self.assertIn("owner ids", text.lower())

    def test_http_and_embedded_provider_credentials_rejected(self):
        for url in ("http://provider.example/v1", "https://name:password@provider.example/v1", "https://provider.example/v1?key=secret"):
            with self.subTest(url=url):
                code, text, created = self.execute(overrides={"base_url": url})
                self.assertNotEqual(code, 0)
                self.assertFalse(created)
                self.assertIn("url", text.lower())

    def test_full_access_requires_explicit_confirmation(self):
        code, text, created = self.execute(overrides={"accept_full_access": False})
        self.assertNotEqual(code, 0)
        self.assertFalse(created)
        self.assertIn("full exec", text.lower())

    def test_second_owner_can_receive_initial_qr(self):
        code, text, created = self.execute(overrides={"qr_owner_id": "987654321"})
        self.assertEqual(code, 0, text)
        self.assertTrue(created)

    def test_qr_recipient_must_be_a_configured_owner(self):
        code, text, created = self.execute(overrides={"qr_owner_id": "111111111"})
        self.assertNotEqual(code, 0)
        self.assertFalse(created)
        self.assertIn("qr owner", text.lower())

    def test_zalo_is_optional_and_can_be_unchecked_while_still_installing_everything_else(self):
        code, text, created = self.execute(overrides={"configure_zalo": False, "qr_owner_id": ""})
        self.assertEqual(code, 0, text)
        self.assertTrue(created)
        self.assertIn("Hoàn tất", text)
        self.assertIn("Codex CLI", text)
        self.assertNotIn("/zaloqr", text)

    def test_incomplete_owner_permissions_never_report_success(self):
        for mode in ("missing-owner", "missing-approver", "missing-plugin-target", "bad-binding"):
            with self.subTest(mode=mode):
                code, text, created = self.execute(mode)
                self.assertNotEqual(code, 0)
                self.assertTrue(created)
                self.assertNotIn("Hoàn tất", text)
                self.assertIn("owner ids", text.lower())

    def test_incomplete_full_exec_never_reports_success(self):
        for mode in ("bad-exec", "bad-fallback"):
            with self.subTest(mode=mode):
                code, text, created = self.execute(mode)
                self.assertNotEqual(code, 0)
                self.assertTrue(created)
                self.assertNotIn("Hoàn tất", text)
                self.assertIn("full exec", text.lower())

    def test_verifier_accepts_real_owner_and_permissions_helpers(self):
        helper_dir = RELEASE / "native/skills/tao-tro-ly-openclaw-windows-macos-linux/scripts"
        sys.path.insert(0, str(helper_dir))
        try:
            spec = importlib.util.spec_from_file_location("ensure_owner_fixture", helper_dir / "ensure_default_telegram_owner.py")
            helper = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(helper)
        finally:
            sys.path.pop(0)
        owners = ["123456789", "987654321"]
        config = {
            "channels": {"telegram": {"accounts": {"fixture": {"allowFrom": owners.copy()}}}},
            "commands": {}, "tools": {},
            "agents": {"entries": {"main": {"tools": {"exec": {}}}}},
            "bindings": [{"agentId": "main", "match": {"channel": "telegram", "accountId": "fixture"}}],
        }
        helper.merge_config(config, "fixture", ["main"], owners)
        with tempfile.TemporaryDirectory(prefix="member-real-owner-test-") as temporary:
            root = Path(temporary)
            config_path = root / "openclaw.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            finalize = subprocess.run(
                [sys.executable, str(RELEASE / "native/finalize_permissions.py"),
                 "--config", str(config_path), "--owners", ",".join(owners)],
                capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(finalize.returncode, 0, finalize.stderr)
            driver = root / "verify.ps1"
            driver.write_text(r'''
param($Validation, $ConfigPath)
. $Validation
$settings = [pscustomobject]@{ member = 'fixture'; owner_ids = '123456789,987654321' }
$config = Get-Content -LiteralPath $ConfigPath -Raw | ConvertFrom-Json
$approval = [pscustomobject]@{ file = @{ agents = @{ main = @{ security = 'full'; ask = 'off'; askFallback = 'full' } } } }
Test-MemberInstallerPermissions -Settings $settings -Config $config -ApprovalState $approval
''', encoding="utf-8")
            process = subprocess.run(
                [PWSH, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(driver),
                 "-Validation", str(RELEASE / "windows-installer/validation.ps1"),
                 "-ConfigPath", str(config_path)],
                capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)

    def test_optional_telegram_full_emtroly_and_modular_openclaw_install_with_fixed_emtroly_token(self):
        # 1. Full EmTroLy installation without Telegram (with Zalo enabled) succeeds with zero Telegram API calls
        code, text, created = self.execute(overrides={
            "telegram_token": "",
            "owner_ids": "",
            "group_id": "",
            "qr_owner_id": "",
            "gateway_token": "emtroly",
            "configure_zalo": True,
        })
        self.assertEqual(code, 0, text)
        self.assertTrue(created)
        self.assertIn("Hoàn tất", text)
        self.assertIn("Gateway Token: emtroly", text)
        self.assertEqual(self._last_notices, [])

        # 2. Modular OpenClaw-only installation without Telegram succeeds with zero Telegram API calls
        code_mod, text_mod, created_mod = self.execute(overrides={
            "components": ["openclaw"],
            "telegram_token": "",
            "owner_ids": "",
            "group_id": "",
            "qr_owner_id": "",
            "gateway_token": "emtroly",
            "configure_zalo": False,
        })
        self.assertEqual(code_mod, 0, text_mod)
        self.assertTrue(created_mod)
        self.assertIn("Hoàn tất", text_mod)
        self.assertEqual(self._last_notices, [])

        # 3. Non-emtroly gateway_token is rejected before network/install
        code_bad_gw, text_bad_gw, created_bad_gw = self.execute(overrides={
            "telegram_token": "",
            "owner_ids": "",
            "qr_owner_id": "",
            "gateway_token": "custom-other-token",
        })
        self.assertNotEqual(code_bad_gw, 0)
        self.assertFalse(created_bad_gw)
        self.assertIn("invalid-gateway-token", text_bad_gw)


if __name__ == "__main__":
    unittest.main()
