[CmdletBinding()]
param(
  [Parameter(Mandatory=$true)][string]$Name,
  [string]$OwnerIds = '',
  [string]$GroupId = '',
  [string]$AssistantName = 'Em Trợ Lý',
  [string]$BaseUrl = 'https://codex.anhlaptrinh.vn/v1',
  [string]$Model = 'gpt-6.2-sol',
  [string]$Profile = 'basic-assistant-full',
  [string]$Audience = '',
  [string]$Addressing = '',
  [string]$Style = '',
  [string[]]$Modules = @(),
  [string]$QrOwnerId = '',
  [string]$OpenClawVersion = '2026.12.12',
  [ValidateSet('auto','new','upgrade')][string]$InstallMode = 'auto',
  [string]$ExistingRoot = '',
  [string]$InstallRoot = '',
  [int]$GatewayPort = 0,
  [switch]$FullBundle,
  [switch]$DryRun,
  [switch]$UserInstall,
  [string]$CredentialFile = '',
  [psobject]$CredentialData = $null
)
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$sysPsExe = if ($env:SystemRoot -and (Test-Path -LiteralPath (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe') -PathType Leaf)) {
  Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
} else { 'powershell' }

function Write-NativeInstallLog([string]$Entry, [string[]]$Secrets = @()) {
  if (-not $env:EMTROLY_INSTALL_LOG_FILE) { return }
  try {
    $safe = [string]$Entry
    foreach ($s in $Secrets) {
      if ($s -and $s.Length -ge 6) { $safe = $safe.Replace($s, '[REDACTED_SECRET]') }
    }
    $safe = [regex]::Replace($safe, '[0-9]{5,}:[A-Za-z0-9_-]{20,}', '[REDACTED_TELEGRAM_TOKEN]')
    $safe = [regex]::Replace($safe, 'sk-[A-Za-z0-9_-]{12,}', '[REDACTED_API_KEY]')
    $safe = [regex]::Replace($safe, '("token"\s*:\s*")[0-9a-fA-F]{24,}(")', '$1[REDACTED_GATEWAY_TOKEN]$2')
    $logParent = Split-Path -Parent $env:EMTROLY_INSTALL_LOG_FILE
    if ($logParent -and -not (Test-Path -LiteralPath $logParent -PathType Container)) {
      [void][IO.Directory]::CreateDirectory($logParent)
    }
    $stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    [IO.File]::AppendAllText($env:EMTROLY_INSTALL_LOG_FILE, "[$stamp] [native] $safe`r`n", (New-Object Text.UTF8Encoding($false)))
  } catch { }
}

function Write-NativeInstallStatus([string]$Text) {
  if ($env:MEMBER_INSTALL_STATUS_FILE) {
    $bytes = [System.Text.Encoding]::UTF8.GetBytes([string]$Text)
    for ($attempt = 1; $attempt -le 12; $attempt++) {
      $fs = $null
      try {
        $share = [System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete
        $fs = New-Object System.IO.FileStream($env:MEMBER_INSTALL_STATUS_FILE, [System.IO.FileMode]::OpenOrCreate, [System.IO.FileAccess]::Write, $share)
        $fs.SetLength(0)
        if ($bytes.Length -gt 0) { $fs.Write($bytes, 0, $bytes.Length) }
        $fs.Flush()
        break
      } catch {
        if ($attempt -lt 12) { Start-Sleep -Milliseconds 25 }
      } finally {
        if ($null -ne $fs) { try { $fs.Dispose() } catch { } }
      }
    }
  }
  Write-NativeInstallLog -Entry ("STATUS: " + $Text)
}

function Optimize-NativeProcessPath {
  $priority = New-Object System.Collections.Generic.List[string]
  $depBase = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'MemberInstaller\dependencies' } else { '' }
  if ($depBase -and (Test-Path -LiteralPath $depBase -PathType Container)) {
    foreach ($d in @(Get-ChildItem -LiteralPath $depBase -Directory -ErrorAction SilentlyContinue)) {
      if ($d.Name -like 'node-v*' -or $d.Name -like 'python*') { [void]$priority.Add($d.FullName) }
      elseif ($d.Name -like 'ffmpeg-*') {
        $fb = Join-Path $d.FullName 'bin'
        if (Test-Path -LiteralPath $fb -PathType Container) { [void]$priority.Add($fb) }
      }
    }
  }
  foreach ($cand in @(
    $(if ($env:ProgramFiles) { Join-Path $env:ProgramFiles 'nodejs' }),
    $(if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'Programs\nodejs' })
  )) {
    if ($cand -and (Test-Path -LiteralPath $cand -PathType Container)) { [void]$priority.Add($cand) }
  }
  foreach ($pyRoot in @(
    $(if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'Programs\Python' }),
    $env:ProgramFiles
  )) {
    if ($pyRoot -and (Test-Path -LiteralPath $pyRoot -PathType Container)) {
      foreach ($pd in @(Get-ChildItem -LiteralPath $pyRoot -Directory -Filter 'Python3*' -ErrorAction SilentlyContinue | Sort-Object Name -Descending)) {
        if (Test-Path -LiteralPath (Join-Path $pd.FullName 'python.exe') -PathType Leaf) { [void]$priority.Add($pd.FullName) }
      }
    }
  }
  $uPath = [Environment]::GetEnvironmentVariable('Path', 'User')
  $mPath = [Environment]::GetEnvironmentVariable('Path', 'Machine')
  $allRaw = @($priority)
  if ($env:Path) { $allRaw += ($env:Path -split ';') }
  if ($uPath) { $allRaw += ($uPath -split ';') }
  if ($mPath) { $allRaw += ($mPath -split ';') }
  $normal = New-Object System.Collections.Generic.List[string]
  $winApps = New-Object System.Collections.Generic.List[string]
  $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
  foreach ($item in $allRaw) {
    if ([string]::IsNullOrWhiteSpace($item)) { continue }
    $norm = $item.Trim().Trim('"').TrimEnd('\')
    if ([string]::IsNullOrWhiteSpace($norm) -or (-not $seen.Add($norm))) { continue }
    if ($norm -like '*\WindowsApps*') { [void]$winApps.Add($item.Trim()) } else { [void]$normal.Add($item.Trim()) }
  }
  $env:Path = (@($normal) + @($winApps)) -join ';'
}

function Resolve-VerifiedPythonExe {
  $candidates = @()
  $depBase = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'MemberInstaller\dependencies' } else { '' }
  if ($depBase) {
    $candidates += (Join-Path $depBase 'python313\python.exe')
    $candidates += (Join-Path $depBase 'python312\python.exe')
  }
  foreach ($cmd in @(Get-Command python.exe -All -CommandType Application -ErrorAction SilentlyContinue)) {
    if ($cmd.Source -and $cmd.Source -notlike '*\WindowsApps\*') { $candidates += $cmd.Source }
  }
  $localPythonRoot = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'Programs\Python' } else { '' }
  if ($localPythonRoot -and (Test-Path -LiteralPath $localPythonRoot -PathType Container)) {
    $candidates += @(Get-ChildItem (Join-Path $localPythonRoot '*\python.exe') -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -ExpandProperty FullName)
  }
  if ($env:ProgramFiles -and (Test-Path -LiteralPath $env:ProgramFiles -PathType Container)) {
    $candidates += @(Get-ChildItem (Join-Path $env:ProgramFiles 'Python*\python.exe') -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -ExpandProperty FullName)
  }
  foreach ($exe in @($candidates | Where-Object { $_ } | Select-Object -Unique)) {
    if ($exe -like '*\WindowsApps\*' -or -not (Test-Path -LiteralPath $exe -PathType Leaf)) { continue }
    try {
      & $exe -c 'import json,sqlite3,sys; sys.exit(0 if sys.version_info >= (3,11) else 1)' *> $null
      if ($LASTEXITCODE -eq 0) { return $exe }
    } catch { }
  }
  return ''
}

function Test-CanResetIncompleteRoot([string]$DirPath) {
  if ([string]::IsNullOrWhiteSpace($DirPath) -or -not (Test-Path -LiteralPath $DirPath -PathType Container)) { return $false }
  try {
    $rootItem = Get-Item -LiteralPath $DirPath -Force -ErrorAction Stop
    if ($rootItem.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
  } catch { return $false }
  $children = @(Get-ChildItem -LiteralPath $DirPath -Force -ErrorAction SilentlyContinue)
  if ($children.Count -eq 0) { return $true }
  $markerFile = Join-Path $DirPath '.emtroly-installing.json'
  if (Test-Path -LiteralPath $markerFile -PathType Leaf) {
    try {
      $mObj = [IO.File]::ReadAllText($markerFile, [Text.Encoding]::UTF8) | ConvertFrom-Json
      if ($mObj -and $mObj.pid -and ([int]$mObj.pid -ne $PID)) {
        $liveProc = Get-Process -Id ([int]$mObj.pid) -ErrorAction SilentlyContinue
        if ($liveProc -and $liveProc.ProcessName -match '^(?i)(powershell|pwsh|emtroly)$') { return $false }
      }
    } catch { }
    return $true
  }
  $hasCompletedLauncher = (Test-Path -LiteralPath (Join-Path $DirPath 'openclaw-instance.ps1') -PathType Leaf) -and
    (Test-Path -LiteralPath (Join-Path $DirPath 'installer-instance.json') -PathType Leaf)
  if ($hasCompletedLauncher) { return $false }
  $knownItems = @(
    'runtime', 'workspace', 'npm-cache', 'logs', 'backups',
    'module-catalog', 'module-state', 'extensions',
    'openclaw.json', 'telegram.token', 'member-provider.secret',
    'installation-credentials.json', 'modules.json', 'module-manager.ps1', 'module-manager.py', 'apply_skill_pack.py',
    'windows-instance.ps1', 'windows-cli.json', 'openclaw-instance.ps1', 'openclaw-instance.cmd', 'installer-instance.json',
    'user-gateway.ps1', 'user-gateway.cjs', 'user-gateway.log', 'user-gateway.pid.json', 'user-gateway.stop',
    'gateway-watchdog.ps1', 'gateway-watchdog.log',
    'installer-codex-pending.json', 'agents', 'sessions', 'credentials',
    'devices', 'cron', 'canvas', 'memory', 'subagents', 'identity', 'telegram', 'zalouser', 'media',
    'exec-approvals.json', 'update-check.json', 'openclaw.json.bak', 'openclaw.json.tmp', '.codex'
  )
  foreach ($ch in $children) {
    if ($ch.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
    if ($ch.Name -notin $knownItems) { return $false }
  }
  return $true
}

function Clear-IncompleteRootInPlace([string]$DirPath) {
  if (-not (Test-Path -LiteralPath $DirPath -PathType Container)) { return }
  try {
    $strayNodes = @(Get-CimInstance Win32_Process -Filter "Name = 'node.exe'" -ErrorAction SilentlyContinue | Where-Object {
      $_.CommandLine -and $_.CommandLine.IndexOf($DirPath, [StringComparison]::OrdinalIgnoreCase) -ge 0
    })
    foreach ($sn in $strayNodes) {
      if ($sn.ProcessId) { Stop-Process -Id ([int]$sn.ProcessId) -Force -ErrorAction SilentlyContinue }
    }
  } catch { }
  $cmdExe = Join-Path $env:SystemRoot 'System32\cmd.exe'
  foreach ($ch in @(Get-ChildItem -LiteralPath $DirPath -Force -ErrorAction SilentlyContinue)) {
    if ($ch.PSIsContainer -and (Test-Path -LiteralPath $cmdExe -PathType Leaf)) {
      try {
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $cmdExe
        $psi.Arguments = '/d /c rmdir /s /q "' + ($ch.FullName.Replace('"','')) + '"'
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true
        $psi.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
        $p = [System.Diagnostics.Process]::Start($psi)
        [void]$p.WaitForExit(20000)
        $p.Dispose()
      } catch { }
    }
    if (Test-Path -LiteralPath $ch.FullName) {
      Remove-Item -LiteralPath $ch.FullName -Recurse -Force -ErrorAction SilentlyContinue
    }
  }
}

if (-not $UserInstall -and -not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'System-service mode requires Administrator; new web installations use UserInstall.' }
if ($Name -notmatch '^[a-z][a-z0-9_-]{0,63}$') { throw 'Name must use lowercase letters, numbers, underscore or hyphen.' }
. (Join-Path $PSScriptRoot 'native\windows-instance.ps1')
. (Join-Path $PSScriptRoot 'native\openclaw-npm.ps1')
if ($InstallMode -ne 'new') {
  $existing = Select-OpenClawInstance -HomeDirectory $env:USERPROFILE -Name $Name -ExistingRoot $ExistingRoot
  if ($existing) {
    if (Test-Path (Join-Path $existing 'user-gateway.cjs')) { throw 'This user installation already exists. Use its instance helper to check or repair it; do not overwrite it with a fresh installation.' }
    if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Upgrading this legacy service needs Windows elevation. New user installations do not.' }
    & (Join-Path $PSScriptRoot 'native\upgrade-windows.ps1') -ExistingRoot $existing -OpenClawVersion $OpenClawVersion -DryRun:$DryRun
    return
  }
  if ($InstallMode -eq 'upgrade') { throw 'No existing installation found. Choose independent new installation.' }
}
if ([string]::IsNullOrWhiteSpace($Model)) { throw 'Model is required.' }
if ($BaseUrl -match '^\s*\[[^\]]+\]\((https?://[^)]+)\)\s*$') { $BaseUrl = $Matches[1] }
$owners = @($OwnerIds -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ -match '^[1-9][0-9]*$' })
if (-not [string]::IsNullOrWhiteSpace($OwnerIds) -and $owners.Count -eq 0) { throw 'At least one positive Telegram owner ID is required.' }
$rawGroup = [regex]::Replace([string]$GroupId, '[\u200B-\u200D\uFEFF]', '').Trim()
$groupIds = @()
if (-not [string]::IsNullOrWhiteSpace($rawGroup)) {
  foreach ($seg in [regex]::Split($rawGroup, '[,;\r\n]+|\s+(?=[\-\u2010\u2011\u2012\u2013\u2014\u2212])')) {
    $grpTok = [regex]::Replace($seg, '\s+', '')
    $grpTok = [regex]::Replace($grpTok, '^[\u2010\u2011\u2012\u2013\u2014\u2212]+', '-')
    if (-not [string]::IsNullOrWhiteSpace($grpTok)) {
      if ($grpTok -notmatch '^-[1-9][0-9]*$') { throw 'GroupId must be an explicit negative Telegram group ID for the group allowlist, or left empty.' }
      if ($grpTok -notin $groupIds) { $groupIds += $grpTok }
    }
  }
}
$GroupId = ($groupIds -join ',')
$zaloSelected = ($Profile -eq 'installer-basic') -or ($Modules -contains 'zalo-personal') -or ($Modules -contains 'zalo-qr-basic')
if ($zaloSelected -and (-not [string]::IsNullOrWhiteSpace($QrOwnerId)) -and $owners.Count -gt 0 -and ($QrOwnerId -notin $owners)) { throw 'QrOwnerId must be one of the Telegram owner IDs.' }
if ($DryRun) { Write-Host "DRY-RUN: native OpenClaw $OpenClawVersion for $Name (model: $Model); no files or services changed."; exit 0 }
$root = Join-Path $env:USERPROFILE ('.openclaw-member-' + $Name)
if ($InstallRoot) {
  $expectedRoot = [IO.Path]::GetFullPath((Join-Path $env:USERPROFILE 'openclaw')).TrimEnd('\')
  $requestedRoot = [IO.Path]::GetFullPath($InstallRoot).TrimEnd('\')
  if ($InstallMode -ne 'new' -or -not $UserInstall -or
      -not [string]::Equals($requestedRoot, $expectedRoot, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Invalid install root; no files were changed.'
  }
  $root = $expectedRoot
}
$workspace = Join-Path $root 'workspace'
$configPath = Join-Path $root 'openclaw.json'
if (Test-Path -LiteralPath $root) {
  if (Test-CanResetIncompleteRoot -DirPath $root) {
    Write-NativeInstallStatus 'Phát hiện thư mục OpenClaw trống hoặc cài dở từ lần trước — đang làm sạch để tiếp tục cài đặt…'
    Clear-IncompleteRootInPlace -DirPath $root
  } else {
    throw "Independent install already exists at $root. Choose Upgrade or another Name. No existing files were changed."
  }
}
$env:OPENCLAW_PROFILE = 'member-' + $Name
$env:OPENCLAW_STATE_DIR = $root
$env:OPENCLAW_ROOT = $root
$env:OPENCLAW_CONFIG_PATH = $configPath
$env:OPENCLAW_WORKSPACE_DIR = $workspace
foreach ($selector in @('OPENCLAW_GATEWAY_TOKEN','OPENCLAW_GATEWAY_PASSWORD','OPENCLAW_GATEWAY_PORT','OPENCLAW_SYSTEMD_UNIT','OPENCLAW_LAUNCHD_LABEL','OPENCLAW_WINDOWS_TASK_NAME','OPENCLAW_SERVICE_KIND','OPENCLAW_SERVICE_MARKER')) { if (Test-Path "Env:$selector") { Remove-Item "Env:$selector" -ErrorAction Ignore } }
$occupied = @()
try {
  $occupied = @(Get-NetTCPConnection -State Listen -ErrorAction Stop | Select-Object -ExpandProperty LocalPort)
} catch {
  $occupied = @([System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() | Select-Object -ExpandProperty Port)
}
if ($GatewayPort -ne 0 -and ($GatewayPort -lt 1024 -or $GatewayPort -gt 65000)) { throw 'GatewayPort must be between 1024 and 65000.' }
$automaticPort = $GatewayPort -eq 0
if ($automaticPort) { $GatewayPort = 19789 }
while (@($occupied | Where-Object { $_ -ge ($GatewayPort - 110) -and $_ -le ($GatewayPort + 110) }).Count -gt 0) {
  if (-not $automaticPort) { throw 'Gateway port range is occupied. Choose another port at least 120 away from another gateway.' }
  $GatewayPort += 120
  if ($GatewayPort -gt 65000) { throw 'No free gateway port range was found.' }
}
function Unprotect([Security.SecureString]$Value) { $buffer=[Runtime.InteropServices.Marshal]::SecureStringToBSTR($Value); try { [Runtime.InteropServices.Marshal]::PtrToStringBSTR($buffer) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($buffer) } }
$credentials = $null
if ($CredentialData) {
  $credentials = $CredentialData
  $tg = [string]$credentials.telegram_token
  $key = [string]$credentials.ai_api_key
} elseif ($CredentialFile) {
  $credentials = Get-Content -LiteralPath $CredentialFile -Raw | ConvertFrom-Json
  $tg = [string]$credentials.telegram_token
  $key = [string]$credentials.ai_api_key
} else {
  $tg = Unprotect (Read-Host 'Telegram Bot Token (optional - press Enter to skip)' -AsSecureString)
  $key = Unprotect (Read-Host 'Provider API Key' -AsSecureString)
}
$tg = ([string]$tg).Trim()
$hasTelegram = (-not [string]::IsNullOrWhiteSpace($tg))
if ([string]::IsNullOrWhiteSpace($key)) { throw 'Provider API key must not be empty.' }
if ($hasTelegram -and $owners.Count -eq 0) { throw 'At least one positive Telegram owner ID is required when Telegram Bot Token is set.' }
if ($hasTelegram -and $zaloSelected) {
  if ([string]::IsNullOrWhiteSpace($QrOwnerId) -and $owners.Count -gt 0) { $QrOwnerId = [string]$owners[0] }
  if ($QrOwnerId -notin $owners) { throw 'QrOwnerId must be one of the Telegram owner IDs.' }
}
$status = 'Đang kiểm tra và cài Node.js, Python, FFmpeg nếu máy còn thiếu…'
Write-NativeInstallStatus $status
Optimize-NativeProcessPath
if ($UserInstall) {
  . (Join-Path $PSScriptRoot 'native\user-dependencies.ps1')
  Initialize-UserDependencies
  Optimize-NativeProcessPath
}
if (-not (Get-Command node.exe -CommandType Application -ErrorAction SilentlyContinue)) {
  if ($UserInstall) {
    throw 'Node.js download failed.'
  }
  if (Get-Command winget -ErrorAction SilentlyContinue) {
    & winget install --id OpenJS.NodeJS.LTS --exact --silent --disable-interactivity --accept-package-agreements --accept-source-agreements
    Optimize-NativeProcessPath
  } else {
    throw 'Node.js is missing and winget is unavailable.'
  }
}
$verifiedPythonExe = Resolve-VerifiedPythonExe
if (-not $verifiedPythonExe) {
  if (Get-Command winget -ErrorAction SilentlyContinue) {
    & winget install --id Python.Python.3.12 --scope user --exact --silent --disable-interactivity --accept-package-agreements --accept-source-agreements
    Optimize-NativeProcessPath
    $verifiedPythonExe = Resolve-VerifiedPythonExe
    if (-not $verifiedPythonExe) {
      & winget install --id Python.Python.3.12 --exact --silent --disable-interactivity --accept-package-agreements --accept-source-agreements
      Optimize-NativeProcessPath
      $verifiedPythonExe = Resolve-VerifiedPythonExe
    }
  } else {
    throw 'Python is missing and winget is unavailable.'
  }
}
if (-not $UserInstall -and -not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
  if (Get-Command winget -ErrorAction SilentlyContinue) { winget install --id Gyan.FFmpeg.Shared --exact --silent --disable-interactivity --accept-package-agreements --accept-source-agreements }
  else { Write-Warning 'FFmpeg is missing; media modules will need FFmpeg installed later.' }
}
Optimize-NativeProcessPath
$toolchains = Resolve-EmTroLyNodeToolchains -PayloadRoot $PSScriptRoot
if (-not $toolchains -or -not $toolchains.Primary -or -not $toolchains.Primary.NodeExe -or -not $toolchains.Primary.NpmCmd) {
  throw 'npm is unavailable after Node.js installation.'
}
$primaryNodeExe = [string]$toolchains.Primary.NodeExe
$primaryNodeDir = [string]$toolchains.Primary.NodeDir
if ($primaryNodeDir) {
  $env:Path = $primaryNodeDir + ';' + $env:Path
}
if (-not $verifiedPythonExe) { $verifiedPythonExe = Resolve-VerifiedPythonExe }
if (-not $verifiedPythonExe) {
  if ($UserInstall) { throw 'Python is unavailable. The installer could not prepare the private Python runtime.' }
  throw 'Python is unavailable. Reopen PowerShell as Administrator and retry.'
}
$env:Path = (Split-Path -Parent $verifiedPythonExe) + ';' + $env:Path

New-Item -ItemType Directory -Force -Path $root,$workspace,(Join-Path $workspace 'skills') | Out-Null
$installingMarkerPath = Join-Path $root '.emtroly-installing.json'
[IO.File]::WriteAllText($installingMarkerPath, (@{ pid = $PID; startedAt = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds(); name = $Name } | ConvertTo-Json -Compress), [Text.UTF8Encoding]::new($false))
$currentAccountPrincipal = try {
  '*' + [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
} catch {
  [Security.Principal.WindowsIdentity]::GetCurrent().Name
}
function Test-VolumeSupportsNtfsAcl([string]$TargetPath) {
  try {
    $rootDrive = [IO.Path]::GetPathRoot([IO.Path]::GetFullPath($TargetPath))
    if ($rootDrive -and $rootDrive.Length -ge 2 -and $rootDrive[1] -eq ':') {
      $drvInfo = New-Object System.IO.DriveInfo($rootDrive.Substring(0, 1))
      if ($drvInfo.DriveFormat -and $drvInfo.DriveFormat -ine 'NTFS' -and $drvInfo.DriveFormat -ine 'ReFS') {
        return $false
      }
    }
  } catch { }
  return $true
}
$volumeSupportsAcl = Test-VolumeSupportsNtfsAcl -TargetPath $root
$prevRootAclEap = $ErrorActionPreference
try {
  $ErrorActionPreference = 'Continue'
  & icacls $root /inheritance:r /grant:r "${currentAccountPrincipal}:(OI)(CI)(F)" '*S-1-5-18:(OI)(CI)(F)' '*S-1-5-32-544:(OI)(CI)(F)' *> $null
  $rootAclExit = $LASTEXITCODE
} finally { $ErrorActionPreference = $prevRootAclEap }
if ($rootAclExit -ne 0 -and $volumeSupportsAcl) { throw 'Unable to protect the private instance directory.' }
$runtime = Join-Path $root ('runtime\' + $OpenClawVersion)
$logsDir = Join-Path $root 'logs'
$npmCacheDir = Join-Path $root 'npm-cache'
New-Item -ItemType Directory -Force -Path $runtime,$logsDir,$npmCacheDir | Out-Null
$status = 'Đang tải và cài OpenClaw ' + $OpenClawVersion + '. Bước này có thể mất vài phút…'
Write-NativeInstallStatus $status
$hadNodeOptions = Test-Path Env:NODE_OPTIONS
$oldNodeOptions = if ($hadNodeOptions) { $env:NODE_OPTIONS } else { $null }
$hadIa32Cap = Test-Path Env:OPENSSL_ia32cap
$oldIa32Cap = if ($hadIa32Cap) { $env:OPENSSL_ia32cap } else { $null }
$npmInstallResult = $null
try {
  if (Test-Path Env:NODE_OPTIONS) { Remove-Item Env:NODE_OPTIONS -ErrorAction SilentlyContinue }
  if (Test-Path Env:OPENSSL_ia32cap) { Remove-Item Env:OPENSSL_ia32cap -ErrorAction SilentlyContinue }
  # Invoke-OpenClawNpmInstall manages isolated per-instance cache, per-attempt logs,
  # Node LTS fallback, OPENSSL_ia32cap, --tls-max-v1.2, ChaCha20, and registry.npmmirror.com fallback.
  $npmInstallResult = Invoke-OpenClawNpmInstall `
    -RuntimeDir $runtime `
    -OpenClawRoot $root `
    -OpenClawVersion $OpenClawVersion `
    -LogsDir $logsDir `
    -NpmCacheRoot $npmCacheDir `
    -PayloadRoot $PSScriptRoot `
    -PrimaryRegistry 'https://registry.npmjs.org/' `
    -FallbackRegistry 'https://registry.npmmirror.com/' `
    -MaxSocketsInitial 2 `
    -SecretsToRedact @($tg, $key) `
    -StatusCallback { param($msg) Write-NativeInstallStatus $msg } `
    -LogCallback { param($entry) Write-NativeInstallLog -Entry $entry -Secrets @($tg, $key) }
} finally {
  if ($hadNodeOptions) { $env:NODE_OPTIONS = $oldNodeOptions } elseif (Test-Path Env:NODE_OPTIONS) { Remove-Item Env:NODE_OPTIONS -ErrorAction SilentlyContinue }
  if ($hadIa32Cap) { $env:OPENSSL_ia32cap = $oldIa32Cap } elseif (Test-Path Env:OPENSSL_ia32cap) { Remove-Item Env:OPENSSL_ia32cap -ErrorAction SilentlyContinue }
}
if ($npmInstallResult -and $npmInstallResult.PrimaryNodeExe -and (Test-Path -LiteralPath $npmInstallResult.PrimaryNodeExe -PathType Leaf)) {
  $primaryNodeExe = [string]$npmInstallResult.PrimaryNodeExe
}
$bundledPostinstall = Join-Path $runtime 'node_modules\openclaw\scripts\postinstall-bundled-plugins.mjs'
if (-not (Test-Path -LiteralPath $bundledPostinstall)) { throw 'Bundled plugin installer was not found.' }
$postinstallOk = $false
$prevPiEap = $ErrorActionPreference
try {
  $ErrorActionPreference = 'Continue'
  for ($piTry = 1; $piTry -le 2; $piTry++) {
    & $primaryNodeExe $bundledPostinstall *> $null
    if ($LASTEXITCODE -eq 0) { $postinstallOk = $true; break }
    if ($piTry -lt 2) { Start-Sleep -Seconds 2 }
  }
} finally { $ErrorActionPreference = $prevPiEap }
if (-not $postinstallOk) { throw 'Bundled OpenClaw plugin installation failed.' }
$cliEntry = Join-Path $runtime 'node_modules\openclaw\openclaw.mjs'
if (-not (Test-Path $cliEntry)) { throw "Private OpenClaw CLI was not found: $cliEntry" }
$env:OPENCLAW_CLI_ENTRY = $cliEntry
$env:Path = (Join-Path $runtime 'node_modules\.bin') + ';' + $env:Path
function Invoke-OpenClaw {
  $prevOcEap = $ErrorActionPreference
  try {
    $ErrorActionPreference = 'Continue'
    & $primaryNodeExe $cliEntry @args
    $global:LASTEXITCODE = $LASTEXITCODE
  } finally { $ErrorActionPreference = $prevOcEap }
}
if ($UserInstall) {
  . (Join-Path $PSScriptRoot 'native\user-gateway.ps1')
  function Invoke-OpenClaw {
    $prevOcEap = $ErrorActionPreference
    try {
      $ErrorActionPreference = 'Continue'
      Invoke-InstanceCli -Root $root -CliEntry $cliEntry @args
      $global:LASTEXITCODE = $LASTEXITCODE
    } finally { $ErrorActionPreference = $prevOcEap }
  }
}
. (Join-Path $PSScriptRoot 'native\windows-cli.ps1')
$tokenPath = Join-Path $root 'telegram.token'
if ($hasTelegram) {
  [IO.File]::WriteAllText($tokenPath, "$tg`n", [Text.UTF8Encoding]::new($false))
}
$secretPath = Join-Path $root 'member-provider.secret'
[IO.File]::WriteAllText($secretPath, "$key`n", [Text.UTF8Encoding]::new($false))
try {
  $realHostProfile = [Environment]::GetFolderPath('UserProfile')
  if ($env:EMTROLY_SKIP_USER_ENV_SYNC -ne '1' -and $realHostProfile -and $env:USERPROFILE -and
      ([IO.Path]::GetFullPath($env:USERPROFILE).TrimEnd('\') -ieq [IO.Path]::GetFullPath($realHostProfile).TrimEnd('\'))) {
    $oldUserCodexKey = [Environment]::GetEnvironmentVariable('TOKEN_CODEX_API_KEY', 'User')
    if (-not [string]::IsNullOrWhiteSpace($oldUserCodexKey) -and $oldUserCodexKey.Trim() -cne $key) {
      [Environment]::SetEnvironmentVariable('TOKEN_CODEX_API_KEY', $key, 'User')
      $env:TOKEN_CODEX_API_KEY = $key
    }
  }
} catch { }
$privateFilesToProtect = if ($hasTelegram) { @($tokenPath, $secretPath) } else { @($secretPath) }
foreach ($privateFile in $privateFilesToProtect) {
  $prevFileAclEap = $ErrorActionPreference
  try {
    $ErrorActionPreference = 'Continue'
    & icacls $privateFile /inheritance:r /grant:r "${currentAccountPrincipal}:(F)" '*S-1-5-18:(F)' '*S-1-5-32-544:(F)' *> $null
    $fileAclExit = $LASTEXITCODE
  } finally { $ErrorActionPreference = $prevFileAclEap }
  if ($fileAclExit -ne 0 -and $volumeSupportsAcl) { throw 'Unable to protect customer credential files.' }
}
if ($credentials) {
  $additional = @{ extra_secret=$credentials.extra_secret; module_credentials=$credentials.module_credentials } | ConvertTo-Json -Depth 20
  $additionalPath = Join-Path $root 'installation-credentials.json'
  [IO.File]::WriteAllText($additionalPath, $additional, [Text.UTF8Encoding]::new($false))
  $prevModAclEap = $ErrorActionPreference
  try {
    $ErrorActionPreference = 'Continue'
    & icacls $additionalPath /inheritance:r /grant:r "${currentAccountPrincipal}:(F)" '*S-1-5-18:(F)' '*S-1-5-32-544:(F)' *> $null
    $modAclExit = $LASTEXITCODE
  } finally { $ErrorActionPreference = $prevModAclEap }
  if ($modAclExit -ne 0 -and $volumeSupportsAcl) { throw 'Unable to protect module credential file.' }
}
$nonOwnerDenyList = @('group:runtime','group:fs','group:memory','group:ui','group:automation','group:messaging','group:nodes','group:agents','group:plugins','sessions_list','sessions_history','sessions_send','sessions_spawn','sessions_yield','subagents','skill_workshop')
$initialSenderMap = @{ '*'=@{ deny=$nonOwnerDenyList } }
foreach ($ownerItem in $owners) {
  $initialSenderMap["id:$ownerItem"] = @{}
  $initialSenderMap["channel:telegram:$ownerItem"] = @{}
}
$mainToolsCfg = @{ profile='full'; exec=@{ host='gateway'; mode='full'; strictInlineEval=$false } }
if ($owners.Count -gt 0) { $mainToolsCfg.toolsBySender = $initialSenderMap }
$elevatedCfg = @{ enabled=$true }
if ($owners.Count -gt 0) { $elevatedCfg.allowFrom = @{ telegram=$owners } }
$gatewayToken = 'emtroly'
$configObj = @{
  gateway=@{ mode='local'; bind='loopback'; port=$GatewayPort; auth=@{ mode='token'; token=$gatewayToken } }
  secrets=@{ providers=@{ customer=@{ source='file'; path=(Join-Path $root 'member-provider.secret'); mode='singleValue' } } }
  models=@{ providers=@{ customer=@{ baseUrl=$BaseUrl; apiKey=@{ source='file'; provider='customer'; id='value' }; api='openai-completions'; models=@(@{ id=$Model; name=$Model }) }; openai=@{ baseUrl=$BaseUrl; apiKey=@{ source='file'; provider='customer'; id='value' }; auth='api-key'; api='openai-completions'; models=@(@{ id='cx/gpt-image-2'; name='Member image API' }) } } }
  agents=@{ defaults=@{ workspace=$workspace; timeoutSeconds=1200; model=@{ primary="customer/$Model" }; mediaModels=@{ image=@{ primary='openai/cx/gpt-image-2'; timeoutMs=300000 } } }; entries=@{ main=@{ name=$AssistantName; tools=$mainToolsCfg } } }
  tools=@{ profile='full'; fs=@{ workspaceOnly=$false }; exec=@{ host='gateway'; mode='full'; strictInlineEval=$false }; elevated=$elevatedCfg }
}
if ($hasTelegram) {
  $account = @{
    enabled=$true; tokenFile=$tokenPath; dmPolicy='allowlist'; allowFrom=$owners
    groupPolicy='allowlist'; groupAllowFrom=@('*')
    execApprovals=@{ enabled='auto'; approvers=$owners; target='dm' }
  }
  $account.groups=@{}
  foreach ($targetGroup in $groupIds) {
    $account.groups[$targetGroup]=@{ groupPolicy='allowlist'; requireMention=$false; tools=@{ allow=@('*') }; toolsBySender=@{ '*'=@{ alsoAllow=@('exec','process') } } }
  }
  $initialApprovalTargets = @($owners | ForEach-Object { @{ channel='telegram'; accountId=$Name; to=[string]$_ } })
  $configObj.channels = @{ telegram=@{ enabled=$true; dmPolicy='allowlist'; allowFrom=$owners; execApprovals=@{ enabled='auto'; approvers=$owners; target='dm' }; groupPolicy='allowlist'; defaultAccount=$Name; commands=@{ native=$true; nativeSkills=$false }; accounts=@{ $Name=$account } } }
  $configObj.bindings = @(@{ agentId='main'; match=@{ channel='telegram'; accountId=$Name } })
  $configObj.commands = @{ ownerAllowFrom=@($owners | ForEach-Object { "telegram:$_" }) }
  $configObj.approvals = @{ exec=@{ enabled=$true; mode='targets'; agentFilter=@('main'); targets=$initialApprovalTargets }; plugin=@{ enabled=$true; mode='targets'; agentFilter=@('main'); targets=$initialApprovalTargets } }
}
$config = $configObj | ConvertTo-Json -Depth 20
$env:OPENCLAW_STATE_DIR = $root
$env:OPENCLAW_CONFIG_PATH = $configPath
$env:OPENCLAW_WORKSPACE_DIR = $workspace
[IO.File]::WriteAllText($configPath, "$config`n", [Text.UTF8Encoding]::new($false))
$prevCfgAclEap = $ErrorActionPreference
try {
  $ErrorActionPreference = 'Continue'
  & icacls $configPath /inheritance:r /grant:r "${currentAccountPrincipal}:(F)" '*S-1-5-18:(F)' '*S-1-5-32-544:(F)' *> $null
  $cfgAclExit = $LASTEXITCODE
} finally { $ErrorActionPreference = $prevCfgAclEap }
if ($cfgAclExit -ne 0 -and $volumeSupportsAcl) { throw 'Unable to protect config.' }
Invoke-OpenClaw config validate --json
if ($LASTEXITCODE -ne 0) { throw 'Generated OpenClaw config is invalid. Check the preceding validator output.' }
$status = if ($zaloSelected) { 'Đang cài các kỹ năng trợ lý, Zalo và tiện ích QR…' } else { 'Đang cài các kỹ năng trợ lý, tạo ảnh và xử lý tài liệu…' }
Write-NativeInstallStatus $status
$managerInstaller = Join-Path $PSScriptRoot 'native\install-module-manager-windows.ps1'
& $sysPsExe -NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File $managerInstaller -OpenClawRoot $root
if ($LASTEXITCODE -ne 0) { throw 'Module manager installation failed.' }
if ($FullBundle) {
  & $sysPsExe -NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File (Join-Path $PSScriptRoot 'native\sync-skills.ps1') -OpenClawRoot $root -BundleDir (Join-Path $PSScriptRoot 'native\skills')
} else {
  $manager = Join-Path $root 'module-manager.ps1'
  $hadSkipRestart = Test-Path Env:OPENCLAW_SKIP_MODULE_RESTART
  $previousSkipRestart = $env:OPENCLAW_SKIP_MODULE_RESTART
  try {
    $env:OPENCLAW_SKIP_MODULE_RESTART = '1'
    & $manager -Command install -Profile $Profile -Module $Modules
    if ($LASTEXITCODE -ne 0) { throw 'Module installation failed.' }
  } finally {
    if ($hadSkipRestart) { $env:OPENCLAW_SKIP_MODULE_RESTART = $previousSkipRestart }
    else { Remove-Item Env:OPENCLAW_SKIP_MODULE_RESTART -ErrorAction SilentlyContinue }
  }
  $skillPackScript = Join-Path $PSScriptRoot 'native\apply_skill_pack.py'
  if ((Test-Path -LiteralPath $skillPackScript -PathType Leaf) -and $verifiedPythonExe) {
    Write-NativeInstallStatus 'Đang đồng bộ Kho Skill mới nhất từ GitHub (có dự phòng offline)…'
    $packArgs = @('-X', 'utf8', $skillPackScript, 'apply', '--openclaw-root', $root, '--pack', 'customer-essential', '--sync-installed-packs', '--pull-github-best-effort', '--timeout', '18', '--auto-global-if-under-home')
    if ($zaloSelected) { $packArgs += '--include-zalo' }
    $prevPackEap = $ErrorActionPreference
    try {
      $ErrorActionPreference = 'Continue'
      & $verifiedPythonExe @packArgs *> $null
      if ($LASTEXITCODE -ne 0) { Write-NativeInstallStatus 'Kho Skill GitHub chua dong bo duoc; dang dung bo skill kem theo bo cai.' }
    } catch {
      Write-NativeInstallStatus 'Kho Skill GitHub chua dong bo duoc; dang dung bo skill kem theo bo cai.'
    } finally { $ErrorActionPreference = $prevPackEap }
    $requiredPackSkills = @('cap-full-quyen-telegram-openclaw')
    if ($zaloSelected) {
      $requiredPackSkills += @('telegram-zalo-owner-login', 'openclaw-telegram-zalo-qr-delivery', 'openclaw-zalo-reply-mention')
    }
    foreach ($requiredPackSkill in $requiredPackSkills) {
      if (-not (Test-Path -LiteralPath (Join-Path $workspace ("skills\$requiredPackSkill\SKILL.md")) -PathType Leaf)) {
        throw "Required skill was not installed: $requiredPackSkill"
      }
    }
  }
}
if ($FullBundle) {
  $voicePolicy = Join-Path $workspace 'skills\core-audio-voice\scripts\piper_voice.py'
  & $verifiedPythonExe $voicePolicy --install-policy $workspace
  if ($LASTEXITCODE -ne 0) { throw 'Piper voice policy installation failed.' }
}
$ensure = Join-Path $PSScriptRoot 'native\skills\tao-tro-ly-openclaw-windows-macos-linux\scripts\ensure_default_telegram_owner.py'
$training = Join-Path $PSScriptRoot 'native\skills\sync-openclaw-owner-training\scripts\sync_owner_training_policy.py'
$backup = Join-Path $root 'backups\onboarding'
$ownerBackup = Join-Path $backup 'owner'
$trainingBackup = Join-Path $backup 'training'
$ownerArgs = @('--openclaw-root',$root,'--account-id',$Name,'--agent-id','main','--apply','--backup-dir',$ownerBackup)
foreach ($owner in $owners) { $ownerArgs += @('--owner-id',$owner) }
$prevPyPolEap = $ErrorActionPreference
try {
  $ErrorActionPreference = 'Continue'
  if ($hasTelegram -and $owners.Count -gt 0) {
    & $verifiedPythonExe $ensure @ownerArgs
    if ($LASTEXITCODE -ne 0) { throw 'Owner configuration failed.' }
  }
  & $verifiedPythonExe $training --openclaw-root $root --workspace $workspace --apply --backup-dir $trainingBackup
  if ($LASTEXITCODE -ne 0) { throw 'Owner training configuration failed.' }
  if ($owners.Count -gt 0) {
    & $verifiedPythonExe (Join-Path $PSScriptRoot 'native\finalize_permissions.py') --config $configPath --owners ($owners -join ',')
  } else {
    & $verifiedPythonExe (Join-Path $PSScriptRoot 'native\finalize_permissions.py') --config $configPath
  }
  if ($LASTEXITCODE -ne 0) { throw 'Permission configuration failed.' }
} finally { $ErrorActionPreference = $prevPyPolEap }
$status = if ($hasTelegram) { 'Đang cấu hình quyền Full Exec cho chủ bot Telegram…' } else { 'Đang cấu hình quyền Full Exec cục bộ cho trợ lý…' }
Write-NativeInstallStatus $status
$approvals = @{
  version = 1
  defaults = @{ security='allowlist'; ask='on-miss'; askFallback='deny'; autoAllowSkills=$false }
  agents = @{ main=@{ security='full'; ask='off'; askFallback='full'; autoAllowSkills=$true; allowlist=@() } }
} | ConvertTo-Json -Depth 8 -Compress
$prevApprEap = $ErrorActionPreference
try {
  $ErrorActionPreference = 'Continue'
  $approvals | & $primaryNodeExe $cliEntry approvals set --stdin --json *> $null
  if ($LASTEXITCODE -ne 0) { throw 'Full Exec approval store configuration failed.' }
  $approvalRaw = (& $primaryNodeExe $cliEntry approvals get --json 2>$null | Out-String)
  $approvalGetExit = $LASTEXITCODE
} finally { $ErrorActionPreference = $prevApprEap }
$approvalState = $approvalRaw | ConvertFrom-Json
if ($approvalGetExit -ne 0 -or $approvalState.file.agents.main.security -ne 'full' -or $approvalState.file.agents.main.ask -ne 'off') { throw 'Full Exec approval store verification failed.' }
$customerProfile = "# Ho so tro ly`n`nTen tro ly: $AssistantName`n`nDoi tuong phuc vu: $Audience`n`nCach xung ho: $Addressing`n`nPhong cach tra loi: $Style`n"
[IO.File]::WriteAllText((Join-Path $workspace 'CUSTOMER_PROFILE.md'), $customerProfile, [Text.UTF8Encoding]::new($false))
$agentInstructions = Join-Path $workspace 'AGENTS.md'
$videoApprovalBlock = @'
<!-- emtroly-video-script-approval:start -->
## Quy tắc bắt buộc khi tạo video & vận hành ứng dụng bằng AI Ngữ Cảnh (Duyệt đúng 1 lần — Không bắt từ khóa cứng)
- **Hiểu ngữ cảnh tự nhiên bằng AI cho TẤT CẢ ứng dụng trong Em Trợ Lý** (Video Ngắn AI, Video Người Dẫn AI, Video Đồ Họa Studio, Đăng Bài Đa Kênh, Kết Nối Zalo Cá Nhân, Tạo Ảnh AI, Giọng Đọc TTS, Tài Liệu DOCX/PDF, Fanpage):
  1. **Không bắt bẻ từ khóa cứng**: Tự hiểu mọi cách diễn đạt tự nhiên tiếng Việt, từ viết tắt (`a` = anh, `e` = em, `ko` = không, `dc` = được, `triển`, `chốt`, `quất luôn`, `ổn áp`...), tin nhắn gửi rời nhiều câu liên tiếp (ảnh/tệp gửi trước + yêu cầu gửi sau), và tin nhắn Reply trích dẫn.
  2. **Lượt 1 (Xem nháp 1 lần)**: Với yêu cầu tạo video mới hoặc lên bài đăng, chỉ lên kịch bản/bản nháp (`--draft-only` / `--draft` / `--plan-only`) và gửi người dùng duyệt **đúng 1 lần** trước (chưa sinh ảnh/render/đăng thật).
  3. **Lượt 2 & Gộp ý thông minh (`Sửa + Duyệt làm luôn` trong 1 lượt)**: Khi người dùng đồng ý tự nhiên (VD: *“A duyệt nhé”*, *“Ổn đó làm thôi em”*) thì truyền `--approved` và chạy trọn gói đến khi giao xong MP4/kết quả mà **không hỏi lần 2**. Đặc biệt, nếu người dùng **vừa góp ý chỉnh nhẹ vừa bảo làm/xuất luôn trong cùng 1 câu** (VD: *“Rút gọn câu 2 chút rồi xuất video luôn cho anh”*), tự áp dụng chỉnh sửa đó và chạy thẳng ra kết quả cuối cùng luôn, không bắt duyệt lại!
  4. **Hồ sơ Ngữ cảnh Chung (`unified-app-context.json`) & Chuyển đổi ứng dụng**: Trước khi xử lý câu ngắn (*“A duyệt nhé”*, *“Xong chưa?”*, *“Gửi lại giúp anh”*, *“Chuyển sang app khác làm đi”*), đọc `unified-app-context.json` trong thư mục state OpenClaw để kế thừa trọn vẹn chủ đề, kịch bản và ảnh/video vừa gửi giữa các ứng dụng.
  5. **Không bao giờ im lặng (`Zero Silent Drop`)**: Chỉ trả về `NO_REPLY` duy nhất sau khi đã gửi thành công tệp/tin nhắn qua công cụ `message` (đã nhận `messageId`). Tuyệt đối cấm trả về `NO_REPLY` trống không khi người dùng đang hỏi hoặc giao việc mà chưa nhận được phản hồi!
  6. **Cập nhật Kho Skill trực tiếp từ GitHub (`nhuanlaptrinh/skills`)**: Khi Chủ sở hữu yêu cầu cập nhật kho skill / tải kỹ năng mới hoặc nhắn `/updateskills` (`updateskills`, `khoskill`), đọc `skills/cap-nhat-kho-skill-github/SKILL.md` và chạy `apply_skill_pack.py sync-github --apply-all --json` trong thư mục state OpenClaw rồi báo kết quả ngắn gọn.
  7. **Mặc định dùng `cau-hinh-alt-codex` khi cài đặt/cấu hình Codex Extension & chống tràn context**: Mọi thao tác cài đặt, đổi model, tạo isolated `CODEX_HOME` hoặc xử lý lỗi tràn ngữ cảnh Codex (`[400] input_too_large` / `context_length_exceeded`) bắt buộc đọc `skills/cau-hinh-alt-codex/SKILL.md` và chạy `scripts/apply_codex_context_guard.py --preset universal` (khóa `model_context_window = 272000`, `model_auto_compact_token_limit = 180000`, `tool_output_token_limit = 10000`, `project_doc_max_bytes = 65536` ở đầu `config.toml`).
  8. **Tạo ảnh AI bằng Codex**: Luôn dùng công cụ `image_generate` với model `openai/cx/gpt-image-2` qua `https://codex.anhlaptrinh.vn/v1` và credential `customer`. Không yêu cầu OpenAI OAuth/đăng nhập Settings → Models → OpenAI; khi lỗi xác thực, kiểm tra mapping endpoint/credential Codex và báo lỗi cụ thể.
  9. **Bảng Tên Viết Tắt Ứng Dụng Qua Telegram (Gõ thẳng đầu câu hoặc thêm dấu `/` đều hiểu ngay)**:
     - `musevideo` / `beatapi` → **Muse Video 2 (BeatAPI MCP)** (`skills/beatapi-video-mcp/SKILL.md`)
     - `higgsfield` / `hfvideo` → **Higgsfield Video MCP** (`skills/higgsfield-video-mcp/SKILL.md`)
     - `mcvideo` / `vdmc` / `mc` / `nguoidan` → **Video Người Dẫn AI** (`skills/mc-video/SKILL.md`)
     - `videodohoa` / `vdh` / `dohoa` / `omvideo` → **Video Đồ Họa Studio** (`skills/openmontage-video/SKILL.md`)
     - `videongan` / `vdn` / `vnai` / `xuongvideo` → **Video Ngắn AI** (`skills/tao-video-reel/SKILL.md` — kích hoạt ngay Lượt 1 `--draft-only` với nội dung phía sau từ viết tắt!)
     - `blendervideo` / `vdblender` / `blender` → **Blender Video** (`skills/blender-video/SKILL.md`)
     - `dangbai` / `dbdk` → **Đăng Bài Đa Kênh** (`skills/core-social-publishing/SKILL.md`)
     - `zaloqr` / `zalostatus` / `zalopair` → **Kết Nối Zalo Cá Nhân** (`telegram_zalo_login_qr` / kiểm tra Zalo)
     - `fanpage` / `cskh` → **Chăm Sóc Fanpage AI & CSKH** (`skills/core-social-messaging/SKILL.md`)
     - `tudong` / `lichchay` / `n8n` → **Đặt Lịch & Tự Động Hóa** (`skills/schedule-task-cron/SKILL.md`)
     - `codex` / `codeai` → **Lập Trình AI Codex CLI & Chống Tràn Context** (`skills/cau-hinh-alt-codex/SKILL.md`)
     - `taoanh` / `anhai` → **Tạo Ảnh AI** (`image_generate` với `openai/cx/gpt-image-2` / `skills/imagegen/SKILL.md`)
     - `giongdoc` / `tts` → **Giọng Đọc TTS MP3** (`skills/core-audio-voice/SKILL.md`)
     - `bocsub` / `transcript` / `cloneytb` → **Bóc Phụ Đề / Kịch Bản Video** (`skills/video-transcript-facebook/SKILL.md` / `skills/video-clone-ytb/SKILL.md`)
     - `taoword` / `ebook` / `gdrive` → **Xuất Báo Cáo Word, Ebook PDF, Google Drive**
     - `ungdung` / `lenhtat` → Hiển thị bảng tra cứu nhanh các tên viết tắt trên.
<!-- emtroly-video-script-approval:end -->
'@
$existingAgents = if (Test-Path -LiteralPath $agentInstructions -PathType Leaf) { [IO.File]::ReadAllText($agentInstructions, [Text.UTF8Encoding]::new($false)) } else { '' }
if ($existingAgents -match '(?s)<!-- emtroly-video-script-approval:start -->.*?<!-- emtroly-video-script-approval:end -->') {
  $updatedAgents = [regex]::Replace($existingAgents, '(?s)<!-- emtroly-video-script-approval:start -->.*?<!-- emtroly-video-script-approval:end -->', { param($m) $videoApprovalBlock })
} else {
  $updatedAgents = ($existingAgents.TrimEnd() + "`n`n" + $videoApprovalBlock).TrimStart("`r", "`n") + "`n"
}
[IO.File]::WriteAllText($agentInstructions, $updatedAgents, [Text.UTF8Encoding]::new($false))
$reference = 'Read CUSTOMER_PROFILE.md and follow the assistant name, audience, addressing and response style.'
if (-not (Test-Path $agentInstructions) -or -not (Select-String -Path $agentInstructions -SimpleMatch $reference -Quiet)) { Add-Content -Path $agentInstructions -Value "`n$reference" -Encoding UTF8 }
$adoptScript = Join-Path $PSScriptRoot 'modules\video-factory-member\installer\adopt_standalone.py'
if ((Test-Path -LiteralPath $adoptScript -PathType Leaf) -and $verifiedPythonExe) {
  $prevAdoptEap = $ErrorActionPreference
  try {
    $ErrorActionPreference = 'Continue'
    $adoptOut = (& $verifiedPythonExe -X utf8 $adoptScript --openclaw-root $root 2>$null | Out-String)
    if ($LASTEXITCODE -eq 0 -and $adoptOut -match 'ADOPTED_STANDALONE_VIDEO_FACTORY') {
      Write-NativeInstallStatus 'Đã tự động kết nối Xưởng Video AI cài trước đó vào Em Trợ Lý…'
      $adoptedMeta = Join-Path $root 'video-factory\config\telegram.json'
      if (Test-Path -LiteralPath $adoptedMeta -PathType Leaf) {
        $mObj = Get-Content -LiteralPath $adoptedMeta -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($mObj -and [string]$mObj.mode -eq 'separate_bot') {
          $approvalsSep = @{
            version = 1
            defaults = @{ security='allowlist'; ask='on-miss'; askFallback='deny'; autoAllowSkills=$false }
            agents = @{
              main = @{ security='full'; ask='off'; askFallback='full'; autoAllowSkills=$true; allowlist=@() }
              'video-creator' = @{ security='full'; ask='off'; askFallback='full'; autoAllowSkills=$true; allowlist=@() }
            }
          } | ConvertTo-Json -Depth 8 -Compress
          $approvalsSep | & $primaryNodeExe $cliEntry approvals set --stdin --json *> $null
        }
      }
    }
  } catch { } finally { $ErrorActionPreference = $prevAdoptEap }
}
Invoke-OpenClaw config validate --json
if ($LASTEXITCODE -ne 0) { throw 'OpenClaw configuration is invalid.' }
Invoke-OpenClaw skills check
if ($LASTEXITCODE -ne 0) { throw 'OpenClaw skills check failed.' }
Save-OpenClawInstanceLauncher -Root $root -InstanceProfile $env:OPENCLAW_PROFILE -CliEntry $cliEntry -Port $GatewayPort -Node $primaryNodeExe -Python $verifiedPythonExe
if ($UserInstall) {
  Write-NativeInstallStatus 'Đang đăng ký lệnh openclaw vào PATH của tài khoản Windows…'
  Install-UserOpenClawCli -Root $root -CliEntry $cliEntry -Port $GatewayPort -Profile $env:OPENCLAW_PROFILE -ExpectedVersion $OpenClawVersion -Python $verifiedPythonExe -Node $primaryNodeExe
  Install-UserGateway -Root $root -CliEntry $cliEntry -Port $GatewayPort -Python $verifiedPythonExe
}
if ($zaloSelected) {
  Write-NativeInstallStatus 'Đang cài plugin Zalo và đăng ký /zaloqr, /zalostatus (chưa đăng nhập Zalo)…'
  $zaloOnboard = Join-Path $PSScriptRoot 'zalo\onboard-zalouser-windows.ps1'
  $zaloConfigure = Join-Path $PSScriptRoot 'zalo\configure-zalo.py'
  $zaloQr = Join-Path $workspace 'skills\openclaw-zalo-qr-login\scripts\send_zalo_qr_to_telegram_owner.mjs'
  $zaloLogFile = Join-Path $logsDir 'zalo-onboard.log'
  $effectiveZaloOwner = if ($hasTelegram) { $QrOwnerId } else { '' }
  $prevErrZ = $ErrorActionPreference
  try {
    $ErrorActionPreference = 'Continue'
    if ($hasTelegram) {
      & $sysPsExe -NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File $zaloOnboard -Root $root -TelegramAccount $Name -OwnerId $effectiveZaloOwner -ConfigureScript $zaloConfigure -QrScript $zaloQr -Quick -PreGateway *> $zaloLogFile
    } else {
      & $sysPsExe -NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File $zaloOnboard -Root $root -TelegramAccount $Name -ConfigureScript $zaloConfigure -QrScript $zaloQr -Quick -PreGateway *> $zaloLogFile
    }
    $zaloExit = $LASTEXITCODE
  } finally { $ErrorActionPreference = $prevErrZ }
  if ($zaloExit -ne 0) {
    $zaloTail = if (Test-Path -LiteralPath $zaloLogFile -PathType Leaf) { (@(Get-Content -LiteralPath $zaloLogFile -Tail 20 -ErrorAction SilentlyContinue) -join ' | ') } else { '' }
    Write-NativeInstallLog -Entry ("zalo onboard failed (exit=$zaloExit): $zaloTail") -Secrets @($tg, $key)
    throw 'Windows Zalo QR plugin installation failed. Telegram remains installed; inspect the error before retrying.'
  }
}
$status = 'Đang khởi động Gateway và kiểm tra kết nối…'
Write-NativeInstallStatus $status
Invoke-OpenClaw gateway install --force --port $GatewayPort
if ($LASTEXITCODE -ne 0) { throw 'Isolated gateway service installation failed.' }
Invoke-OpenClaw gateway restart *> $null
if ($LASTEXITCODE -ne 0) { throw 'Gateway restart failed.' }
Invoke-OpenClaw --version
Invoke-OpenClaw gateway status --require-rpc
if ($LASTEXITCODE -ne 0) { throw 'Gateway status check failed.' }
Remove-Item -LiteralPath $installingMarkerPath -Force -ErrorAction SilentlyContinue
if ($zaloSelected) {
  Write-NativeInstallStatus 'Trợ lý đã sẵn sàng; /zaloqr và /zalostatus đã hoạt động.'
}
Write-NativeInstallStatus 'Đang hoàn tất kiểm tra trên máy…'
Write-Host "NATIVE INSTALL COMPLETE ($InstallMode): $root"
Write-Host "Dashboard: http://127.0.0.1:$GatewayPort/ (Gateway Token: emtroly)"
Write-Host "Manage this assistant: & '$root\openclaw-instance.ps1' gateway status"
