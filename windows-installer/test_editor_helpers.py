import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / 'windows-installer/install-antigravity-codex.ps1'
REPAIR = ROOT / 'windows-installer/repair-antigravity-shortcut.ps1'


def _resolve_powershell():
    configured = os.environ.get('PWSH')
    if configured:
        return configured
    if os.name == 'nt':
        system_powershell = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
        if system_powershell.is_file():
            return str(system_powershell)
    return shutil.which('pwsh')


PWSH = _resolve_powershell()


class EditorContractTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt', 'Requires Windows PowerShell and WScript.Shell')
    def test_reuses_existing_antigravity_without_reinstalling_and_installs_standard_codex_extension(self):
        with tempfile.TemporaryDirectory(prefix='emtroly-reuse-ide-') as temporary:
            temp = Path(temporary)
            staged = temp / 'install-antigravity-codex.ps1'
            text = MODULE.read_text(encoding='utf-8-sig')
            desktop = "([Environment]::GetFolderPath('Desktop'))"
            self.assertEqual(text.count(desktop), 1)
            text = text.replace(desktop, '$env:TEST_DESKTOP')
            transport = 'Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $Path -TimeoutSec 900'
            self.assertEqual(text.count(transport), 1)
            text = text.replace(transport, "[IO.File]::WriteAllText($Path, 'fixture')")
            digest = hashlib.sha256(b'fixture').hexdigest()
            text, count = re.subn(
                r"(?m)^(\$(?:ide|extension)Hash = ')[0-9a-f]{64}'$",
                lambda m: m.group(1) + digest + "'",
                text,
            )
            self.assertEqual(count, 2)
            staged.write_text(text, encoding='utf-8-sig')
            shutil.copytree(ROOT / 'windows-installer/activation-probe', temp / 'activation-probe')

            staged_repair = temp / 'repair-antigravity-shortcut.ps1'
            staged_repair.write_text(
                REPAIR.read_text(encoding='utf-8-sig').replace(desktop, '$env:TEST_DESKTOP'),
                encoding='utf-8-sig',
            )

            driver = temp / 'driver.ps1'
            driver.write_text(
                r"""
param($ModulePath, $RepairPath, $Directory)
$ErrorActionPreference = 'Stop'
$env:LOCALAPPDATA = Join-Path $Directory 'local'
$env:EMTROLY_TEST_USERPROFILE = Join-Path $Directory 'home'
$env:EMTROLY_TEST_APPDATA = Join-Path $Directory 'roaming'
$env:TEMP = Join-Path $Directory 'temp'
$env:TEST_DESKTOP = Join-Path $Directory 'desktop'
$env:ProgramFiles = Join-Path $Directory 'progfiles'
${env:ProgramFiles(x86)} = ''
$existingIde = Join-Path $env:LOCALAPPDATA 'Programs\Antigravity IDE'
foreach ($p in @($env:TEMP, $env:TEST_DESKTOP, $env:ProgramFiles, $env:EMTROLY_TEST_USERPROFILE, $env:EMTROLY_TEST_APPDATA, (Join-Path $existingIde 'bin'), (Join-Path $existingIde 'resources\app'))) {
  [void](New-Item -ItemType Directory -Force -Path $p)
}
[IO.File]::WriteAllText((Join-Path $existingIde 'Antigravity IDE.exe'), 'existing-ide-binary')
[IO.File]::WriteAllText((Join-Path $existingIde 'bin\antigravity-ide.cmd'), '@echo off')
[IO.File]::WriteAllText((Join-Path $existingIde 'resources\app\product.json'), '{"applicationName":"antigravity-ide","version":"1.109.2","ideVersion":"2.11.0","dataFolderName":".antigravity-ide"}')
[IO.File]::WriteAllText((Join-Path $existingIde 'personal-marker.txt'), 'untouched')

$global:fixtureRegistry = @()
function global:Get-ItemProperty { param($Path, $ErrorAction) return $global:fixtureRegistry }
function global:Start-Process {
  param($FilePath, $ArgumentList, $WindowStyle, [switch]$PassThru)
  if ($FilePath -match 'antigravity-ide-setup\.exe$') { throw 'should-not-download-or-run-ide-installer-when-higher-version' }
  if ($FilePath -match 'cmd\.exe$') {
    if (-not $ArgumentList.Contains((Join-Path $existingIde 'bin\antigravity-ide.cmd'))) { throw 'did-not-use-existing-ide-cli' }
    if ($ArgumentList -match '--user-data-dir' -or $ArgumentList -match '--extensions-dir') { throw 'must-not-use-isolated-flags-on-extension-install' }
    $ext = Join-Path $env:EMTROLY_TEST_USERPROFILE '.antigravity-ide\extensions\openai.chatgpt-26.51215.41732'
    [void](New-Item -ItemType Directory -Force -Path (Join-Path $ext 'bin\windows-x86_64'), (Join-Path $ext 'out'))
    [IO.File]::WriteAllText((Join-Path $ext 'package.json'), '{"publisher":"openai","name":"chatgpt","version":"26.51215.41732"}')
    [IO.File]::WriteAllText((Join-Path $ext 'bin\windows-x86_64\codex.exe'), 'fixture')
    [IO.File]::WriteAllText((Join-Path $ext 'out\extension.js'), 'const x = new DisposableStack();')
  }
  if ($FilePath -eq (Join-Path $existingIde 'Antigravity IDE.exe')) {
    [IO.File]::WriteAllText($env:EMTROLY_CODEX_ACTIVATION_MARKER, 'ok')
  }
  $proc = [pscustomobject]@{ ExitCode = 0 }
  $proc | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { param($Ms) return $true }
  return $proc
}

$settings = [pscustomobject]@{
  job_id = '0123456789abcdef0123456789abcdef'
  base_url = 'https://codex.anhlaptrinh.vn/v1'
  model = 'gpt-6.2-sol'
  ai_api_key = 'sk-reuse-fixture'
}
$status = Join-Path $Directory 'status.txt'
& $ModulePath -Settings $settings -StatusFile $status

if ([IO.File]::ReadAllText((Join-Path $existingIde 'personal-marker.txt')) -cne 'untouched') { throw 'existing-ide-modified' }
$base = Join-Path $env:LOCALAPPDATA 'EmTroLy'
if ([IO.File]::ReadAllText((Join-Path $base 'editor-app-path.txt')).Trim() -cne $existingIde) { throw 'wrong-recorded-app-path' }
$lnk = Join-Path $env:TEST_DESKTOP 'Antigravity IDE.lnk'
if (-not (Test-Path -LiteralPath $lnk)) { throw 'standard-shortcut-missing' }
if (Test-Path -LiteralPath (Join-Path $env:TEST_DESKTOP 'EmTroLy - Antigravity.lnk')) { throw 'isolated-shortcut-must-not-exist' }
if (-not (Test-Path -LiteralPath (Join-Path $env:EMTROLY_TEST_USERPROFILE '.codex\config.toml'))) { throw 'standard-dot-codex-missing' }

# Verify shortcut repair recreates standard Antigravity IDE.lnk directly pointing to Antigravity IDE.exe
Remove-Item -LiteralPath $lnk -Force
& $RepairPath
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $lnk)) { throw 'repair-failed-for-reused-ide' }
$sc = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
if ((Get-Item -LiteralPath $sc.TargetPath).FullName -ine (Get-Item -LiteralPath (Join-Path $existingIde 'Antigravity IDE.exe')).FullName -or -not [string]::IsNullOrWhiteSpace([string]$sc.Arguments)) {
  throw 'shortcut-not-pointing-directly-to-standard-exe'
}
""",
                encoding='utf-8-sig',
            )
            shell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
            res = subprocess.run(
                [
                    str(shell),
                    '-NoLogo',
                    '-NoProfile',
                    '-ExecutionPolicy',
                    'Bypass',
                    '-File',
                    str(driver),
                    '-ModulePath',
                    str(staged),
                    '-RepairPath',
                    str(staged_repair),
                    '-Directory',
                    str(temp),
                ],
                capture_output=True,
                text=True,
                timeout=45,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    @unittest.skipUnless(os.name == 'nt', 'Requires Windows PowerShell')
    def test_upgrades_older_antigravity_in_place_and_skips_when_equal_or_higher(self):
        with tempfile.TemporaryDirectory(prefix='emtroly-upg-ide-') as temporary:
            temp = Path(temporary)
            staged = temp / 'install-antigravity-codex.ps1'
            text = MODULE.read_text(encoding='utf-8-sig')
            text = text.replace("([Environment]::GetFolderPath('Desktop'))", '$env:TEST_DESKTOP')
            text = text.replace(
                'Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $Path -TimeoutSec 900',
                "[IO.File]::WriteAllText($Path, 'fixture')",
            )
            digest = hashlib.sha256(b'fixture').hexdigest()
            text, _ = re.subn(
                r"(?m)^(\$(?:ide|extension)Hash = ')[0-9a-f]{64}'$",
                lambda m: m.group(1) + digest + "'",
                text,
            )
            staged.write_text(text, encoding='utf-8-sig')
            shutil.copytree(ROOT / 'windows-installer/activation-probe', temp / 'activation-probe')

            driver = temp / 'driver.ps1'
            driver.write_text(
                r"""
param($ModulePath, $Directory)
$ErrorActionPreference = 'Stop'
$env:LOCALAPPDATA = Join-Path $Directory 'local'
$env:EMTROLY_TEST_USERPROFILE = Join-Path $Directory 'home'
$env:EMTROLY_TEST_APPDATA = Join-Path $Directory 'roaming'
$env:TEMP = Join-Path $Directory 'temp'
$env:TEST_DESKTOP = Join-Path $Directory 'desktop'
$env:ProgramFiles = ''
${env:ProgramFiles(x86)} = ''
$ideDir = Join-Path $env:LOCALAPPDATA 'Programs\Antigravity IDE'
foreach ($p in @($env:TEMP, $env:TEST_DESKTOP, $env:EMTROLY_TEST_USERPROFILE, $env:EMTROLY_TEST_APPDATA, (Join-Path $ideDir 'bin'), (Join-Path $ideDir 'resources\app'))) {
  [void](New-Item -ItemType Directory -Force -Path $p)
}
# Seed older Antigravity IDE 2.7.0 (< 2.10.0) AND Marketplace Codex Extension 26.1225.50957 (> 26.51215.41732)
[IO.File]::WriteAllText((Join-Path $ideDir 'Antigravity IDE.exe'), 'old-2.7.0')
[IO.File]::WriteAllText((Join-Path $ideDir 'bin\antigravity-ide.cmd'), '@echo off')
[IO.File]::WriteAllText((Join-Path $ideDir 'resources\app\product.json'), '{"applicationName":"antigravity-ide","version":"1.96.0","ideVersion":"2.7.0","dataFolderName":".antigravity-ide"}')

$extHigher = Join-Path $env:EMTROLY_TEST_USERPROFILE '.antigravity-ide\extensions\openai.chatgpt-26.1225.50957'
[void](New-Item -ItemType Directory -Force -Path (Join-Path $extHigher 'bin\windows-x86_64'), (Join-Path $extHigher 'out'))
[IO.File]::WriteAllText((Join-Path $extHigher 'package.json'), '{"publisher":"openai","name":"chatgpt","version":"26.1225.50957"}')
[IO.File]::WriteAllText((Join-Path $extHigher 'bin\windows-x86_64\codex.exe'), 'codex-26.1225')
[IO.File]::WriteAllText((Join-Path $extHigher 'out\extension.js'), 'const s = new DisposableStack();')

$global:setupCalls = 0
$global:fixtureRegistry = @()
function global:Get-ItemProperty { param($Path, $ErrorAction) return $global:fixtureRegistry }
function global:Get-AuthenticodeSignature { param($LiteralPath) return @{ Status = 'Valid'; SignerCertificate = @{ Subject = 'CN=Google LLC' } } }
function global:Start-Process {
  param($FilePath, $ArgumentList, $WindowStyle, [switch]$PassThru)
  if ($FilePath -match 'antigravity-ide-setup\.exe$') {
    $global:setupCalls++
    [IO.File]::WriteAllText((Join-Path $ideDir 'resources\app\product.json'), '{"applicationName":"antigravity-ide","version":"1.107.0","ideVersion":"2.10.0","dataFolderName":".antigravity-ide"}')
  }
  if ($FilePath -match 'cmd\.exe$' -and $ArgumentList -match '--install-extension') {
    throw 'must-not-downgrade-higher-codex-extension-26.1225.50957'
  }
  $proc = [pscustomobject]@{ ExitCode = 0 }
  $proc | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { param($Ms) return $true }
  return $proc
}

$settings = [pscustomobject]@{
  job_id = '0123456789abcdef0123456789abcdef'
  base_url = 'https://codex.anhlaptrinh.vn/v1'
  model = 'gpt-6.2-sol'
  ai_api_key = 'sk-upgrade-fixture'
}
$status = Join-Path $Directory 'status.txt'
& $ModulePath -Settings $settings -StatusFile $status
if ($global:setupCalls -ne 1) { throw "expected-1-ide-upgrade-call-got-$global:setupCalls" }

# Second run when IDE is now 2.10.0 -> must NOT invoke setup again!
& $ModulePath -Settings $settings -StatusFile $status -AllowUpdateExisting
if ($global:setupCalls -ne 1) { throw "expected-0-reinstall-when-already-2.10.0-got-$global:setupCalls" }
""",
                encoding='utf-8-sig',
            )
            shell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
            res = subprocess.run(
                [str(shell), '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(driver), '-ModulePath', str(staged), '-Directory', str(temp)],
                capture_output=True,
                text=True,
                timeout=45,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_component_is_packaged_and_required_for_success(self):
        build = (ROOT / 'build-windows-installer.sh').read_text(encoding='utf-8')
        runner = (ROOT / 'windows-installer/run-native-install.ps1').read_text(encoding='utf-8')
        wizard = (ROOT / 'windows-installer/wizard.ps1').read_text(encoding='utf-8')
        nsi = (ROOT / 'windows-installer/member-vps-installer.nsi').read_text(encoding='utf-8')
        self.assertIn('install-antigravity-codex.ps1', build)
        self.assertIn('activation-probe', build)
        self.assertIn('wizard.ps1', nsi)
        self.assertNotIn('repair-antigravity-shortcut.ps1', nsi)
        self.assertNotIn('repair_existing', nsi)
        self.assertIn('-EditorOnly', wizard)
        self.assertIn('$editorSettings', runner)
        self.assertIn('skip_editor = [bool]$existingEditorCheck.Checked', wizard)
        self.assertNotIn('OpenFileDialog', wizard)

    def test_standard_os_layout_and_auth_without_emtroly_isolation(self):
        script = MODULE.read_text(encoding='utf-8-sig')
        for item in (
            "$ideVersion = '2.10.0'",
            "$extensionVersion = '26.51215.41732'",
            'Resolve-LatestAntigravityIdeTarget',
            'Resolve-LatestCodexExtensionTarget',
            "Programs\\Antigravity IDE",
            ".antigravity-ide\\extensions",
            ".codex",
            "'Antigravity IDE.lnk'",
            "'chatgpt.runCodexInWindowsSubsystemForLinux'",
            'requires_openai_auth = true',
            'Get-FileHash',
            'Get-AuthenticodeSignature',
            "'editor-codex-probe-failed'",
            "'editor-activation-failed'",
            '/*__emtroly_disposable_polyfill__*/',
        ):
            self.assertIn(item, script)
        self.assertNotIn("'update.mode' = 'none'", script)
        self.assertNotIn('launch-antigravity.vbs" =', script)
        self.assertNotIn('SetEnvironmentVariable(', script)

    @unittest.skipUnless(shutil.which('node') and PWSH, 'Node.js and PowerShell are required')
    def test_disposable_stack_polyfill_prevents_error_when_global_disposable_stack_missing(self):
        with tempfile.TemporaryDirectory(prefix='emtroly-disposable-') as temporary:
            temp = Path(temporary)
            ext_dir = temp / 'extensions/openai.chatgpt-26.1120.50957'
            (ext_dir / 'out').mkdir(parents=True)
            ext_js = ext_dir / 'out/extension.js'
            ext_js.write_text(
                'function testUsing(i,l,o,n,u){if(i&&l===o){using p=n(u)}}\n'
                'async function sendMessage(){'
                '  const stack = new DisposableStack();'
                '  const events = [];'
                '  stack.defer(() => events.push("d1"));'
                '  stack.use({ [Symbol.dispose](){ events.push("d2"); } });'
                '  const moved = stack.move();'
                '  moved.dispose();'
                '  const astack = new AsyncDisposableStack();'
                '  astack.defer(async () => { events.push("ad1"); });'
                '  await astack.disposeAsync();'
                '  return events.join(",");'
                '}\n'
                'module.exports = { testUsing, sendMessage };\n',
                encoding='utf-8',
            )
            driver = temp / 'patch.ps1'
            driver.write_text(
                r"""
param($ModulePath, $ExtRoot)
$ErrorActionPreference = 'Stop'
$tokens = $null; $parseErrors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile($ModulePath, [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count) { throw 'parse-failed' }
$fn = @($ast.FindAll({ param($item) $item -is [Management.Automation.Language.FunctionDefinitionAst] -and $item.Name -eq 'Repair-CodexExtensionCompatibility' }, $true))
Invoke-Expression $fn[0].Extent.Text
Repair-CodexExtensionCompatibility -ExtensionsRoot $ExtRoot
""",
                encoding='utf-8-sig',
            )
            res_ps = subprocess.run(
                [PWSH, '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(driver), '-ModulePath', str(MODULE), '-ExtRoot', str(temp / 'extensions')],
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(res_ps.returncode, 0, res_ps.stdout + res_ps.stderr)

            # Simulate an older Electron/Node 22 host where DisposableStack & AsyncDisposableStack are undefined!
            node_check = subprocess.run(
                [
                    'node',
                    '-e',
                    'delete globalThis.DisposableStack; delete globalThis.AsyncDisposableStack; '
                    'const m = require(process.argv[1]); '
                    'let uCalled = false; m.testUsing(true, 1, 1, () => ({ [Symbol.dispose](){ uCalled = true; } }), 0); '
                    'if (!uCalled) process.exit(2); '
                    'm.sendMessage().then(r => { console.log("RESULT=" + r); if (r !== "d2,d1,ad1") process.exit(3); });',
                    str(ext_js),
                ],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(node_check.returncode, 0, node_check.stdout + node_check.stderr)
            self.assertIn('RESULT=d2,d1,ad1', node_check.stdout)

    @unittest.skipUnless(shutil.which('node'), 'Node.js is unavailable')
    def test_activation_marker_requires_an_active_codex_sidebar(self):
        probe = ROOT / 'windows-installer/activation-probe/test.js'
        with tempfile.TemporaryDirectory(prefix='emtroly-activation-') as temporary:
            temp = Path(temporary)
            mock = temp / 'node_modules/vscode'
            mock.mkdir(parents=True)
            (mock / 'index.js').write_text(
                "exports.extensions={getExtension:()=>({activate:async()=>{}})};"
                "exports.commands={getCommands:async()=>process.env.TEST_MISSING ? [] : ['chatgpt.openSidebar']};",
                encoding='utf-8',
            )
            marker = temp / 'success.txt'
            environment = dict(
                os.environ,
                NODE_PATH=str(temp / 'node_modules'),
                EMTROLY_CODEX_ACTIVATION_MARKER=str(marker),
                TEST_MISSING='1',
            )
            command = ['node', '-e', "require(process.argv[1]).run().catch(()=>process.exit(1))", str(probe)]
            failed = subprocess.run(command, env=environment, capture_output=True, timeout=30)
            self.assertNotEqual(failed.returncode, 0)
            self.assertFalse(marker.exists())
            environment.pop('TEST_MISSING')
            passed = subprocess.run(command, env=environment, capture_output=True, timeout=30)
            self.assertEqual(passed.returncode, 0)
            self.assertEqual(marker.read_text(encoding='utf-8'), 'ok')


@unittest.skipUnless(PWSH, 'PowerShell is unavailable')
class EditorPowerShellTests(unittest.TestCase):
    def test_download_verification_and_argument_quoting(self):
        with tempfile.TemporaryDirectory(prefix='emtroly-editor-unit-') as temporary:
            temp = Path(temporary)
            driver = temp / 'driver.ps1'
            driver.write_text(r'''
param($ModulePath, $Directory)
$ErrorActionPreference = 'Stop'
$tokens = $null; $parseErrors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile($ModulePath, [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count) { throw 'parse-failed' }
foreach ($name in @('Quote-Cmd', 'Get-VerifiedDownload', 'Get-EditorRegistryDirectories', 'Test-GoogleAuthenticodeSignature')) {
  $node = @($ast.FindAll({ param($item) $item -is [Management.Automation.Language.FunctionDefinitionAst] -and $item.Name -eq $name }, $true))
  if ($node.Count -ne 1) { throw 'function-not-found' }
  Invoke-Expression $node[0].Extent.Text
}
if ((Quote-Cmd 'C:\Users\Test User\file.exe') -ne '"C:\Users\Test User\file.exe"') { throw 'quote-failed' }
try { Quote-Cmd 'C:\bad%name' | Out-Null; throw 'unsafe-path-accepted' } catch {
  if ($_.Exception.Message -ne 'editor-invalid-path') { throw }
}
$source = Join-Path $Directory 'source.bin'
$target = Join-Path $Directory 'target.bin'
[IO.File]::WriteAllText($source, 'fixture')
function Invoke-WebRequest { param([switch]$UseBasicParsing, $Uri, $OutFile, $TimeoutSec) Copy-Item -LiteralPath $Uri -Destination $OutFile -Force }
$hash = (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash
Get-VerifiedDownload -Url $source -Path $target -Hash $hash
try { Get-VerifiedDownload -Url $source -Path $target -Hash ('0' * 64); throw 'bad-hash-accepted' } catch {
  if ($_.Exception.Message -ne 'editor-download-checksum') { throw }
}
$registryDirectory = Join-Path $Directory 'directory with spaces'
$entry = [pscustomobject]@{ InstallLocation = $registryDirectory; DisplayIcon = ('"' + (Join-Path $registryDirectory 'Antigravity IDE.exe') + '",0'); UninstallString = ('"' + (Join-Path $registryDirectory 'unins000.exe') + '" /SILENT') }
$directories = @(Get-EditorRegistryDirectories $entry)
if ($directories.Count -ne 1 -or $directories[0] -cne $registryDirectory) { throw 'registry-paths-not-deduplicated' }
$empty = [pscustomobject]@{ InstallLocation = ''; DisplayIcon = ''; UninstallString = '' }
if (@(Get-EditorRegistryDirectories $empty).Count -ne 0) { throw 'empty-registry-not-ambiguous' }
function global:Get-AuthenticodeSignature {
  param($LiteralPath)
  if ($LiteralPath -match 'Antigravity IDE\.exe$') { return @{ Status = 'NotSigned'; SignerCertificate = $null } }
  return @{ Status = 'Valid'; SignerCertificate = @{ Subject = 'CN=Google LLC' } }
}
if (-not (Test-GoogleAuthenticodeSignature -Path $source -ExpectedHash $hash)) { throw 'valid-signature-rejected' }
function global:Get-AuthenticodeSignature { param($LiteralPath) return @{ Status = 'Unknown'; SignerCertificate = @{ Subject = 'CN=Google LLC' } } }
if (-not (Test-GoogleAuthenticodeSignature -Path $source -ExpectedHash $hash)) { throw 'unknown-pinned-signature-rejected' }
if (Test-GoogleAuthenticodeSignature -Path $source -ExpectedHash ('0' * 64)) { throw 'unknown-wrong-hash-accepted' }
if (-not (Test-GoogleAuthenticodeSignature -Path $source -AllowUnknownWithGoogleSigner)) { throw 'unknown-installed-signature-rejected' }
function global:Get-AuthenticodeSignature { param($LiteralPath) return @{ Status = 'NotSigned'; SignerCertificate = $null } }
if (Test-GoogleAuthenticodeSignature -Path $source -ExpectedHash $hash) { throw 'unsigned-file-accepted' }
function global:Get-AuthenticodeSignature { param($LiteralPath) return @{ Status = 'Valid'; SignerCertificate = @{ Subject = 'CN=Not Google' } } }
if (Test-GoogleAuthenticodeSignature -Path $source -ExpectedHash $hash) { throw 'non-google-file-accepted' }
''', encoding='utf-8')
            result = subprocess.run(
                [PWSH, '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(driver), '-ModulePath', str(MODULE), '-Directory', str(temp)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_new_editor_preflight_distinguishes_installed_from_stale(self):
        with tempfile.TemporaryDirectory(prefix='emtroly-preflight-') as temporary:
            temp = Path(temporary)
            module = temp / 'install-antigravity-codex.ps1'
            text = MODULE.read_text(encoding='utf-8-sig')
            desktop = "([Environment]::GetFolderPath('Desktop'))"
            self.assertEqual(text.count(desktop), 1)
            module.write_text(text.replace(desktop, '$env:TEST_DESKTOP'), encoding='utf-8-sig')
            shutil.copytree(ROOT / 'windows-installer/activation-probe', temp / 'activation-probe')
            driver = temp / 'preflight.ps1'
            driver.write_text(r'''
param($ModulePath, $Directory)
$ErrorActionPreference = 'Stop'
$env:OS = 'Windows_NT'
$env:LOCALAPPDATA = Join-Path $Directory 'local'
$env:EMTROLY_TEST_USERPROFILE = Join-Path $Directory 'home'
$env:TEMP = $Directory
$env:SystemRoot = [Environment]::GetEnvironmentVariable('SystemRoot')
$env:TEST_DESKTOP = Join-Path $Directory 'desktop'
$env:ProgramFiles = ''
${env:ProgramFiles(x86)} = ''
$old = Join-Path $env:LOCALAPPDATA 'Programs\Antigravity IDE'
$selected = Join-Path $Directory 'existing\Antigravity IDE'
foreach ($path in @($old, $env:TEST_DESKTOP, $env:EMTROLY_TEST_USERPROFILE, (Join-Path $selected 'bin'), (Join-Path $selected 'resources\app'))) { [void](New-Item -ItemType Directory -Force -Path $path) }
[IO.File]::WriteAllText((Join-Path $old 'keep.txt'), 'keep')
[IO.File]::WriteAllText((Join-Path $selected 'Antigravity IDE.exe'), 'fixture')
[IO.File]::WriteAllText((Join-Path $selected 'bin\antigravity-ide.cmd'), 'fixture')
[IO.File]::WriteAllText((Join-Path $selected 'resources\app\product.json'), '{"applicationName":"antigravity-ide","version":"1.107.0","ideVersion":"2.10.0"}')
function global:Get-AuthenticodeSignature { param($LiteralPath) return @{ Status = 'Valid'; SignerCertificate = @{ Subject = 'CN=Google LLC' } } }
function global:Get-ItemProperty { param($Path, $ErrorAction) return $global:fixtureRegistry }
$settings = [pscustomobject]@{job_id='0123456789abcdef0123456789abcdef'; base_url='https://codex.anhlaptrinh.vn/v1'; ai_api_key='fixture'}
$status = Join-Path $Directory 'status.txt'
$global:fixtureRegistry = @([pscustomobject]@{DisplayName='Antigravity IDE'; InstallLocation=$old; DisplayIcon=''; UninstallString=''; PSChildName='fixture'})
& $ModulePath -Settings $settings -StatusFile $status -CheckOnly
if (-not (Test-Path -LiteralPath (Join-Path $old 'keep.txt'))) { throw 'old-files-changed' }
if (Test-Path -LiteralPath (Join-Path $env:LOCALAPPDATA 'EmTroLy')) { throw 'preflight-created-files' }
$global:fixtureRegistry = @([pscustomobject]@{DisplayName='Antigravity IDE'; InstallLocation=$selected; DisplayIcon=''; UninstallString=''; PSChildName='fixture'})
& $ModulePath -Settings $settings -StatusFile $status -CheckOnly
if (Test-Path -LiteralPath (Join-Path $env:LOCALAPPDATA 'EmTroLy')) { throw 'preflight-created-files-on-reuse' }
$broken = Join-Path $Directory 'broken\Antigravity IDE'
[void](New-Item -ItemType Directory -Force -Path $broken)
[IO.File]::WriteAllText((Join-Path $broken 'Antigravity IDE.exe'), 'fixture')
$global:fixtureRegistry = @([pscustomobject]@{DisplayName='Antigravity IDE'; InstallLocation=$broken; DisplayIcon=''; UninstallString=''; PSChildName='fixture'})
try { & $ModulePath -Settings $settings -StatusFile $status -CheckOnly; throw 'did-not-detect-broken-existing' } catch { if ($_.Exception.Message -ne 'editor-version-unsupported') { throw } }
$global:fixtureRegistry = @([pscustomobject]@{DisplayName='Antigravity IDE'; InstallLocation=''; DisplayIcon=''; UninstallString=''; PSChildName='fixture'})
try { & $ModulePath -Settings $settings -StatusFile $status -CheckOnly; throw 'did-not-detect-ambiguous' } catch { if ($_.Exception.Message -ne 'editor-registry-ambiguous') { throw } }
''', encoding='utf-8-sig')
            result = subprocess.run(
                [PWSH, '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(driver), '-ModulePath', str(module), '-Directory', str(temp)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + res_stderr if 'res_stderr' in locals() else result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
