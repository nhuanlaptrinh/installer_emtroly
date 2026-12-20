[CmdletBinding()]
param(
  [Parameter(Mandatory=$true)][string]$SettingsFile,
  [Parameter(Mandatory=$true)][string]$PayloadRoot,
  [Parameter(Mandatory=$true)][string]$LogFile,
  [switch]$EditorOnly,
  [string[]]$Components = @()
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$env:PYTHONUTF8 = '1'
$expectedVersion = '2026.12.12'
$manifestPathInit = Join-Path $PayloadRoot 'MANIFEST.txt'
if (Test-Path -LiteralPath $manifestPathInit -PathType Leaf) {
  try {
    foreach ($ml in [IO.File]::ReadAllLines($manifestPathInit, [Text.Encoding]::UTF8)) {
      if ($ml -match '^openclaw=(.+)$') { $expectedVersion = $Matches[1].Trim(); break }
    }
  } catch { }
}
. (Join-Path $PayloadRoot 'windows-installer\validation.ps1')
$codexHelperScript = Join-Path $PayloadRoot 'windows-installer\codex-cli.ps1'
if (Test-Path -LiteralPath $codexHelperScript -PathType Leaf) {
  . ([ScriptBlock]::Create([IO.File]::ReadAllText($codexHelperScript, [System.Text.Encoding]::UTF8)))
}
$autoHealScript = Join-Path $PayloadRoot 'windows-installer\auto-heal-codex.ps1'
if (Test-Path -LiteralPath $autoHealScript -PathType Leaf) {
  . ([ScriptBlock]::Create([IO.File]::ReadAllText($autoHealScript, [System.Text.Encoding]::UTF8)))
}
$manageHelperScript = Join-Path $PayloadRoot 'windows-installer\manage-instance.ps1'
if (Test-Path -LiteralPath $manageHelperScript -PathType Leaf) {
  . ([ScriptBlock]::Create([IO.File]::ReadAllText($manageHelperScript, [System.Text.Encoding]::UTF8)))
}
$wizardHelperScript = Join-Path $PayloadRoot 'windows-installer\wizard-helpers.ps1'
if (Test-Path -LiteralPath $wizardHelperScript -PathType Leaf) {
  . ([ScriptBlock]::Create([IO.File]::ReadAllText($wizardHelperScript, [System.Text.Encoding]::UTF8)))
}

$persistentInstallLog = ''
if ($env:LOCALAPPDATA) {
  try {
    $uiLogDir = Join-Path $env:LOCALAPPDATA 'EmTroLyUI\logs'
    [void][IO.Directory]::CreateDirectory($uiLogDir)
    $persistentInstallLog = Join-Path $uiLogDir 'install-latest.log'
    if (Test-Path -LiteralPath $persistentInstallLog -PathType Leaf) {
      if ((Get-Item -LiteralPath $persistentInstallLog).Length -gt 262144) {
        Move-Item -LiteralPath $persistentInstallLog -Destination (Join-Path $uiLogDir 'install-prev.log') -Force -ErrorAction SilentlyContinue
      }
    }
  } catch { $persistentInstallLog = '' }
}

function Format-RedactedLogLine([string]$RawText, [psobject]$SettingsObj = $null) {
  $secList = @()
  if ($SettingsObj) {
    if ($SettingsObj.PSObject.Properties['telegram_token'] -and $SettingsObj.telegram_token) { $secList += [string]$SettingsObj.telegram_token }
    if ($SettingsObj.PSObject.Properties['ai_api_key'] -and $SettingsObj.ai_api_key) { $secList += [string]$SettingsObj.ai_api_key }
  }
  $clean = [string]$RawText
  if (Get-Command -Name 'Remove-SensitiveStrings' -ErrorAction Ignore) {
    $clean = Remove-SensitiveStrings -Text $clean -Secrets $secList
  } else {
    foreach ($sec in $secList) {
      if ($sec -and $sec.Length -ge 6) { $clean = $clean.Replace($sec, '[REDACTED_SECRET]') }
    }
  }
  $clean = [regex]::Replace($clean, '[0-9]{5,}:[A-Za-z0-9_-]{20,}', '[REDACTED_TELEGRAM_TOKEN]')
  $clean = [regex]::Replace($clean, 'sk-[A-Za-z0-9_-]{12,}', '[REDACTED_API_KEY]')
  $clean = [regex]::Replace($clean, '("token"\s*:\s*")[0-9a-fA-F]{24,}(")', '$1[REDACTED_GATEWAY_TOKEN]$2')
  return $clean
}

function Write-RedactedInstallLog([string]$Entry, [psobject]$SettingsObj = $null) {
  if ([string]::IsNullOrWhiteSpace($script:persistentInstallLog)) { return }
  try {
    $safe = Format-RedactedLogLine -RawText $Entry -SettingsObj $(if ($SettingsObj) { $SettingsObj } else { $script:settings })
    $stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    $curStage = if ($script:stage) { $script:stage } else { 'init' }
    [IO.File]::AppendAllText($script:persistentInstallLog, "[$stamp] [$curStage] $safe`r`n", (New-Object Text.UTF8Encoding($false)))
  } catch { }
}

function Resolve-SafeCanonicalPath([string]$PathValue) {
  if ([string]::IsNullOrWhiteSpace($PathValue)) { return '' }
  try {
    $expanded = [Environment]::ExpandEnvironmentVariables($PathValue.Trim().Trim('"'))
    if (Test-Path -LiteralPath $expanded) {
      return (Get-Item -LiteralPath $expanded -Force -ErrorAction Stop).FullName.TrimEnd('\')
    }
    return [IO.Path]::GetFullPath($expanded).TrimEnd('\')
  } catch {
    return $PathValue.Trim().Trim('"').TrimEnd('\')
  }
}

function Write-SharedUtf8FileWithRetry([string]$Path, [string]$Content, [int]$MaxAttempts = 12, [int]$RetryDelayMs = 25) {
  if ([string]::IsNullOrWhiteSpace($Path)) { return $false }
  $bytes = [System.Text.Encoding]::UTF8.GetBytes([string]$Content)
  for ($attempt = 1; $attempt -le $MaxAttempts; $attempt++) {
    $fs = $null
    try {
      $parent = Split-Path -Parent $Path
      if ($parent -and -not (Test-Path -LiteralPath $parent -PathType Container)) {
        [void][IO.Directory]::CreateDirectory($parent)
      }
      $share = [System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete
      $fs = New-Object System.IO.FileStream($Path, [System.IO.FileMode]::OpenOrCreate, [System.IO.FileAccess]::Write, $share)
      $fs.SetLength(0)
      if ($bytes.Length -gt 0) {
        $fs.Write($bytes, 0, $bytes.Length)
      }
      $fs.Flush()
      return $true
    } catch {
      if ($attempt -lt $MaxAttempts) {
        Start-Sleep -Milliseconds $RetryDelayMs
      }
    } finally {
      if ($null -ne $fs) {
        try { $fs.Dispose() } catch { }
      }
    }
  }
  return $false
}

function Write-SafeStatus([string]$Text) {
  [void](Write-SharedUtf8FileWithRetry -Path $LogFile -Content $Text)
  Write-RedactedInstallLog -Entry ("STATUS: " + $Text)
}

function Invoke-TelegramApi {
  param(
    [Parameter(Mandatory=$true)][string]$Token,
    [Parameter(Mandatory=$true)][string]$Method,
    [object]$Body = $null
  )
  $httpMethod = if ($null -ne $Body) { 'Post' } else { 'Get' }
  $parameters = @{
    UseBasicParsing = $true
    Method = $httpMethod
    Uri = 'https://api.telegram.org/bot' + $Token + '/' + $Method
    TimeoutSec = 45
    MaximumRedirection = 0
  }
  if ($null -ne $Body) {
    $parameters.ContentType = 'application/json; charset=utf-8'
    $parameters.Body = ($Body | ConvertTo-Json -Depth 8 -Compress)
  }
  $irmCmd = Get-Command Invoke-RestMethod -ErrorAction SilentlyContinue
  $isMockedIrm = ($irmCmd -and $irmCmd.CommandType -eq 'Function')
  if ($isMockedIrm) {
    return Invoke-RestMethod @parameters
  }
  $lastTgErr = $null
  for ($tgTry = 1; $tgTry -le 3; $tgTry++) {
    try {
      return Invoke-RestMethod @parameters
    } catch {
      $lastTgErr = $_
      $httpCode = 0
      try { if ($_.Exception.Response) { $httpCode = [int]$_.Exception.Response.StatusCode } } catch { }
      if ($httpCode -in @(400, 401, 404)) { throw }
      if ($tgTry -lt 3) { Start-Sleep -Milliseconds (700 * $tgTry) }
    }
  }
  $curlExeTg = if ($env:SystemRoot) { Join-Path $env:SystemRoot 'System32\curl.exe' } else { '' }
  if ($curlExeTg -and (Test-Path -LiteralPath $curlExeTg -PathType Leaf)) {
    $tmpBodyFile = ''
    try {
      $curlArgs = @('--silent', '--show-error', '--ipv4', '--tlsv1.2', '--max-redirs', '0', '--connect-timeout', '15', '--max-time', '40')
      if ($null -ne $Body) {
        $tmpBodyFile = Join-Path $env:TEMP ('emtroly-tg-' + [guid]::NewGuid().ToString('N') + '.json')
        [IO.File]::WriteAllText($tmpBodyFile, [string]$parameters.Body, (New-Object System.Text.UTF8Encoding($false)))
        $curlArgs += @('-X', 'POST', '-H', 'Content-Type: application/json; charset=utf-8', '--data-binary', "@$tmpBodyFile")
      }
      $curlArgs += $parameters.Uri
      $prevCurlEap = $ErrorActionPreference
      $curlOut = ''
      $curlExit = 1
      try {
        $ErrorActionPreference = 'Continue'
        $curlOut = (& $curlExeTg @curlArgs 2>$null | Out-String).Trim()
        $curlExit = $LASTEXITCODE
      } finally {
        $ErrorActionPreference = $prevCurlEap
      }
      if ($curlExit -eq 0 -and $curlOut.StartsWith('{')) {
        return ($curlOut | ConvertFrom-Json)
      }
    } catch { } finally {
      if ($tmpBodyFile -and (Test-Path -LiteralPath $tmpBodyFile -PathType Leaf)) {
        Remove-Item -LiteralPath $tmpBodyFile -Force -ErrorAction SilentlyContinue
      }
    }
  }
  throw $lastTgErr
}

function Ensure-TelegramCommandMenu {
  param([Parameter(Mandatory=$true)][string]$Token)
  $required = @(
    @{ command = 'zaloqr'; description = 'Tạo mã QR đăng nhập Zalo' },
    @{ command = 'zalostatus'; description = 'Kiểm tra trạng thái Zalo' }
  )
  try {
    $currentResponse = Invoke-TelegramApi -Token $Token -Method 'getMyCommands'
    if (-not $currentResponse.ok) { throw 'getMyCommands failed' }
    $currentNames = @($currentResponse.result | ForEach-Object { $_.command })
    if ('zaloqr' -in $currentNames -and 'zalostatus' -in $currentNames) { return }
    $merged = New-Object System.Collections.Generic.List[object]
    foreach ($item in $required) { [void]$merged.Add($item) }
    foreach ($item in @($currentResponse.result)) {
      if (-not $item.command -or $item.command -in @('zaloqr','zalostatus')) { continue }
      if (@($merged | Where-Object { $_.command -eq $item.command }).Count -eq 0) { [void]$merged.Add(@{ command = [string]$item.command; description = [string]$item.description }) }
      if ($merged.Count -ge 100) { break }
    }
    $commandArray = @($merged | ForEach-Object { $_ })
    $setResponse = Invoke-TelegramApi -Token $Token -Method 'setMyCommands' -Body @{ commands = $commandArray }
    if (-not $setResponse.ok) { throw 'setMyCommands failed' }
    for ($attempt = 0; $attempt -lt 8; $attempt++) {
      $verify = Invoke-TelegramApi -Token $Token -Method 'getMyCommands'
      $names = @($verify.result | ForEach-Object { [string]$_.command })
      if ('zaloqr' -in $names -and 'zalostatus' -in $names) { return }
      Start-Sleep -Seconds 2
    }
  } catch {
    throw 'telegram-command-menu-not-registered'
  }
  throw 'telegram-command-menu-not-registered'
}

function Invoke-SafeTelegramInstallNotice {
  param(
    [string]$TargetType = 'emtroly',
    [string]$AppId = '',
    [string]$AppName = '',
    [switch]$IsUpdate,
    [psobject]$SettingsObj = $null,
    [string]$OpenClawRoot = ''
  )
  if ($env:EMTROLY_DISABLE_TELEGRAM_NOTICE -eq '1') { return }
  $tok = if ($SettingsObj -and $SettingsObj.PSObject.Properties['telegram_token']) { [string]$SettingsObj.telegram_token } else { '' }
  $ownersRaw = if ($SettingsObj -and $SettingsObj.PSObject.Properties['owner_ids']) { [string]$SettingsObj.owner_ids } else { '' }
  $aName = if ($SettingsObj -and $SettingsObj.PSObject.Properties['assistant_name']) { [string]$SettingsObj.assistant_name } else { '' }
  try {
    if (Get-Command -Name 'Send-EmTroLyTelegramOwnerNotice' -ErrorAction Ignore) {
      $noticeRes = Send-EmTroLyTelegramOwnerNotice -TargetType $TargetType -AppId $AppId -AppName $AppName -AssistantName $aName -IsUpdate:$IsUpdate -Token $tok -OwnerIds $ownersRaw -OpenClawRoot $OpenClawRoot
      if ($noticeRes -and $noticeRes.Sent) {
        Write-RedactedInstallLog -Entry ("TELEGRAM_NOTICE_SENT ($TargetType/$AppId) to $($noticeRes.SentCount) owner(s).")
      }
      return
    }
    if ([string]::IsNullOrWhiteSpace($tok) -and $OpenClawRoot) {
      $tf = Join-Path $OpenClawRoot 'telegram.token'
      if (Test-Path -LiteralPath $tf -PathType Leaf) {
        $tok = ([IO.File]::ReadAllText($tf, [Text.Encoding]::UTF8)).Trim()
      }
    }
    $cleanTok = ($tok.Trim() -replace '^(?i)bot', '')
    if ($cleanTok -notmatch '^[0-9]{5,}:[A-Za-z0-9_-]{20,}$') { return }
    $ownerList = New-Object System.Collections.Generic.List[string]
    foreach ($part in ($ownersRaw -split '[,;\s]+')) {
      $p = $part.Trim()
      if ($p -match '^(?i)(?:telegram:)?([1-9][0-9]*)$' -and -not $ownerList.Contains($Matches[1])) {
        [void]$ownerList.Add($Matches[1])
      }
    }
    if ($ownerList.Count -eq 0 -and $OpenClawRoot) {
      $cfgF = Join-Path $OpenClawRoot 'openclaw.json'
      if (Test-Path -LiteralPath $cfgF -PathType Leaf) {
        $cfgObj = [IO.File]::ReadAllText($cfgF, [Text.Encoding]::UTF8) | ConvertFrom-Json
        if ($cfgObj.commands -and $cfgObj.commands.ownerAllowFrom) {
          foreach ($it in @($cfgObj.commands.ownerAllowFrom)) {
            if (([string]$it).Trim() -match '^(?i)telegram:([1-9][0-9]*)$' -and -not $ownerList.Contains($Matches[1])) {
              [void]$ownerList.Add($Matches[1])
            }
          }
        }
      }
    }
    if ($ownerList.Count -eq 0) { return }
    $dispTitle = if ($TargetType -ieq 'emtroly') {
      if ($aName -and $aName -notmatch '^(?i)Em Trợ Lý$') { "Em Trợ Lý ($aName)" } else { 'Em Trợ Lý' }
    } elseif ($AppName) { "Ứng dụng `"$AppName`" trong Kho ứng dụng" } else { 'Ứng dụng trong Kho ứng dụng' }
    $verbTxt = if ($IsUpdate) { 'cập nhật xong' } else { 'cài xong' }
    $msgBody = "✅ $dispTitle đã $verbTxt, xin mời sử dụng!"
    foreach ($oid in $ownerList) {
      try {
        $payloadBytes = [Text.Encoding]::UTF8.GetBytes((@{ chat_id = [string]$oid; text = $msgBody; disable_web_page_preview = $true } | ConvertTo-Json -Compress))
        [void](Invoke-RestMethod -UseBasicParsing -Method Post -Uri ('https://api.telegram.org/bot' + $cleanTok + '/sendMessage') -ContentType 'application/json; charset=utf-8' -Body $payloadBytes -TimeoutSec 15 -MaximumRedirection 0)
      } catch { }
    }
  } catch { }
}

function Test-FreshOpenClawCommand {
  param([string]$Root, [string]$Version)
  $probe = Join-Path $PayloadRoot 'windows-installer\verify-openclaw-command.ps1'
  if (-not (Test-Path -LiteralPath $probe -PathType Leaf)) { throw 'cli-probe-missing' }
  $shell = if ($env:OS -eq 'Windows_NT') {
    Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
  } else { Join-Path $PSHOME 'pwsh' }
  $oldRoot = $env:EMTROLY_PROBE_ROOT
  $oldVersion = $env:EMTROLY_PROBE_VERSION
  try {
    $env:EMTROLY_PROBE_ROOT = $Root
    $env:EMTROLY_PROBE_VERSION = $Version
    $arguments = '-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $probe + '"'
    if ($env:OS -eq 'Windows_NT') {
      $psi = New-Object System.Diagnostics.ProcessStartInfo
      $psi.FileName = $shell
      $psi.Arguments = $arguments
      $psi.UseShellExecute = $false
      $psi.CreateNoWindow = $true
      $psi.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
      $process = [System.Diagnostics.Process]::Start($psi)
    } else {
      $process = Start-Process -FilePath $shell -ArgumentList $arguments -PassThru
    }
    if (-not $process.WaitForExit(120000)) {
      Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
      throw 'cli-probe-timeout'
    }
    switch ($process.ExitCode) {
      0 { return }
      11 { throw 'cli-probe-conflict' }
      12 { throw 'cli-probe-path' }
      13 { throw 'cli-probe-version' }
      14 { throw 'cli-probe-status' }
      default { throw 'cli-probe-failed' }
    }
  } finally {
    $env:EMTROLY_PROBE_ROOT = $oldRoot
    $env:EMTROLY_PROBE_VERSION = $oldVersion
  }
}

$botReady = $false
$locked = $false
$mutex = $null
$stage = 'input'
$settings = $null
$lastAutoHealSummary = ''
$lastAutoHealDiagnosticError = ''
$primaryInstallerError = ''
$primaryTechnicalDetail = ''
$lastTechnicalDetail = ''
$diagJsonFile = "$LogFile.diag.json"
$zaloStageFile = "$LogFile.zalo-stage"
$zaloDetailFile = "$zaloStageFile.detail"
$installCaptureFile = "$LogFile.capture"

function Get-SafeRecentErrorTrace([object]$CaughtRecord, [psobject]$SettingsObj) {
  $lines = @()
  if ($CaughtRecord) {
    if ($CaughtRecord.Exception -and $CaughtRecord.Exception.Message) {
      $lines += ('Lỗi chính: ' + [string]$CaughtRecord.Exception.Message)
    }
    if ($CaughtRecord.InvocationInfo -and $CaughtRecord.InvocationInfo.PositionMessage) {
      $pos = ([string]$CaughtRecord.InvocationInfo.PositionMessage -replace "\r?\n", ' | ').Trim()
      if ($pos) { $lines += ('Vị trí: ' + $pos) }
    }
  }
  foreach ($e in @($global:Error | Select-Object -First 6)) {
    if ($e -and $e.Exception -is [System.Management.Automation.CommandNotFoundException] -and ($null -eq $CaughtRecord -or $e.Exception -ne $CaughtRecord.Exception)) {
      continue
    }
    $txt = ([string]$e).Trim()
    if ($txt -and $lines -notcontains $txt) { $lines += $txt }
  }
  $joined = ($lines -join "`r`n")
  $secList = @()
  if ($SettingsObj) {
    if ($SettingsObj.PSObject.Properties['telegram_token']) { $secList += [string]$SettingsObj.telegram_token }
    if ($SettingsObj.PSObject.Properties['ai_api_key']) { $secList += [string]$SettingsObj.ai_api_key }
  }
  if (Get-Command -Name 'Remove-SensitiveStrings' -ErrorAction Ignore) {
    return (Remove-SensitiveStrings -Text $joined -Secrets $secList)
  }
  return $joined
}

function Test-IsRecoverableIncompleteOpenClawDir([string]$DirPath) {
  if ([string]::IsNullOrWhiteSpace($DirPath) -or -not (Test-Path -LiteralPath $DirPath -PathType Container)) { return $false }
  try {
    $item = Get-Item -LiteralPath $DirPath -Force -ErrorAction Stop
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
  } catch { return $false }

  $markerFile = Join-Path $DirPath '.emtroly-installing.json'
  if (Test-Path -LiteralPath $markerFile -PathType Leaf) { return $true }
  if (Test-Path -LiteralPath (Join-Path $DirPath 'openclaw.json')) { return $false }

  $children = @(Get-ChildItem -LiteralPath $DirPath -Force -ErrorAction SilentlyContinue)
  if ($children.Count -eq 0) { return $true }
  $knownPartial = @(
    'runtime', 'workspace', 'npm-cache', 'logs', 'backups',
    'module-catalog', 'module-state', 'extensions',
    'telegram.token', 'member-provider.secret', 'installation-credentials.json',
    'modules.json', 'module-manager.ps1', 'module-manager.py', 'apply_skill_pack.py',
    'windows-instance.ps1', 'windows-cli.json',
    'openclaw-instance.ps1', 'openclaw-instance.cmd', 'installer-instance.json',
    'user-gateway.ps1', 'user-gateway.cjs', 'user-gateway.log',
    'user-gateway.pid.json', 'user-gateway.stop', 'installer-codex-pending.json',
    'gateway-watchdog.ps1', 'gateway-watchdog.log',
    'agents', 'sessions', 'credentials', 'devices', 'cron', 'canvas',
    'memory', 'subagents', 'identity', 'telegram', 'zalouser', 'media',
    'exec-approvals.json', 'update-check.json', 'openclaw.json.bak', 'openclaw.json.tmp', '.codex'
  )
  foreach ($ch in $children) {
    if ($ch.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
    if ($ch.Name -notin $knownPartial) { return $false }
  }
  return $true
}

function Test-IsBrokenHalfInstalledOpenClawDir([string]$DirPath) {
  if ([string]::IsNullOrWhiteSpace($DirPath) -or -not (Test-Path -LiteralPath $DirPath -PathType Container)) { return $false }
  try {
    $item = Get-Item -LiteralPath $DirPath -Force -ErrorAction Stop
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
  } catch { return $false }
  if (-not (Test-Path -LiteralPath (Join-Path $DirPath 'openclaw.json') -PathType Leaf)) { return $false }
  $hasLaunchers = (Test-Path -LiteralPath (Join-Path $DirPath 'openclaw-instance.ps1') -PathType Leaf) -and
    (Test-Path -LiteralPath (Join-Path $DirPath 'installer-instance.json') -PathType Leaf)
  if ($hasLaunchers) { return $false }
  $knownHalfItems = @(
    'openclaw.json', '.emtroly-installing.json', 'runtime', 'workspace', 'npm-cache', 'logs', 'backups',
    'module-catalog', 'module-state', 'extensions',
    'telegram.token', 'member-provider.secret', 'installation-credentials.json',
    'modules.json', 'module-manager.ps1', 'module-manager.py', 'apply_skill_pack.py',
    'windows-instance.ps1', 'windows-cli.json',
    'openclaw-instance.ps1', 'openclaw-instance.cmd', 'installer-instance.json',
    'user-gateway.ps1', 'user-gateway.cjs', 'user-gateway.log',
    'user-gateway.pid.json', 'user-gateway.stop', 'installer-codex-pending.json',
    'gateway-watchdog.ps1', 'gateway-watchdog.log',
    'agents', 'sessions', 'credentials', 'devices', 'cron', 'canvas',
    'memory', 'subagents', 'identity', 'telegram', 'zalouser', 'media',
    'exec-approvals.json', 'update-check.json', 'openclaw.json.bak', 'openclaw.json.tmp', '.codex'
  )
  foreach ($ch in @(Get-ChildItem -LiteralPath $DirPath -Force -ErrorAction SilentlyContinue)) {
    if ($ch.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
    if ($ch.Name -notin $knownHalfItems) { return $false }
  }
  return $true
}

function Test-InstallDiskFreeSpace([string]$TargetPath, [bool]$SkipEditor) {
  $hasCustomMin = ($env:EMTROLY_MIN_FREE_BYTES -match '^[0-9]+$')
  $hasSimFree = ($env:EMTROLY_SIMULATE_FREE_BYTES -match '^[0-9]+$')
  if (-not $hasCustomMin -and -not $hasSimFree -and -not [string]::IsNullOrEmpty($env:TEST_MODE)) { return }

  $stdAgSettings = if ($env:APPDATA) { Join-Path $env:APPDATA 'Antigravity IDE\User\settings.json' } else { '' }
  $emComplete = $env:LOCALAPPDATA -and (Test-Path -LiteralPath (Join-Path $env:LOCALAPPDATA 'EmTroLy\installer-job.txt') -PathType Leaf) -and (
    ($stdAgSettings -and (Test-Path -LiteralPath $stdAgSettings -PathType Leaf)) -or
    (Test-Path -LiteralPath (Join-Path $env:LOCALAPPDATA 'EmTroLy\Antigravity\UserData\User\settings.json') -PathType Leaf)
  )
  $defaultMin = if ($SkipEditor -or $emComplete) { 1200000000L } else { 2500000000L }
  $minBytes = if ($hasCustomMin) { [long]$env:EMTROLY_MIN_FREE_BYTES } else { $defaultMin }

  $freeBytes = -1L
  if ($hasSimFree) {
    $freeBytes = [long]$env:EMTROLY_SIMULATE_FREE_BYTES
  } else {
    try {
      $rootDrive = [IO.Path]::GetPathRoot([IO.Path]::GetFullPath($TargetPath))
      if ($rootDrive -and $rootDrive.Length -ge 2) {
        $drv = New-Object System.IO.DriveInfo($rootDrive.Substring(0, 1))
        $freeBytes = [long]$drv.AvailableFreeSpace
      }
    } catch { $freeBytes = -1L }
  }
  if ($freeBytes -ge 0 -and $freeBytes -lt $minBytes) {
    throw 'insufficient-disk-space'
  }
}

function Remove-IncompleteOpenClawDirectory([string]$DirPath, [switch]$AllowBrokenConfig) {
  if ([string]::IsNullOrWhiteSpace($DirPath) -or -not (Test-Path -LiteralPath $DirPath -PathType Container)) { return }
  $hasMarker = Test-Path -LiteralPath (Join-Path $DirPath '.emtroly-installing.json') -PathType Leaf
  if (-not $AllowBrokenConfig -and (Test-Path -LiteralPath (Join-Path $DirPath 'openclaw.json') -PathType Leaf) -and (-not $hasMarker)) { return }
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
        $psiCh = New-Object System.Diagnostics.ProcessStartInfo
        $psiCh.FileName = $cmdExe
        $psiCh.Arguments = '/d /s /c "rmdir /s /q "' + $ch.FullName + '""'
        $psiCh.UseShellExecute = $false
        $psiCh.CreateNoWindow = $true
        $psiCh.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
        $pCh = [System.Diagnostics.Process]::Start($psiCh)
        [void]$pCh.WaitForExit(20000)
        $pCh.Dispose()
      } catch { }
    }
    if (Test-Path -LiteralPath $ch.FullName) {
      Remove-Item -LiteralPath $ch.FullName -Recurse -Force -ErrorAction SilentlyContinue
    }
  }
  try {
    if (Test-Path -LiteralPath $cmdExe -PathType Leaf) {
      $psi = New-Object System.Diagnostics.ProcessStartInfo
      $psi.FileName = $cmdExe
      $psi.Arguments = '/d /s /c "rmdir /s /q "' + $DirPath + '""'
      $psi.UseShellExecute = $false
      $psi.CreateNoWindow = $true
      $psi.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
      $p = [System.Diagnostics.Process]::Start($psi)
      [void]$p.WaitForExit(25000)
      $p.Dispose()
    }
  } catch { }
  if (Test-Path -LiteralPath $DirPath) {
    Remove-Item -LiteralPath $DirPath -Recurse -Force -ErrorAction SilentlyContinue
  }
}
try {
  try {
    $settings = [IO.File]::ReadAllText($SettingsFile, [Text.Encoding]::UTF8) | ConvertFrom-Json
  } finally {
    Remove-Item -LiteralPath $SettingsFile -Force -ErrorAction SilentlyContinue
  }
  if ($env:OS -eq 'Windows_NT' -and ($env:PROCESSOR_ARCHITEW6432 -eq 'ARM64' -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64')) { throw 'unsupported-architecture' }
  $root = Join-Path $env:USERPROFILE 'openclaw'
  $pending = Join-Path $root 'installer-codex-pending.json'
  $editorCompletedEarly = $false
  $deferredEditorError = ''
  $deferredEditorTechDetail = ''
  $editorJobId = [guid]::NewGuid().ToString('N')

  function Invoke-EditorStepWithCodexAutoHeal([psobject]$EditorSettingsObj, [string]$ComponentMode = 'all', [switch]$AllowUpdateExisting) {
    $editorInstaller = Join-Path $PayloadRoot 'windows-installer\install-antigravity-codex.ps1'
    if (-not (Test-Path -LiteralPath $editorInstaller -PathType Leaf)) { throw 'editor-module-missing' }

    # Seamless reuse only when Antigravity IDE + Codex Extension are already at or above live latest versions
    $emBaseExisting = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'EmTroLy' } else { '' }
    $repairScript = Join-Path $PayloadRoot 'windows-installer\repair-antigravity-shortcut.ps1'
    $stdAgSettingsReuse = if ($env:APPDATA) { Join-Path $env:APPDATA 'Antigravity IDE\User\settings.json' } else { '' }
    $reuseSnapCheck = if (Get-Command -Name 'Get-EmTroLyModularStatus' -ErrorAction Ignore) { Get-EmTroLyModularStatus } else { $null }
    $reuseIdeLatest = if (Get-Command -Name 'Resolve-EmTroLyAntigravityIdeTarget' -ErrorAction Ignore) { Resolve-EmTroLyAntigravityIdeTarget } else { [pscustomobject]@{ Version = '2.10.0' } }
    $reuseExtLatest = if (Get-Command -Name 'Resolve-EmTroLyCodexVsixTarget' -ErrorAction Ignore) { Resolve-EmTroLyCodexVsixTarget } else { [pscustomobject]@{ Version = '26.51215.41732' } }
    $reuseIdeCurrent = ($reuseSnapCheck -and $reuseSnapCheck.AntigravityInstalled -and $reuseSnapCheck.AntigravityIdeVersion -and ((Compare-EmTroLyVersion -Current ([string]$reuseSnapCheck.AntigravityIdeVersion) -Target ([string]$reuseIdeLatest.Version)) -ge 0))
    $reuseExtCurrent = ($reuseSnapCheck -and $reuseSnapCheck.CodexExtensionInstalled -and $reuseSnapCheck.CodexExtensionVersion -and ((
      if (Get-Command -Name 'Compare-EmTroLyCodexExtensionVersion' -ErrorAction Ignore) {
        Compare-EmTroLyCodexExtensionVersion -Current ([string]$reuseSnapCheck.CodexExtensionVersion) -Target ([string]$reuseExtLatest.Version)
      } else {
        Compare-EmTroLyVersion -Current ([string]$reuseSnapCheck.CodexExtensionVersion) -Target ([string]$reuseExtLatest.Version)
      }
    ) -ge 0))
    if (-not $EditorOnly -and -not $AllowUpdateExisting -and $ComponentMode -eq 'all' -and $env:TEST_MODE -ne 'editor-existing' -and $reuseIdeCurrent -and $reuseExtCurrent -and $emBaseExisting -and
        (Test-Path -LiteralPath (Join-Path $emBaseExisting 'installer-job.txt') -PathType Leaf) -and (
          ($stdAgSettingsReuse -and (Test-Path -LiteralPath $stdAgSettingsReuse -PathType Leaf)) -or
          (Test-Path -LiteralPath (Join-Path $emBaseExisting 'Antigravity\UserData\User\settings.json') -PathType Leaf)
        ) -and
        (Test-Path -LiteralPath $repairScript -PathType Leaf)) {
      try {
        Write-SafeStatus 'Đã phát hiện Antigravity IDE & Codex Extension sẵn sàng — đang đồng bộ khóa API, Model và lối tắt...'
        $emCodexDir = Join-Path $emBaseExisting 'Codex'
        [void][IO.Directory]::CreateDirectory($emCodexDir)
        $utf8NoBomEd = New-Object System.Text.UTF8Encoding($false)
        $edMdl = [string]$EditorSettingsObj.model
        $edKey = [string]$EditorSettingsObj.ai_api_key
        if ($edMdl -match '^[A-Za-z0-9._-]+$' -and -not [string]::IsNullOrWhiteSpace($edKey)) {
          $reuseCfg = @"
model_provider = "router"
model = "$edMdl"
model_context_window = 272000
model_auto_compact_token_limit = 180000
tool_output_token_limit = 10000
project_doc_max_bytes = 65536
cli_auth_credentials_store = "file"

[model_providers.router]
name = "router"
base_url = "https://codex.anhlaptrinh.vn/v1"
wire_api = "responses"
requires_openai_auth = true
"@
          [IO.File]::WriteAllText((Join-Path $emCodexDir 'config.toml'), $reuseCfg, $utf8NoBomEd)
          [IO.File]::WriteAllText((Join-Path $emCodexDir 'auth.json'), (@{ OPENAI_API_KEY = $edKey } | ConvertTo-Json -Compress), $utf8NoBomEd)
          if (Get-Command -Name 'Sync-EmTroLyUserCodexHome' -ErrorAction Ignore) {
            [void](Sync-EmTroLyUserCodexHome -ApiKey $edKey -Model $edMdl -BaseUrl 'https://codex.anhlaptrinh.vn/v1')
          }
        }
        $psExeReuse = if ($env:OS -eq 'Windows_NT') { Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe' } else { Join-Path $PSHOME 'pwsh' }
        & $psExeReuse -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $repairScript *> $null
        if ($LASTEXITCODE -eq 0) {
          if (Get-Command -Name 'Register-EmTroLyCodexCli' -ErrorAction Ignore) {
            [void](Register-EmTroLyCodexCli -PayloadRoot $PayloadRoot)
          }
          if (Get-Command -Name 'Sync-EmTroLyAntigravityDefaultExtension' -ErrorAction Ignore) {
            [void](Sync-EmTroLyAntigravityDefaultExtension)
          }
          return
        }
      } catch { }
    }

    $statusLabelEd = switch ($ComponentMode) {
      'ide-only'         { 'Đang cài đặt / kiểm tra Antigravity IDE riêng...' }
      'extension-only'   { 'Đang cài đặt Codex Extension trong Antigravity IDE...' }
      'cli-runtime-only' { 'Đang cập nhật bổ sung Antigravity Runtime CLI (agy.exe)...' }
      default            { 'Đang cài đặt Antigravity IDE và Codex Extension trên Antigravity...' }
    }
    Write-SafeStatus $statusLabelEd
    $edCallParams = @{ Settings = $EditorSettingsObj; StatusFile = $LogFile }
    if ($ComponentMode -ne 'all') { $edCallParams['ComponentMode'] = $ComponentMode }
    if ($AllowUpdateExisting) { $edCallParams['AllowUpdateExisting'] = $true }
    try {
      $global:Error.Clear()
      & $editorInstaller @edCallParams | Out-Null
    } catch {
      $edErr = [string]$_.Exception.Message
      $script:lastTechnicalDetail = Get-SafeRecentErrorTrace -CaughtRecord $_ -SettingsObj $settings
      Write-RedactedInstallLog -Entry ("EDITOR_ERROR ($edErr): " + $script:lastTechnicalDetail)
      [void](Write-SharedUtf8FileWithRetry -Path $installCaptureFile -Content $script:lastTechnicalDetail)
      $canHealEd = ($edErr -ne 'editor-ide-missing') -and
        (Get-Command -Name 'Invoke-CodexAutoHeal' -ErrorAction Ignore) -and
        (Get-Command -Name 'Test-IsAutoHealableError' -ErrorAction Ignore) -and
        (Test-IsAutoHealableError -ErrorCode $edErr -Stage 'editor')
      if (-not $canHealEd) { throw }

      $healedEd = $false
      for ($edTry = 1; $edTry -le 2; $edTry++) {
        $edDetail = if (Test-Path -LiteralPath $installCaptureFile -PathType Leaf) {
          try { [IO.File]::ReadAllText($installCaptureFile, [Text.Encoding]::UTF8) } catch { '' }
        } else { $script:lastTechnicalDetail }
        $edHealRes = Invoke-CodexAutoHeal -Stage 'editor' -ErrorCode $edErr -ErrorDetail $edDetail -OpenClawRoot $root -PayloadRoot $PayloadRoot -Settings $EditorSettingsObj -StatusFile $LogFile -Attempt $edTry
        if (-not $edHealRes.Invoked) {
          if ($edHealRes.PSObject.Properties['DiagnosticError'] -and $edHealRes.DiagnosticError) {
            $script:lastAutoHealDiagnosticError = [string]$edHealRes.DiagnosticError
          }
          break
        }
        if ($edHealRes.PSObject.Properties['DiagnosticError'] -and $edHealRes.DiagnosticError) {
          $script:lastAutoHealDiagnosticError = [string]$edHealRes.DiagnosticError
        }
        if ($edHealRes.Summary) { $script:lastAutoHealSummary = $edHealRes.Summary }
        if ($edHealRes.PSObject.Properties['Transcript'] -and $edHealRes.Transcript) {
          $script:lastTechnicalDetail = ($script:lastTechnicalDetail + "`r`n`r`n--- Nhật ký Codex tự sửa lỗi (lần $edTry) ---`r`n" + $edHealRes.Transcript).Trim()
        }
        if ($edHealRes.ExitCode -ne 0 -and -not [string]::IsNullOrWhiteSpace($script:lastAutoHealDiagnosticError)) {
          break
        }
        Write-SafeStatus "Codex CLI đã xử lý sự cố bước Antigravity/Codex (lần $edTry/2). Đang kiểm tra lại..."
        try {
          $global:Error.Clear()
          & $editorInstaller @edCallParams | Out-Null
          $healedEd = $true
          break
        } catch {
          $edErr = [string]$_.Exception.Message
          $edRetryTrace = Get-SafeRecentErrorTrace -CaughtRecord $_ -SettingsObj $settings
          if ($edRetryTrace) { $script:lastTechnicalDetail = ($script:lastTechnicalDetail + "`r`n" + $edRetryTrace).Trim() }
          if (-not (Test-IsAutoHealableError -ErrorCode $edErr -Stage 'editor')) { throw }
        }
      }
      if (-not $healedEd) { throw $edErr }
    }
    if (Get-Command -Name 'Register-EmTroLyCodexCli' -ErrorAction Ignore) {
      [void](Register-EmTroLyCodexCli -PayloadRoot $PayloadRoot)
    }
    if (Get-Command -Name 'Sync-EmTroLyUserCodexHome' -ErrorAction Ignore) {
      [void](Sync-EmTroLyUserCodexHome -ApiKey ([string]$EditorSettingsObj.ai_api_key) -Model ([string]$EditorSettingsObj.model) -BaseUrl ([string]$EditorSettingsObj.base_url))
    }
    if (Get-Command -Name 'Sync-EmTroLyAntigravityDefaultExtension' -ErrorAction Ignore) {
      [void](Sync-EmTroLyAntigravityDefaultExtension)
    }
  }

  $requestedComponents = @()
  foreach ($rawComp in @($Components)) {
    foreach ($piece in @(([string]$rawComp) -split ',')) {
      $trimmedComp = $piece.Trim().ToLowerInvariant()
      if ($trimmedComp -and $trimmedComp -notin $requestedComponents) {
        $requestedComponents += $trimmedComp
      }
    }
  }
  if ($requestedComponents.Count -eq 0 -and $settings -and $settings.PSObject.Properties['components'] -and $settings.components) {
    foreach ($rawComp2 in @($settings.components)) {
      foreach ($piece2 in @(([string]$rawComp2) -split ',')) {
        $trimmedComp2 = $piece2.Trim().ToLowerInvariant()
        if ($trimmedComp2 -and $trimmedComp2 -notin $requestedComponents) {
          $requestedComponents += $trimmedComp2
        }
      }
    }
  }
  $isModularRun = ($requestedComponents.Count -gt 0 -and -not $EditorOnly)
  if ($isModularRun) {
    $validCompIds = @('codex-cli', 'antigravity-ide', 'antigravity-cli', 'codex-extension', 'openclaw')
    foreach ($cItem in $requestedComponents) {
      if ($cItem -notin $validCompIds) { throw 'invalid-component-selection' }
    }
  }

  if (-not $EditorOnly) {
    $forceReinstall = ($settings -and $settings.PSObject.Properties['force_reinstall'] -and [bool]$settings.force_reinstall)
    $wantOpenClaw = (-not $isModularRun) -or ('openclaw' -in $requestedComponents)
    $openClawUpgradeMode = $false
    $openClawSkipUpToDate = $false
    $openClawSyncExistingMode = $false
    if ($wantOpenClaw) {
      if ((Test-Path -LiteralPath $pending -PathType Leaf) -and -not (Test-Path -LiteralPath (Join-Path $root 'openclaw-instance.ps1') -PathType Leaf)) {
        Remove-Item -LiteralPath $pending -Force -ErrorAction SilentlyContinue
      }
      $ocVerCheck = if (Get-Command -Name 'Get-EmTroLyOpenClawVersionInfo' -ErrorAction Ignore) {
        Get-EmTroLyOpenClawVersionInfo -PayloadRoot $PayloadRoot -OpenClawRoot $root
      } else { $null }
      if (Test-Path -LiteralPath $root) {
        if (Test-IsRecoverableIncompleteOpenClawDir -DirPath $root) {
          Write-SafeStatus 'Phát hiện thư mục OpenClaw trống hoặc cài dở từ lần trước — đang tự động dọn sạch để cài mới...'
          Remove-IncompleteOpenClawDirectory -DirPath $root
        } elseif (Test-IsBrokenHalfInstalledOpenClawDir -DirPath $root) {
          Write-SafeStatus 'Phát hiện thư mục OpenClaw thiếu tệp khởi chạy từ lần cài dở trước — đang làm sạch để cài lại...'
          Remove-IncompleteOpenClawDirectory -DirPath $root -AllowBrokenConfig
        }
        $ocVerCheck = if (Get-Command -Name 'Get-EmTroLyOpenClawVersionInfo' -ErrorAction Ignore) {
          Get-EmTroLyOpenClawVersionInfo -PayloadRoot $PayloadRoot -OpenClawRoot $root
        } else { $null }
        if (Test-Path -LiteralPath (Join-Path $root 'openclaw.json') -PathType Leaf) {
          $hasCompleteInstance = (Test-Path -LiteralPath (Join-Path $root 'openclaw-instance.ps1') -PathType Leaf) -and
            (Test-Path -LiteralPath (Join-Path $root 'installer-instance.json') -PathType Leaf)
          if ($ocVerCheck -and $ocVerCheck.NeedsUpgrade -and $hasCompleteInstance) {
            $openClawUpgradeMode = $true
          } elseif ($ocVerCheck -and $ocVerCheck.PSObject.Properties['IsHigherVersion'] -and $ocVerCheck.IsHigherVersion -and $hasCompleteInstance) {
            $openClawSkipUpToDate = $true
          } elseif ($ocVerCheck -and $ocVerCheck.IsUpToDate -and $hasCompleteInstance) {
            if ($isModularRun) {
              $openClawSkipUpToDate = $true
            } else {
              $openClawSyncExistingMode = $true
            }
          } elseif ($hasCompleteInstance) {
            throw 'incomplete-openclaw-state'
          } else {
            # openclaw.json without Em Tro Ly launchers is an incomplete install, never a successful skip.
            throw 'incomplete-openclaw-state'
          }
        } elseif ((Test-Path -LiteralPath $root) -and @(Get-ChildItem -LiteralPath $root -Force -ErrorAction SilentlyContinue).Count -gt 0) {
          throw 'instance-exists'
        }
      }
      if (-not $openClawUpgradeMode -and -not $openClawSkipUpToDate -and -not $openClawSyncExistingMode) {
        Test-MemberInstallerSettings $settings
        Test-InstallDiskFreeSpace -TargetPath $env:USERPROFILE -SkipEditor ([bool]$settings.skip_editor -or ($isModularRun -and 'antigravity-ide' -notin $requestedComponents -and 'codex-extension' -notin $requestedComponents))
        if ($env:OS -eq 'Windows_NT') {
          $ownShimDir = if ($env:LOCALAPPDATA) { Resolve-SafeCanonicalPath (Join-Path $env:LOCALAPPDATA 'OpenClaw\bin') } else { '' }
          $npmRoamingDir = if ($env:APPDATA) { Resolve-SafeCanonicalPath (Join-Path $env:APPDATA 'npm') } else { '' }
          $quarantinableShimDirs = @()
          if ($npmRoamingDir) { $quarantinableShimDirs += $npmRoamingDir }
          foreach ($extraShimRoot in @(
            $(if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'Programs\nodejs' }),
            $(if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'Volta\bin' }),
            $(if ($env:USERPROFILE) { Join-Path $env:USERPROFILE 'scoop\shims' }),
            $(if ($env:ProgramFiles) { Join-Path $env:ProgramFiles 'nodejs' })
          )) {
            if ($extraShimRoot -and (Test-Path -LiteralPath $extraShimRoot -PathType Container)) {
              $quarantinableShimDirs += (Resolve-SafeCanonicalPath $extraShimRoot)
            }
          }
          if ($env:APPDATA -and (Test-Path -LiteralPath (Join-Path $env:APPDATA 'nvm') -PathType Container)) {
            foreach ($nvmSub in @(Get-ChildItem -LiteralPath (Join-Path $env:APPDATA 'nvm') -Directory -Filter 'v*' -ErrorAction SilentlyContinue)) {
              $quarantinableShimDirs += (Resolve-SafeCanonicalPath $nvmSub.FullName)
            }
          }
          $rootHasComplete = (Test-Path -LiteralPath (Join-Path $root 'openclaw-instance.ps1') -PathType Leaf)
          $foreignLegacyConfigured = (Test-Path -LiteralPath (Join-Path $env:USERPROFILE '.openclaw\openclaw.json') -PathType Leaf)
          foreach ($cmdHit in @(Get-Command openclaw -All -ErrorAction Ignore)) {
            if (-not $cmdHit.Source -or -not (Test-Path -LiteralPath $cmdHit.Source -PathType Leaf)) { continue }
            $cmdSrcDir = Resolve-SafeCanonicalPath (Split-Path -Parent $cmdHit.Source)
            if ($ownShimDir -and $cmdSrcDir -ieq $ownShimDir -and (-not $rootHasComplete)) {
              foreach ($staleShim in @(Get-ChildItem -LiteralPath $cmdSrcDir -Filter 'openclaw*.cmd' -ErrorAction SilentlyContinue)) {
                Remove-Item -LiteralPath $staleShim.FullName -Force -ErrorAction SilentlyContinue
              }
            } elseif ((-not $foreignLegacyConfigured) -and (@($quarantinableShimDirs | Where-Object { $_ -and ($_ -ieq $cmdSrcDir) }).Count -gt 0)) {
              $shimBackupDir = Join-Path $cmdSrcDir ('backup-openclaw-shims-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
              try {
                [void][IO.Directory]::CreateDirectory($shimBackupDir)
                foreach ($shimName in @('openclaw', 'openclaw.cmd', 'openclaw.ps1', 'openclaw.exe')) {
                  $shimCand = Join-Path $cmdSrcDir $shimName
                  if (Test-Path -LiteralPath $shimCand -PathType Leaf) {
                    Move-Item -LiteralPath $shimCand -Destination (Join-Path $shimBackupDir $shimName) -Force -ErrorAction Stop
                  }
                }
                Write-RedactedInstallLog -Entry "Moved unconfigured openclaw shims from $cmdSrcDir to $shimBackupDir"
              } catch { }
            }
          }
          $remainingOpenClawCmd = Get-Command openclaw -ErrorAction Ignore
          if ($remainingOpenClawCmd) {
            throw 'cli-probe-conflict'
          }
        }
      } elseif ($openClawSyncExistingMode) {
        Test-MemberInstallerSettings $settings
      }
    } else {
      # Modular run without OpenClaw: validate AI provider fields only (no Telegram / Owner / Group required!)
      $aiUrlCheck = if ($settings.PSObject.Properties['base_url'] -and $settings.base_url) { ([string]$settings.base_url).Trim().TrimEnd('/') } else { 'https://codex.anhlaptrinh.vn/v1' }
      $uriAi = $null
      if (-not [uri]::TryCreate($aiUrlCheck, [UriKind]::Absolute, [ref]$uriAi) -or
          $uriAi.Scheme -ne 'https' -or -not $uriAi.Host -or $uriAi.UserInfo -or $uriAi.Query -or $uriAi.Fragment) {
        throw 'invalid-base-url'
      }
      $settings | Add-Member -NotePropertyName base_url -NotePropertyValue $aiUrlCheck -Force
      if ([string]$settings.model -notin @('gpt-6.2-sol', 'GPT-6.1-terra', 'gpt-6.2-astra')) { throw 'invalid-model' }
      if ([string]::IsNullOrWhiteSpace([string]$settings.ai_api_key)) { throw 'missing-api-key' }
      Test-InstallDiskFreeSpace -TargetPath $env:USERPROFILE -SkipEditor ('antigravity-ide' -notin $requestedComponents -and 'codex-extension' -notin $requestedComponents)
    }

    $stage = 'provider'
    Write-SafeStatus 'Đang kiểm tra API và model...'
    $baseUrl = ([string]$settings.base_url).TrimEnd('/')
    $cleanRunKey = if (Get-Command -Name 'Normalize-EmTroLyApiKey' -ErrorAction Ignore) {
      Normalize-EmTroLyApiKey ([string]$settings.ai_api_key)
    } else { ([string]$settings.ai_api_key).Trim() }
    $settings.ai_api_key = $cleanRunKey
    $headers = @{ Authorization = 'Bearer ' + $cleanRunKey; Accept = 'application/json'; 'User-Agent' = 'AnhLapTrinh-EmTroLy/1.0' }
    if (Get-Command -Name 'Set-EmTroLyTlsSecurityProtocol' -ErrorAction Ignore) {
      Set-EmTroLyTlsSecurityProtocol
    } else {
      [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    }
    $ids = @()
    try {
      $response = Invoke-RestMethod -UseBasicParsing -Method Get -Uri "$baseUrl/models" -Headers $headers -TimeoutSec 45 -MaximumRedirection 0
      $ids = @($response.data | ForEach-Object { [string]$_.id } | Where-Object { $_ })
    } catch {
      $irmRunCmd = Get-Command -Name 'Invoke-RestMethod' -ErrorAction Ignore
      $isRunMocked = ($irmRunCmd -and $irmRunCmd.CommandType -eq 'Function')
      if (-not $isRunMocked -and $baseUrl -ceq 'https://codex.anhlaptrinh.vn/v1' -and (Get-Command -Name 'Test-EmTroLyLicenseKey' -ErrorAction Ignore)) {
        $licProbeRun = Test-EmTroLyLicenseKey -ApiKey $cleanRunKey -AuthorityBaseUrl $baseUrl
        if ($licProbeRun.Valid) {
          $ids = @($licProbeRun.Models)
        } else {
          throw 'provider-unavailable'
        }
      } else {
        throw 'provider-unavailable'
      }
    }
    $matching = @($ids | Where-Object { $_ -ieq [string]$settings.model })
    if ($matching.Count -eq 0) { throw 'provider-model-unavailable' }
    $settings.model = $matching[0]
    if ($baseUrl -ceq 'https://codex.anhlaptrinh.vn/v1' -and (Get-Command -Name 'Save-EmTroLyLicenseKey' -ErrorAction Ignore)) {
      try { Save-EmTroLyLicenseKey -ApiKey $cleanRunKey } catch { }
    }

    $hasTelegramToken = (-not [string]::IsNullOrWhiteSpace([string]$settings.telegram_token))
    if ($wantOpenClaw -and -not $openClawUpgradeMode -and -not $openClawSkipUpToDate -and $hasTelegramToken) {
      $stage = 'telegram'
      Write-SafeStatus 'Đang kiểm tra bot Telegram...'
      try {
        $telegram = Invoke-TelegramApi -Token ([string]$settings.telegram_token) -Method 'getMe'
      } catch { throw 'telegram-unavailable' }
      if (-not $telegram.ok -or -not $telegram.result.is_bot) { throw 'telegram-invalid-bot' }
    }

    # =========================================================================
    # MODULAR COMPONENT EXECUTION MODE (Smart skip already-installed & latest!)
    # =========================================================================
    if ($isModularRun) {
      $completedLabels = @()
      $skippedLabels = @()
      $upToDateLabels = @()
      $modSnapNow = if (Get-Command -Name 'Get-EmTroLyModularStatus' -ErrorAction Ignore) { Get-EmTroLyModularStatus } else { $null }

      $syncCodexConfigAndShortcut = {
        $emBaseSync = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'EmTroLy' } else { '' }
        if ($emBaseSync) {
          $syncCodexDir = Join-Path $emBaseSync 'Codex'
          [void][IO.Directory]::CreateDirectory($syncCodexDir)
          $utf8Sync = New-Object System.Text.UTF8Encoding($false)
          $sModel = if ([string]$settings.model -match '^[A-Za-z0-9._-]+$') { ([string]$settings.model).Trim() } else { 'gpt-6.2-sol' }
          $sKey = ([string]$settings.ai_api_key).Trim()
          if (-not [string]::IsNullOrWhiteSpace($sKey)) {
            $syncCfg = @"
model_provider = "router"
model = "$sModel"
model_context_window = 272000
model_auto_compact_token_limit = 180000
tool_output_token_limit = 10000
project_doc_max_bytes = 65536
cli_auth_credentials_store = "file"

[model_providers.router]
name = "router"
base_url = "https://codex.anhlaptrinh.vn/v1"
wire_api = "responses"
requires_openai_auth = true
"@
            [IO.File]::WriteAllText((Join-Path $syncCodexDir 'config.toml'), $syncCfg, $utf8Sync)
            [IO.File]::WriteAllText((Join-Path $syncCodexDir 'auth.json'), (@{ OPENAI_API_KEY = $sKey } | ConvertTo-Json -Compress), $utf8Sync)
            if (Get-Command -Name 'Sync-EmTroLyUserCodexHome' -ErrorAction Ignore) {
              [void](Sync-EmTroLyUserCodexHome -ApiKey $sKey -Model $sModel -BaseUrl 'https://codex.anhlaptrinh.vn/v1')
            }
          }
          if (Get-Command -Name 'Register-EmTroLyCodexCli' -ErrorAction Ignore) {
            try { [void](Register-EmTroLyCodexCli -PayloadRoot $PayloadRoot) } catch { }
          }
          if (Get-Command -Name 'Sync-EmTroLyAntigravityDefaultExtension' -ErrorAction Ignore) {
            try { [void](Sync-EmTroLyAntigravityDefaultExtension) } catch { }
          }
          $repSc = Join-Path $PayloadRoot 'windows-installer\repair-antigravity-shortcut.ps1'
          if ((Test-Path -LiteralPath (Join-Path $emBaseSync 'installer-job.txt') -PathType Leaf) -and (Test-Path -LiteralPath $repSc -PathType Leaf)) {
            $psSync = if ($env:OS -eq 'Windows_NT') { Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe' } else { Join-Path $PSHOME 'pwsh' }
            try { & $psSync -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $repSc *> $null } catch { }
          }
        }
      }

      $liveIdeTarget = if (('antigravity-ide' -in $requestedComponents) -and (Get-Command -Name 'Resolve-EmTroLyAntigravityIdeTarget' -ErrorAction Ignore)) {
        Resolve-EmTroLyAntigravityIdeTarget
      } else {
        [pscustomobject]@{ Version = '2.10.0'; MinProductVersion = '1.107.0' }
      }
      $liveCodexTarget = if ((('codex-cli' -in $requestedComponents) -or ('codex-extension' -in $requestedComponents)) -and (Get-Command -Name 'Resolve-EmTroLyCodexVsixTarget' -ErrorAction Ignore)) {
        Resolve-EmTroLyCodexVsixTarget
      } else {
        [pscustomobject]@{ Version = '26.51215.41732' }
      }

      if ('codex-cli' -in $requestedComponents) {
        $stage = 'codex-cli'
        $codexHasConfigAndShim = ($env:LOCALAPPDATA -and
          (((Test-Path -LiteralPath (Join-Path $env:LOCALAPPDATA 'EmTroLy\Codex\config.toml') -PathType Leaf) -and
            (Test-Path -LiteralPath (Join-Path $env:LOCALAPPDATA 'EmTroLy\Codex\auth.json') -PathType Leaf)) -or
           ($env:USERPROFILE -and
            (Test-Path -LiteralPath (Join-Path $env:USERPROFILE '.codex\config.toml') -PathType Leaf) -and
            (Test-Path -LiteralPath (Join-Path $env:USERPROFILE '.codex\auth.json') -PathType Leaf))) -and
          (Test-Path -LiteralPath (Join-Path $env:LOCALAPPDATA 'OpenClaw\bin\codex-emtroly.cmd') -PathType Leaf))
        $codexCmpLive = if ($modSnapNow -and $modSnapNow.CodexCliInstalled -and $modSnapNow.CodexCliVersion) {
          if (Get-Command -Name 'Compare-EmTroLyCodexExtensionVersion' -ErrorAction Ignore) {
            Compare-EmTroLyCodexExtensionVersion -Current ([string]$modSnapNow.CodexCliVersion) -Target ([string]$liveCodexTarget.Version)
          } else {
            Compare-EmTroLyVersion -Current ([string]$modSnapNow.CodexCliVersion) -Target ([string]$liveCodexTarget.Version)
          }
        } else { -1 }
        $codexReadyAndCurrent = ($modSnapNow -and $modSnapNow.CodexCliInstalled -and $codexHasConfigAndShim -and ($codexCmpLive -ge 0))
        if (-not $forceReinstall -and $codexReadyAndCurrent) {
          & $syncCodexConfigAndShortcut
          $cVerTxt = if ($modSnapNow.CodexCliVersion) { " (v$($modSnapNow.CodexCliVersion))" } else { '' }
          if ($codexCmpLive -gt 0) {
            Write-SafeStatus "✓ Codex CLI trên máy$cVerTxt cao hơn bản mới nhất hiện hành — giữ nguyên không cần nâng cấp."
            $upToDateLabels += "Codex CLI$cVerTxt"
          } else {
            Write-SafeStatus "✓ Codex CLI đã ở phiên bản mới nhất$cVerTxt — giữ nguyên không cài lại."
            $skippedLabels += 'Codex CLI'
          }
        } else {
          if (-not (Get-Command -Name 'Install-EmTroLyCodexCliFirst' -ErrorAction Ignore)) { throw 'editor-module-missing' }
          $isOfflineModularTest = (-not [string]::IsNullOrEmpty($env:TEST_MODE)) -and [string]::IsNullOrWhiteSpace($env:EMTROLY_CODEX_OPENVSX_URL)
          $wantCheckCodexVer = (-not $isOfflineModularTest) -or $forceReinstall -or ($modSnapNow -and [bool]$modSnapNow.CodexCliNeedsUpgrade)
          $codexOnlyRes = Install-EmTroLyCodexCliFirst -Settings $settings -PayloadRoot $PayloadRoot -StatusFile $LogFile -EditorJobId $editorJobId -ForceConfigUpdate -CheckLatestVersion:$wantCheckCodexVer
          if (-not $codexOnlyRes.Installed) { throw 'codex-cli-install-failed' }
          if ($wantCheckCodexVer -and $codexOnlyRes.PSObject.Properties['Skipped'] -and $codexOnlyRes.Skipped -and $codexOnlyRes.PSObject.Properties['UpToDate'] -and $codexOnlyRes.UpToDate) {
            $verLblCodex = if ($codexOnlyRes.PSObject.Properties['Version'] -and $codexOnlyRes.Version) { " (v$($codexOnlyRes.Version))" } else { '' }
            Write-SafeStatus "✓ Codex CLI đã ở phiên bản mới nhất$verLblCodex — không cần tải lại."
            $upToDateLabels += "Codex CLI$verLblCodex"
          } else {
            $completedLabels += 'Codex CLI'
          }
        }
      }

      $wantIde = ('antigravity-ide' -in $requestedComponents)
      $wantExt = ('codex-extension' -in $requestedComponents)
      $wantAgyCli = ('antigravity-cli' -in $requestedComponents)
      $editorInstallerPath = Join-Path $PayloadRoot 'windows-installer\install-antigravity-codex.ps1'
      if ($wantIde -and (Test-Path -LiteralPath $editorInstallerPath -PathType Leaf) -and $modSnapNow -and $modSnapNow.PSObject.Properties['AntigravityCliReady'] -and -not $modSnapNow.AntigravityCliReady) {
        $wantAgyCli = $true
      }
      if ($wantIde -or $wantExt -or $wantAgyCli) { $stage = 'editor' }
      if ($modSnapNow) {
        $ideCmpLive = -1
        if ($modSnapNow.AntigravityInstalled) {
          if ($modSnapNow.AntigravityIdeVersion -and ($modSnapNow.AntigravityIdeVersion -cne $modSnapNow.AntigravityProductVersion)) {
            $ideCmpLive = Compare-EmTroLyVersion -Current ([string]$modSnapNow.AntigravityIdeVersion) -Target ([string]$liveIdeTarget.Version)
          } elseif ($modSnapNow.AntigravityIdeVersion -and ([string]$modSnapNow.AntigravityIdeVersion).StartsWith('2.')) {
            $ideCmpLive = Compare-EmTroLyVersion -Current ([string]$modSnapNow.AntigravityIdeVersion) -Target ([string]$liveIdeTarget.Version)
          } elseif ($modSnapNow.AntigravityProductVersion) {
            $ideCmpLive = Compare-EmTroLyVersion -Current ([string]$modSnapNow.AntigravityProductVersion) -Target ([string]$liveIdeTarget.MinProductVersion)
          }
        }
        if ($wantIde -and $modSnapNow.AntigravityInstalled -and ($ideCmpLive -ge 0)) {
          $dispIdeVer = if ($modSnapNow.AntigravityIdeVersion) { "v$($modSnapNow.AntigravityIdeVersion)" } else { "v$($modSnapNow.AntigravityProductVersion)" }
          if ((Test-Path -LiteralPath $editorInstallerPath -PathType Leaf) -and -not ($modSnapNow.PSObject.Properties['AntigravityCliReady'] -and $modSnapNow.AntigravityCliReady)) {
            $wantAgyCli = $true
          }
          if (-not $wantExt) { & $syncCodexConfigAndShortcut }
          if (($ideCmpLive -gt 0) -or $forceReinstall) {
            if ($ideCmpLive -gt 0) {
              Write-SafeStatus "✓ Antigravity IDE trên máy ($dispIdeVer) cao hơn bản mới nhất hiện hành (v$($liveIdeTarget.Version)) — đã ở phiên bản mới nhất, giữ nguyên không cần nâng cấp."
            } else {
              Write-SafeStatus "✓ Antigravity IDE đã ở phiên bản mới nhất ($dispIdeVer) — giữ nguyên không cần tải lại."
            }
            $upToDateLabels += "Antigravity IDE ($dispIdeVer)"
          } else {
            Write-SafeStatus "✓ Antigravity IDE đã ở phiên bản mới nhất ($dispIdeVer) — giữ nguyên không cài lại."
            $skippedLabels += "Antigravity IDE ($dispIdeVer)"
          }
          $wantIde = $false
        }
        if ($wantExt -and $modSnapNow.CodexExtensionInstalled) {
          $extVerCur = [string]$modSnapNow.CodexExtensionVersion
          $extTargetNow = [string]$liveCodexTarget.Version
          $extCmpNow = if (Get-Command -Name 'Compare-EmTroLyCodexExtensionVersion' -ErrorAction Ignore) {
            Compare-EmTroLyCodexExtensionVersion -Current $extVerCur -Target $extTargetNow
          } else {
            Compare-EmTroLyVersion -Current $extVerCur -Target $extTargetNow
          }
          if ($extCmpNow -ge 0) {
            & $syncCodexConfigAndShortcut
            if ($extCmpNow -gt 0 -or $forceReinstall) {
              if ($extCmpNow -gt 0) {
                Write-SafeStatus "✓ Codex Extension trên máy (v$extVerCur) cao hơn bản mới nhất hiện hành (v$extTargetNow) — đã ở phiên bản mới nhất, giữ nguyên không cần nâng cấp."
              } else {
                Write-SafeStatus "✓ Codex Extension đã ở phiên bản mới nhất (v$extVerCur) — giữ nguyên không cần tải lại."
              }
              $upToDateLabels += "Codex Extension (v$extVerCur)"
            } else {
              Write-SafeStatus "✓ Codex Extension đã ở phiên bản mới nhất (v$extVerCur) — giữ nguyên không cài lại."
              $skippedLabels += "Codex Extension (v$extVerCur)"
            }
            $wantExt = $false
          }
        }
        if ($wantAgyCli -and $modSnapNow.PSObject.Properties['AntigravityCliReady'] -and $modSnapNow.AntigravityCliReady -and (-not $forceReinstall)) {
          Write-SafeStatus '✓ Antigravity Runtime CLI (agy.exe) đã sẵn sàng — bỏ qua không tải lại.'
          $wantAgyCli = $false
          $skippedLabels += 'Antigravity Runtime CLI'
        }
      }

      if ($wantIde -or $wantExt) {
        $stage = 'editor'
        $modMutex = New-Object Threading.Mutex($false, ('EmTroLy-Codex-' + $editorJobId))
        $modLocked = $false
        try {
          try { $modLocked = $modMutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $modLocked = $true }
          if (-not $modLocked) { throw 'editor-busy' }
          $modEditorSettings = [pscustomobject]@{
            model      = [string]$settings.model
            base_url   = 'https://codex.anhlaptrinh.vn/v1'
            ai_api_key = [string]$settings.ai_api_key
            job_id     = $editorJobId
          }
          $compMode = if ($wantIde -and $wantExt) { 'all' } elseif ($wantIde) { 'ide-only' } else { 'extension-only' }
          Invoke-EditorStepWithCodexAutoHeal -EditorSettingsObj $modEditorSettings -ComponentMode $compMode -AllowUpdateExisting:$forceReinstall
          if ($wantIde) { $completedLabels += 'Antigravity IDE' }
          if ($wantExt) { $completedLabels += 'Codex Extension' }
          if ($wantAgyCli -and $wantIde) { $wantAgyCli = $false }
        } finally {
          if ($modLocked) { try { $modMutex.ReleaseMutex() } catch { } }
          if ($modMutex) { try { $modMutex.Dispose() } catch { } }
        }
      }

      if ($wantAgyCli) {
        $stage = 'editor'
        $modCliSettings = [pscustomobject]@{
          model      = [string]$settings.model
          base_url   = 'https://codex.anhlaptrinh.vn/v1'
          ai_api_key = [string]$settings.ai_api_key
          job_id     = $editorJobId
        }
        Invoke-EditorStepWithCodexAutoHeal -EditorSettingsObj $modCliSettings -ComponentMode 'cli-runtime-only' -AllowUpdateExisting:$true
        $cliStatusLine = if (Test-Path -LiteralPath $LogFile -PathType Leaf) {
          try { [IO.File]::ReadAllText($LogFile, [Text.Encoding]::UTF8) } catch { '' }
        } else { '' }
        if ($cliStatusLine -match 'đã ở phiên bản mới nhất') {
          $upToDateLabels += 'Antigravity Runtime CLI'
        } else {
          $completedLabels += 'Antigravity Runtime CLI'
        }
      }

      if ($wantOpenClaw -and $openClawSkipUpToDate) {
        $stage = 'install'
        $ocDispVer = if ($ocVerCheck -and $ocVerCheck.InstalledVersion) { "v$($ocVerCheck.InstalledVersion)" } else { "v$expectedVersion" }
        if ($ocVerCheck -and $ocVerCheck.PSObject.Properties['IsHigherVersion'] -and $ocVerCheck.IsHigherVersion) {
          Write-SafeStatus "✓ OpenClaw trên máy ($ocDispVer) cao hơn bản trong Em Trợ Lý (v$expectedVersion) — giữ nguyên không cần nâng cấp."
          $upToDateLabels += "OpenClaw ($ocDispVer)"
        } else {
          Write-SafeStatus "✓ Em Trợ Lý (OpenClaw) đã cài sẵn ($ocDispVer) — giữ nguyên không cài lại."
          $skippedLabels += "OpenClaw ($ocDispVer)"
        }
        $wantOpenClaw = $false
      }

      if (-not $wantOpenClaw) {
        if (Get-Command -Name 'Install-EmTroLyAppShortcut' -ErrorAction Ignore) {
          try { [void](Install-EmTroLyAppShortcut -PayloadRoot $PayloadRoot) } catch { }
        }
        $allSkippedOrLatest = @($upToDateLabels) + @($skippedLabels)
        if ($completedLabels.Count -gt 0 -and $allSkippedOrLatest.Count -gt 0) {
          Write-SafeStatus ("Hoàn tất: Đã cài đặt/cập nhật ($($completedLabels -join ', ')) · Đã ở phiên bản mới nhất/có sẵn ($($allSkippedOrLatest -join ', '))!")
        } elseif ($completedLabels.Count -gt 0) {
          Write-SafeStatus ("Hoàn tất: Đã cài đặt thành công phần đã chọn ($($completedLabels -join ', '))!")
        } elseif ($upToDateLabels.Count -gt 0 -and $skippedLabels.Count -eq 0) {
          Write-SafeStatus ("Hoàn tất: Tất cả thành phần đã chọn đã ở phiên bản mới nhất ($($upToDateLabels -join ', ')) — không cần tải lại!")
        } else {
          Write-SafeStatus ("Hoàn tất: Tất cả ứng dụng đã chọn đều đã cài đặt sẵn ($($allSkippedOrLatest -join ', ')) — không cần cài lại!")
        }
        $modAppId = if (('codex-cli' -in $requestedComponents) -and (('antigravity-ide' -in $requestedComponents) -or ('codex-extension' -in $requestedComponents))) {
          'combo-dev-3'
        } elseif (('antigravity-ide' -in $requestedComponents) -or ('codex-extension' -in $requestedComponents)) {
          'antigravity-suite'
        } else {
          'codex-cli'
        }
        $modAppName = switch ($modAppId) {
          'combo-dev-3'       { 'Bộ Công Cụ Lập Trình AI (3 trong 1)' }
          'antigravity-suite' { 'Antigravity IDE' }
          default             { 'Codex CLI' }
        }
        Invoke-SafeTelegramInstallNotice -TargetType 'app' -AppId $modAppId -AppName $modAppName -IsUpdate:([bool]$forceReinstall) -SettingsObj $settings -OpenClawRoot $root
        exit 0
      }

      # If 'openclaw' IS also in $requestedComponents, skip re-running editor in the standard block below
      $settings | Add-Member -NotePropertyName skip_editor -NotePropertyValue $true -Force
      $editorCompletedEarly = ($wantIde -or $wantExt -or ('antigravity-ide' -in $requestedComponents) -or ('codex-extension' -in $requestedComponents))
    }

    # =========================================================================
    # PRIORITY STEP 2: ALWAYS CHECK/INSTALL/UPGRADE CODEX CLI FIRST, THEN
    #                  STANDARD ANTIGRAVITY IDE & CODEX EXTENSION
    # =========================================================================
    if (-not $isModularRun) {
      $stage = 'codex-cli'
      if (Get-Command -Name 'Install-EmTroLyCodexCliFirst' -ErrorAction Ignore) {
        [void](Install-EmTroLyCodexCliFirst -Settings $settings -PayloadRoot $PayloadRoot -StatusFile $LogFile -EditorJobId $editorJobId -ForceConfigUpdate -CheckLatestVersion)
      }
    }

    if (-not $settings.skip_editor) {
      $stage = 'editor'
      $fullModSnap = if (Get-Command -Name 'Get-EmTroLyModularStatus' -ErrorAction Ignore) { Get-EmTroLyModularStatus } else { $null }
      $fullIdeTarget = if (Get-Command -Name 'Resolve-EmTroLyAntigravityIdeTarget' -ErrorAction Ignore) { Resolve-EmTroLyAntigravityIdeTarget } else { [pscustomobject]@{ Version = '2.10.0'; MinProductVersion = '1.107.0' } }
      $fullExtTarget = if (Get-Command -Name 'Resolve-EmTroLyCodexVsixTarget' -ErrorAction Ignore) { Resolve-EmTroLyCodexVsixTarget } else { [pscustomobject]@{ Version = '26.51215.41732' } }
      $fullIdeCmp = -1
      if ($fullModSnap -and $fullModSnap.AntigravityInstalled) {
        if ($fullModSnap.AntigravityIdeVersion -and (($fullModSnap.AntigravityIdeVersion -cne $fullModSnap.AntigravityProductVersion) -or ([string]$fullModSnap.AntigravityIdeVersion).StartsWith('2.'))) {
          $fullIdeCmp = Compare-EmTroLyVersion -Current ([string]$fullModSnap.AntigravityIdeVersion) -Target ([string]$fullIdeTarget.Version)
        } elseif ($fullModSnap.AntigravityProductVersion) {
          $fullIdeCmp = Compare-EmTroLyVersion -Current ([string]$fullModSnap.AntigravityProductVersion) -Target ([string]$fullIdeTarget.MinProductVersion)
        }
      }
      $fullExtCmp = if ($fullModSnap -and $fullModSnap.CodexExtensionInstalled -and $fullModSnap.CodexExtensionVersion) {
        if (Get-Command -Name 'Compare-EmTroLyCodexExtensionVersion' -ErrorAction Ignore) {
          Compare-EmTroLyCodexExtensionVersion -Current ([string]$fullModSnap.CodexExtensionVersion) -Target ([string]$fullExtTarget.Version)
        } else {
          Compare-EmTroLyVersion -Current ([string]$fullModSnap.CodexExtensionVersion) -Target ([string]$fullExtTarget.Version)
        }
      } else { -1 }
      $ideNeedsWork = (-not $fullModSnap) -or (-not [bool]$fullModSnap.AntigravityInstalled) -or ($fullIdeCmp -lt 0)
      $extNeedsWork = (-not $fullModSnap) -or (-not [bool]$fullModSnap.CodexExtensionInstalled) -or ($fullExtCmp -lt 0)
      if (-not $ideNeedsWork -and -not $extNeedsWork) {
        if (Get-Command -Name 'Sync-EmTroLyUserCodexHome' -ErrorAction Ignore) {
          try { [void](Sync-EmTroLyUserCodexHome -ApiKey ([string]$settings.ai_api_key) -Model ([string]$settings.model) -BaseUrl 'https://codex.anhlaptrinh.vn/v1') } catch { }
        }
        if (Get-Command -Name 'Sync-EmTroLyAntigravityDefaultExtension' -ErrorAction Ignore) {
          try { [void](Sync-EmTroLyAntigravityDefaultExtension) } catch { }
        }
        if (Get-Command -Name 'Install-EmTroLyAltCodexSkillAndGuard' -ErrorAction Ignore) {
          try { Install-EmTroLyAltCodexSkillAndGuard -PayloadRoot $PayloadRoot } catch { }
        }
        Write-SafeStatus '✓ Antigravity IDE & Codex Extension đã ở phiên bản mới nhất — giữ nguyên không cài lại.'
        $editorCompletedEarly = $true
      } else {
        $fullEditorMode = if (-not $ideNeedsWork -and $extNeedsWork) { 'extension-only' } else { 'all' }
        $earlyMutex = New-Object Threading.Mutex($false, ('EmTroLy-Codex-' + $editorJobId))
        $earlyLocked = $false
        try {
          try { $earlyLocked = $earlyMutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $earlyLocked = $true }
          if (-not $earlyLocked) { throw 'editor-busy' }
          $editorSettings = [pscustomobject]@{
            model      = [string]$settings.model
            base_url   = 'https://codex.anhlaptrinh.vn/v1'
            ai_api_key = [string]$settings.ai_api_key
            job_id     = $editorJobId
          }
          Invoke-EditorStepWithCodexAutoHeal -EditorSettingsObj $editorSettings -ComponentMode $fullEditorMode -AllowUpdateExisting
          $editorCompletedEarly = $true
        } catch {
          $deferredEditorError = [string]$_.Exception.Message
          $deferredEditorTechDetail = $lastTechnicalDetail
        } finally {
          if ($earlyLocked) { try { $earlyMutex.ReleaseMutex() } catch { } }
          if ($earlyMutex) { try { $earlyMutex.Dispose() } catch { } }
        }
      }
    }

    # In-place OpenClaw upgrade path when existing installed version < target version
    if ($openClawUpgradeMode) {
      $stage = 'install'
      Write-SafeStatus "Phát hiện OpenClaw phiên bản cũ hơn v$expectedVersion — đang tự động nâng cấp giữ nguyên dữ liệu..."
      $manageScriptPath = Join-Path $PayloadRoot 'windows-installer\manage-instance.ps1'
      if (-not (Test-Path -LiteralPath $manageScriptPath -PathType Leaf)) { throw 'missing-payload' }
      $upgReqPath = Join-Path $env:TEMP ('openclaw-upgrade-req-' + [guid]::NewGuid().ToString('N') + '.json')
      [IO.File]::WriteAllText($upgReqPath, (@{ action = 'upgrade-openclaw' } | ConvertTo-Json -Compress), (New-Object Text.UTF8Encoding($false)))
      try {
        & $manageScriptPath -RunManageWorker -WorkerRequestFile $upgReqPath -WorkerPayloadRoot $PayloadRoot -WorkerLogFile $LogFile
        if ($LASTEXITCODE -ne 0) { throw 'openclaw-upgrade-install-failed' }
      } finally {
        Remove-Item -LiteralPath $upgReqPath -Force -ErrorAction SilentlyContinue
      }
      if (-not [string]::IsNullOrWhiteSpace($deferredEditorError)) {
        $stage = 'editor'
        if ($deferredEditorTechDetail) { $lastTechnicalDetail = $deferredEditorTechDetail }
        throw $deferredEditorError
      }
      exit 0
    }

    function Assert-EmTroLyExistingGatewayHealthy {
      param(
        [Parameter(Mandatory=$true)][string]$Root,
        [Parameter(Mandatory=$true)]$SettingsObj
      )
      $requiredExisting = @(
        'openclaw.json',
        'installer-instance.json',
        'openclaw-instance.ps1'
      )
      foreach ($required in $requiredExisting) {
        if (-not (Test-Path -LiteralPath (Join-Path $Root $required) -PathType Leaf)) { throw 'incomplete-installation' }
      }
      $instance = Get-Content -LiteralPath (Join-Path $Root 'installer-instance.json') -Encoding UTF8 -Raw | ConvertFrom-Json
      $cliEntry = $null
      $rtBase = Join-Path $Root 'runtime'
      if (Test-Path -LiteralPath $rtBase -PathType Container) {
        foreach ($rtDir in @(Get-ChildItem -LiteralPath $rtBase -Directory -ErrorAction SilentlyContinue | Sort-Object LastWriteTimeUtc -Descending)) {
          $cand = Join-Path $rtDir.FullName 'node_modules\openclaw\openclaw.mjs'
          if (Test-Path -LiteralPath $cand -PathType Leaf) { $cliEntry = $cand; break }
        }
      }
      if (-not $cliEntry) { throw 'runtime-version-mismatch' }
      $env:OPENCLAW_STATE_DIR = $Root
      $env:OPENCLAW_CONFIG_PATH = Join-Path $Root 'openclaw.json'
      $env:OPENCLAW_PROFILE = [string]$instance.profile
      $nodeVerify = if ($instance.PSObject.Properties['node'] -and $instance.node -and (Test-Path -LiteralPath $instance.node -PathType Leaf)) { [string]$instance.node } else { 'node' }
      $zaloOn = [bool]$SettingsObj.configure_zalo
      $hasToken = -not [string]::IsNullOrWhiteSpace([string]$SettingsObj.telegram_token)
      $maxTries = if ([string]::IsNullOrEmpty($env:TEST_MODE)) { 8 } else { 1 }
      $health = $null
      for ($try = 1; $try -le $maxTries; $try++) {
        try {
          $prevEap = $ErrorActionPreference
          $raw = ''
          $exitCode = 1
          try {
            $ErrorActionPreference = 'Continue'
            $raw = (& $nodeVerify $cliEntry gateway health --json 2>$null | Out-String)
            $exitCode = $LASTEXITCODE
          } finally {
            $ErrorActionPreference = $prevEap
          }
          $health = if (-not [string]::IsNullOrWhiteSpace($raw)) { $raw | ConvertFrom-Json } else { $null }
          if ($exitCode -eq 0 -and $health -and $health.ok) {
            $needZalo = $zaloOn
            $needQr = ($zaloOn -and $hasToken)
            if (-not $needZalo -or ('zalouser' -in @($health.plugins.loaded) -and (-not $needQr -or 'telegram-zalo-owner-login' -in @($health.plugins.loaded)))) {
              return
            }
          }
        } catch { }
        if ($try -eq 1) {
          try {
            $prevRestartEap = $ErrorActionPreference
            try {
              $ErrorActionPreference = 'Continue'
              & $nodeVerify $cliEntry gateway restart *> $null
            } finally {
              $ErrorActionPreference = $prevRestartEap
            }
          } catch { }
        }
        if ($try -lt $maxTries) { Start-Sleep -Seconds 2 }
      }
      if (-not $health -or -not $health.ok) { throw 'gateway-health-failed' }
      if ($zaloOn -and ('zalouser' -notin @($health.plugins.loaded))) { throw 'zalo-plugin-not-loaded' }
      if ($zaloOn -and $hasToken -and ('telegram-zalo-owner-login' -notin @($health.plugins.loaded))) { throw 'zalo-qr-plugin-not-loaded' }
    }

    if ($openClawSkipUpToDate) {
      $stage = 'install'
      if (Get-Command -Name 'Register-EmTroLyCodexCli' -ErrorAction Ignore) {
        try { [void](Register-EmTroLyCodexCli -PayloadRoot $PayloadRoot) } catch { }
      }
      if (Get-Command -Name 'Install-EmTroLyAppShortcut' -ErrorAction Ignore) {
        try { [void](Install-EmTroLyAppShortcut -PayloadRoot $PayloadRoot) } catch { }
      }
      if (Get-Command -Name 'Invoke-EmTroLySkillPack' -ErrorAction Ignore) {
        $skipPack = Invoke-EmTroLySkillPack -PackId 'customer-essential' -PayloadRoot $PayloadRoot -OpenClawRoot $root
        if (-not $skipPack -or -not $skipPack.Ok) { throw 'skill-pack-sync-failed' }
        if ([bool]$settings.configure_zalo) {
          $skipZaloPack = Invoke-EmTroLySkillPack -PackId 'skill-pack-zalo' -PayloadRoot $PayloadRoot -OpenClawRoot $root
          if (-not $skipZaloPack -or -not $skipZaloPack.Ok) { throw 'skill-pack-sync-failed' }
        }
      }
      if (-not [string]::IsNullOrWhiteSpace($deferredEditorError)) {
        $stage = 'editor'
        if ($deferredEditorTechDetail) { $lastTechnicalDetail = $deferredEditorTechDetail }
        throw $deferredEditorError
      }
      Assert-EmTroLyExistingGatewayHealthy -Root $root -SettingsObj $settings
      $ocSkipVer = if ($ocVerCheck -and $ocVerCheck.InstalledVersion) { "v$($ocVerCheck.InstalledVersion)" } else { "v$expectedVersion" }
      if ($ocVerCheck -and $ocVerCheck.PSObject.Properties['IsHigherVersion'] -and $ocVerCheck.IsHigherVersion) {
        Write-SafeStatus "Hoàn tất: OpenClaw trên máy ($ocSkipVer) cao hơn bản trong Em Trợ Lý (v$expectedVersion) — đã giữ nguyên toàn bộ không cần nâng cấp!"
      } else {
        Write-SafeStatus "Hoàn tất: OpenClaw ($ocSkipVer) đã có sẵn trên máy — đã giữ nguyên không cài lại!"
      }
      Invoke-SafeTelegramInstallNotice -TargetType 'emtroly' -SettingsObj $settings -OpenClawRoot $root
      exit 0
    }

    $stage = 'install'
    if ($openClawSyncExistingMode) {
      Write-SafeStatus 'Phát hiện OpenClaw đã cài sẵn trên máy — đang đồng bộ cấu hình Telegram, Model và khởi động lại Gateway...'
      $manageSyncScript = Join-Path $PayloadRoot 'windows-installer\manage-instance.ps1'
      if (-not (Test-Path -LiteralPath $manageSyncScript -PathType Leaf)) { throw 'missing-payload' }
      $syncReqPath = Join-Path $env:TEMP ('openclaw-sync-req-' + [guid]::NewGuid().ToString('N') + '.json')
      $syncPayload = [ordered]@{
        action               = 'update-config'
        assistant_name       = [string]$settings.assistant_name
        base_url             = $baseUrl
        model                = [string]$settings.model
        owner_ids            = [string]$settings.owner_ids
        group_id             = [string]$settings.group_id
        gateway_port         = [string]$settings.gateway_port
        audience             = [string]$settings.audience
        addressing           = [string]$settings.addressing
        style                = [string]$settings.style
        qr_owner_id          = [string]$settings.qr_owner_id
        telegram_token       = [string]$settings.telegram_token
        ai_api_key           = [string]$settings.ai_api_key
        skip_telegram_notice = $true
      }
      [IO.File]::WriteAllText($syncReqPath, ($syncPayload | ConvertTo-Json -Depth 6), (New-Object Text.UTF8Encoding($false)))
      try {
        & $manageSyncScript -RunManageWorker -WorkerRequestFile $syncReqPath -WorkerPayloadRoot $PayloadRoot -WorkerLogFile $LogFile
        if ($LASTEXITCODE -ne 0) { throw 'installer-failed' }
      } finally {
        Remove-Item -LiteralPath $syncReqPath -Force -ErrorAction SilentlyContinue
      }
      $zaloSkillReady = Test-Path -LiteralPath (Join-Path $root 'workspace\skills\telegram-zalo-owner-login\SKILL.md') -PathType Leaf
      if ([bool]$settings.configure_zalo -and -not $zaloSkillReady) {
        $zaloReqPath = Join-Path $env:TEMP ('openclaw-zalo-req-' + [guid]::NewGuid().ToString('N') + '.json')
        [IO.File]::WriteAllText($zaloReqPath, (@{ action = 'install-zalo'; qr_owner_id = [string]$settings.qr_owner_id; skip_telegram_notice = $true } | ConvertTo-Json -Compress), (New-Object Text.UTF8Encoding($false)))
        try {
          & $manageSyncScript -RunManageWorker -WorkerRequestFile $zaloReqPath -WorkerPayloadRoot $PayloadRoot -WorkerLogFile $LogFile
          if ($LASTEXITCODE -ne 0) { throw 'zalo-plugin-not-loaded' }
        } finally {
          Remove-Item -LiteralPath $zaloReqPath -Force -ErrorAction SilentlyContinue
        }
      }
      if (Get-Command -Name 'Register-EmTroLyCodexCli' -ErrorAction Ignore) {
        try { [void](Register-EmTroLyCodexCli -PayloadRoot $PayloadRoot) } catch { }
      }
      if (Get-Command -Name 'Install-EmTroLyAppShortcut' -ErrorAction Ignore) {
        try { [void](Install-EmTroLyAppShortcut -PayloadRoot $PayloadRoot) } catch { }
      }
      if (Get-Command -Name 'Invoke-EmTroLySkillPack' -ErrorAction Ignore) {
        $syncPack = Invoke-EmTroLySkillPack -PackId 'customer-essential' -PayloadRoot $PayloadRoot -OpenClawRoot $root
        if (-not $syncPack -or -not $syncPack.Ok) { throw 'skill-pack-sync-failed' }
        if ([bool]$settings.configure_zalo) {
          $syncZaloPack = Invoke-EmTroLySkillPack -PackId 'skill-pack-zalo' -PayloadRoot $PayloadRoot -OpenClawRoot $root
          if (-not $syncZaloPack -or -not $syncZaloPack.Ok) { throw 'skill-pack-sync-failed' }
        }
      }
      Assert-EmTroLyExistingGatewayHealthy -Root $root -SettingsObj $settings
      $botReady = $true
      if (-not [string]::IsNullOrWhiteSpace($deferredEditorError)) {
        $job = @{ id = $editorJobId; model = $settings.model }
        $tmp = "$pending.$($job.id).tmp"
        [IO.File]::WriteAllText($tmp, ($job | ConvertTo-Json -Compress))
        [IO.File]::Move($tmp, $pending)
        $stage = 'editor'
        if ($deferredEditorTechDetail) { $lastTechnicalDetail = $deferredEditorTechDetail }
        throw $deferredEditorError
      }
      Write-SafeStatus 'Hoàn tất: Đã cài đặt & đồng bộ trọn gói từ A–Z (giữ nguyên dữ liệu OpenClaw sẵn có trên máy).'
      Invoke-SafeTelegramInstallNotice -TargetType 'emtroly' -SettingsObj $settings -OpenClawRoot $root
      exit 0
    }
    Write-SafeStatus 'Đang cài môi trường, module OpenClaw và Gateway. Vui lòng đợi...'
    $installer = Join-Path $PayloadRoot 'install-native-windows.ps1'
    if (-not (Test-Path -LiteralPath $installer)) { throw 'missing-payload' }
    $modules = @()
    $zaloEnabled = [bool]$settings.configure_zalo
    if ($zaloEnabled) { $modules = @('zalo-qr-basic') }
    $arguments = @{
      Name = [string]$settings.member; OwnerIds = [string]$settings.owner_ids
      GroupId = [string]$settings.group_id; AssistantName = [string]$settings.assistant_name
      BaseUrl = $baseUrl; Model = [string]$settings.model; Profile = 'installer-basic'
      Modules = $modules; QrOwnerId = [string]$settings.qr_owner_id
      OpenClawVersion = $expectedVersion; InstallMode = 'new'; InstallRoot = $root; GatewayPort = [int]$settings.gateway_port
      Audience = [string]$settings.audience; Addressing = [string]$settings.addressing
      Style = [string]$settings.style; UserInstall = $true; CredentialData = $settings
    }
    if (-not $zaloEnabled) { $arguments.Profile = 'installer-core' }

    function Invoke-CorePostInstallChecks {
      $requiredItems = @(
        'openclaw.json', 'installer-instance.json', 'openclaw-instance.ps1', 'windows-cli.json',
        'workspace\skills\core-openclaw-telegram\SKILL.md',
        'workspace\skills\cap-full-quyen-telegram-openclaw\SKILL.md',
        'workspace\skills\reliable-media-delivery\SKILL.md',
        'workspace\skills\imagegen\SKILL.md',
        'workspace\skills\core-openclaw-media\SKILL.md',
        'workspace\skills\openclaw-docx-reader\SKILL.md',
        'workspace\skills\openclaw-python-docx-telegram\SKILL.md'
      )
      if ($zaloEnabled) {
        $requiredItems += @(
          'workspace\skills\openclaw-telegram-zalo-qr-delivery\SKILL.md',
          'workspace\skills\telegram-zalo-owner-login\SKILL.md',
          'workspace\skills\core-openclaw-zalo\SKILL.md',
          'workspace\skills\openclaw-zalo-qr-login\SKILL.md'
        )
      }
      foreach ($required in $requiredItems) {
        if (-not (Test-Path -LiteralPath (Join-Path $root $required))) { throw 'incomplete-installation' }
      }
      $instance = Get-Content -LiteralPath (Join-Path $root 'installer-instance.json') -Encoding UTF8 -Raw | ConvertFrom-Json
      $cliEntry = Join-Path $root ("runtime\$expectedVersion\node_modules\openclaw\openclaw.mjs")
      if (-not (Test-Path -LiteralPath $cliEntry)) { throw 'runtime-version-mismatch' }
      $env:OPENCLAW_STATE_DIR = $root
      $env:OPENCLAW_CONFIG_PATH = Join-Path $root 'openclaw.json'
      $env:OPENCLAW_PROFILE = [string]$instance.profile
      $nodeVerify = if ($instance.PSObject.Properties['node'] -and $instance.node -and (Test-Path -LiteralPath $instance.node -PathType Leaf)) { [string]$instance.node } else { 'node' }
      $prevVerifyCliEap = $ErrorActionPreference
      $versionText = ''
      $verCheckExit = 1
      $approvalRaw = ''
      $apprCheckExit = 1
      try {
        $ErrorActionPreference = 'Continue'
        $versionText = (& $nodeVerify $cliEntry --version 2>$null | Out-String)
        $verCheckExit = $LASTEXITCODE
        if ($verCheckExit -eq 0) {
          $approvalRaw = (& $nodeVerify $cliEntry approvals get --json 2>$null | Out-String)
          $apprCheckExit = $LASTEXITCODE
        }
      } finally {
        $ErrorActionPreference = $prevVerifyCliEap
      }
      if ($verCheckExit -ne 0 -or $versionText -notmatch [regex]::Escape($expectedVersion)) { throw 'runtime-version-mismatch' }
      $approvalState = if (-not [string]::IsNullOrWhiteSpace($approvalRaw)) { $approvalRaw | ConvertFrom-Json } else { $null }
      if ($apprCheckExit -ne 0 -or -not $approvalState -or $approvalState.file.agents.main.security -ne 'full' -or $approvalState.file.agents.main.ask -ne 'off') { throw 'approval-check-failed' }
      $config = [IO.File]::ReadAllText((Join-Path $root 'openclaw.json'), [Text.Encoding]::UTF8) | ConvertFrom-Json
      Test-MemberInstallerPermissions -Settings $settings -Config $config -ApprovalState $approvalState
      $script:stage = 'command'
      Write-SafeStatus 'Đang kiểm tra lệnh openclaw trong PowerShell mới...'
      Test-FreshOpenClawCommand -Root $root -Version $expectedVersion
      $script:stage = 'zalo-verify'
      $verifyGatewayMsg = if ($zaloEnabled) { 'Đang kiểm tra Gateway và lệnh Zalo...' } else { 'Đang kiểm tra kết nối Gateway...' }
      Write-SafeStatus $verifyGatewayMsg
      $maxVerifyTries = if ([string]::IsNullOrEmpty($env:TEST_MODE)) { 30 } else { 1 }
      $health = $null
      for ($hvTry = 1; $hvTry -le $maxVerifyTries; $hvTry++) {
        try {
          $prevHvEap = $ErrorActionPreference
          $hvRaw = ''
          $hvExit = 1
          try {
            $ErrorActionPreference = 'Continue'
            $hvRaw = (& $nodeVerify $cliEntry gateway health --json 2>$null | Out-String)
            $hvExit = $LASTEXITCODE
          } finally {
            $ErrorActionPreference = $prevHvEap
          }
          $health = if (-not [string]::IsNullOrWhiteSpace($hvRaw)) { $hvRaw | ConvertFrom-Json } else { $null }
          if ($hvExit -eq 0 -and $health -and $health.ok) {
            $needTgZaloPlugin = ($zaloEnabled -and $hasTelegramToken)
            if (-not $zaloEnabled -or ('zalouser' -in @($health.plugins.loaded) -and (-not $needTgZaloPlugin -or 'telegram-zalo-owner-login' -in @($health.plugins.loaded)))) {
              break
            }
          }
        } catch { }
        if ($hvTry -lt $maxVerifyTries) { Start-Sleep -Seconds 2 }
      }
      if (-not $health -or -not $health.ok) { throw 'gateway-health-failed' }
      if ($zaloEnabled) {
        if ('zalouser' -notin @($health.plugins.loaded)) { throw 'zalo-plugin-not-loaded' }
        if ($hasTelegramToken) {
          if ('telegram-zalo-owner-login' -notin @($health.plugins.loaded)) { throw 'zalo-qr-plugin-not-loaded' }
          $inspection = $null
          $qrTools = @()
          for ($ivTry = 1; $ivTry -le $maxVerifyTries; $ivTry++) {
            try {
              $prevIvEap = $ErrorActionPreference
              $ivRaw = ''
              $ivExit = 1
              try {
                $ErrorActionPreference = 'Continue'
                $ivRaw = (& $nodeVerify $cliEntry plugins inspect telegram-zalo-owner-login --runtime --json 2>$null | Out-String)
                $ivExit = $LASTEXITCODE
              } finally {
                $ErrorActionPreference = $prevIvEap
              }
              $inspection = if (-not [string]::IsNullOrWhiteSpace($ivRaw)) { $ivRaw | ConvertFrom-Json } else { $null }
              $qrTools = if ($inspection -and $inspection.plugin) { @($inspection.plugin.toolNames) } else { @() }
              if ($inspection) {
                foreach ($tool in @($inspection.tools)) { $qrTools += @($tool.names) }
              }
              if ($ivExit -eq 0 -and $inspection -and $inspection.plugin.status -eq 'loaded' -and $inspection.plugin.enabled -eq $true -and
                  'zaloqr' -in @($inspection.commands) -and 'zalostatus' -in @($inspection.commands) -and
                  'telegram_zalo_login_qr' -in $qrTools) { break }
            } catch { }
            if ($ivTry -lt $maxVerifyTries) { Start-Sleep -Seconds 2 }
          }
          if (-not $inspection -or $inspection.plugin.status -ne 'loaded' -or $inspection.plugin.enabled -ne $true -or
              'zaloqr' -notin @($inspection.commands) -or 'zalostatus' -notin @($inspection.commands) -or
              'telegram_zalo_login_qr' -notin $qrTools) { throw 'zalo-qr-command-not-registered' }
          $script:stage = 'telegram-menu'
          Write-SafeStatus 'Đang đồng bộ menu Telegram: /zaloqr và /zalostatus...'
          Ensure-TelegramCommandMenu -Token ([string]$settings.telegram_token)
        }
      }
    }

    $createdRootInThisRun = (-not (Test-Path -LiteralPath $root))
    try {
      $global:LASTEXITCODE = 0
      $global:Error.Clear()
      $env:MEMBER_INSTALL_ZALO_STAGE_FILE = $zaloStageFile
      $env:MEMBER_INSTALL_STATUS_FILE = $LogFile
      if ($persistentInstallLog) { $env:EMTROLY_INSTALL_LOG_FILE = $persistentInstallLog }
      Write-RedactedInstallLog -Entry 'Starting OpenClaw native installation...'
      & $installer @arguments | Out-Null
      if ($LASTEXITCODE -ne 0) { throw 'installer-failed' }
      Invoke-CorePostInstallChecks
      Remove-Item -LiteralPath (Join-Path $root '.emtroly-installing.json') -Force -ErrorAction SilentlyContinue
      Write-RedactedInstallLog -Entry 'OpenClaw native installation & verification succeeded.'
    } catch {
      $coreErr = [string]$_.Exception.Message
      $primaryInstallerError = $coreErr
      $lastTechnicalDetail = Get-SafeRecentErrorTrace -CaughtRecord $_ -SettingsObj $settings
      Write-RedactedInstallLog -Entry ("ERROR ($coreErr): " + $lastTechnicalDetail)
      if ($persistentInstallLog -and (Test-Path -LiteralPath $persistentInstallLog -PathType Leaf)) {
        try {
          $recentLogTail = (@(Get-Content -LiteralPath $persistentInstallLog -Encoding UTF8 -Tail 30 -ErrorAction SilentlyContinue) -join "`r`n").Trim()
          if ($recentLogTail) {
            $lastTechnicalDetail = ($lastTechnicalDetail + "`r`n`r`n--- Nhật ký tiến trình cài đặt gần nhất ---`r`n" + (Format-RedactedLogLine -RawText $recentLogTail -SettingsObj $settings)).Trim()
          }
        } catch { }
      }
      $npmInstallLogPath = Join-Path $root 'logs\npm-install.log'
      if (Test-Path -LiteralPath $npmInstallLogPath -PathType Leaf) {
        try {
          $npmLogTail = (@(Get-Content -LiteralPath $npmInstallLogPath -Encoding UTF8 -Tail 30 -ErrorAction SilentlyContinue) -join "`r`n").Trim()
          if ($npmLogTail) {
            $lastTechnicalDetail = ($lastTechnicalDetail + "`r`n`r`n--- Nhật ký npm gần nhất ---`r`n" + (Format-RedactedLogLine -RawText $npmLogTail -SettingsObj $settings)).Trim()
          }
        } catch { }
      }
      $primaryTechnicalDetail = $lastTechnicalDetail
      [void](Write-SharedUtf8FileWithRetry -Path $installCaptureFile -Content $lastTechnicalDetail)
      $schannelAlreadyExhausted = ($coreErr -eq 'Private OpenClaw installation failed.') -and ($lastTechnicalDetail -match 'schannel_bridge=true|tls-single-retry-schannel|single-retry-schannel')
      $canHeal = (-not $schannelAlreadyExhausted) -and
        (Get-Command -Name 'Invoke-CodexAutoHeal' -ErrorAction Ignore) -and
        (Get-Command -Name 'Test-IsAutoHealableError' -ErrorAction Ignore) -and
        (Test-IsAutoHealableError -ErrorCode $coreErr -Stage $stage)
      if (-not $canHeal) { throw }

      $healedCore = $false
      for ($healTry = 1; $healTry -le 2; $healTry++) {
        $captureDetail = if (Test-Path -LiteralPath $installCaptureFile -PathType Leaf) {
          try { ([IO.File]::ReadAllText($installCaptureFile, [Text.Encoding]::UTF8)) } catch { '' }
        } else { $lastTechnicalDetail }
        if (Test-Path -LiteralPath $zaloStageFile -PathType Leaf) {
          try {
            $zStage = ([IO.File]::ReadAllText($zaloStageFile, [Text.Encoding]::ASCII)).Trim()
            if ($zStage) { $captureDetail = "Zalo stage=$zStage`n" + $captureDetail }
          } catch { }
        }
        if ($createdRootInThisRun -and -not (Test-Path -LiteralPath (Join-Path $root 'openclaw.json') -PathType Leaf)) {
          Remove-IncompleteOpenClawDirectory -DirPath $root
          try { [void][IO.Directory]::CreateDirectory($root) } catch { }
        }
        $healTimeout = if ($coreErr -eq 'Private OpenClaw installation failed.' -and $captureDetail -match 'ERR_SSL_|ossl_gcm_stream_update|schannel-bridge') { 90 } else { 300 }
        $healResult = $null
        try {
          $healResult = Invoke-CodexAutoHeal -Stage $stage -ErrorCode $coreErr -ErrorDetail $captureDetail -OpenClawRoot $root -PayloadRoot $PayloadRoot -Settings $settings -StatusFile $LogFile -Attempt $healTry -TimeoutSeconds $healTimeout
        } catch {
          $healErrMsg = [string]$_.Exception.Message
          $lastAutoHealDiagnosticError = Format-RedactedLogLine -RawText $healErrMsg -SettingsObj $settings
          Write-RedactedInstallLog -Entry ("AUTO_HEAL_SKIPPED ($healErrMsg) while handling core error: $coreErr")
          break
        }
        if (-not $healResult -or -not $healResult.Invoked) {
          if ($healResult -and $healResult.PSObject.Properties['DiagnosticError'] -and $healResult.DiagnosticError) {
            $lastAutoHealDiagnosticError = [string]$healResult.DiagnosticError
          } elseif ($healResult -and $healResult.PSObject.Properties['Summary'] -and $healResult.Summary) {
            $lastAutoHealDiagnosticError = [string]$healResult.Summary
          }
          break
        }
        if ($healResult.PSObject.Properties['DiagnosticError'] -and $healResult.DiagnosticError) {
          $lastAutoHealDiagnosticError = [string]$healResult.DiagnosticError
        }
        if ($healResult.Summary) { $lastAutoHealSummary = $healResult.Summary }
        if ($healResult.PSObject.Properties['Transcript'] -and $healResult.Transcript) {
          $lastTechnicalDetail = ($lastTechnicalDetail + "`r`n`r`n--- Nhật ký Codex tự sửa lỗi (lần $healTry) ---`r`n" + $healResult.Transcript).Trim()
        }
        if ($healResult.ExitCode -ne 0 -and -not [string]::IsNullOrWhiteSpace($lastAutoHealDiagnosticError)) {
          Write-RedactedInstallLog -Entry ("AUTO_HEAL_ERROR (exit=$($healResult.ExitCode)): $lastAutoHealDiagnosticError (primary error preserved: $primaryInstallerError)")
          break
        }
        Write-SafeStatus "Codex CLI đã xử lý sự cố (lần $healTry/2). Đang kiểm tra nghiệm thu lại..."
        try {
          if ($createdRootInThisRun -and -not (Test-Path -LiteralPath (Join-Path $root 'openclaw.json') -PathType Leaf)) {
            Remove-IncompleteOpenClawDirectory -DirPath $root
          }
          if (-not (Test-Path -LiteralPath (Join-Path $root 'openclaw.json') -PathType Leaf) -and -not (Test-Path -LiteralPath $root)) {
            Remove-Item -LiteralPath $zaloStageFile -Force -ErrorAction SilentlyContinue
            Remove-Item -LiteralPath $zaloDetailFile -Force -ErrorAction SilentlyContinue
            $global:LASTEXITCODE = 0
            $global:Error.Clear()
            & $installer @arguments | Out-Null
            if ($LASTEXITCODE -ne 0) { throw 'installer-failed' }
          }
          Invoke-CorePostInstallChecks
          Remove-Item -LiteralPath $zaloStageFile -Force -ErrorAction SilentlyContinue
          Remove-Item -LiteralPath $zaloDetailFile -Force -ErrorAction SilentlyContinue
          $healedCore = $true
          break
        } catch {
          $retryErr = [string]$_.Exception.Message
          if (-not (Test-Path -LiteralPath (Join-Path $root 'openclaw.json') -PathType Leaf) -and
              $retryErr -eq 'incomplete-installation' -and
              $primaryInstallerError -in @('Private OpenClaw installation failed.', 'openclaw-npm-verification-failed')) {
            $coreErr = $primaryInstallerError
          } else {
            $coreErr = $retryErr
          }
          $retryTrace = Get-SafeRecentErrorTrace -CaughtRecord $_ -SettingsObj $settings
          if ($retryTrace) { $lastTechnicalDetail = ($lastTechnicalDetail + "`r`n" + $retryTrace).Trim() }
          if (-not (Test-IsAutoHealableError -ErrorCode $coreErr -Stage $stage)) { throw }
        }
      }
      if (-not $healedCore) {
        if ($createdRootInThisRun -and -not (Test-Path -LiteralPath (Join-Path $root 'openclaw.json') -PathType Leaf)) {
          Remove-IncompleteOpenClawDirectory -DirPath $root
        }
        if ($primaryInstallerError -in @('Private OpenClaw installation failed.', 'openclaw-npm-verification-failed')) {
          $coreErr = $primaryInstallerError
        }
        throw $coreErr
      }
    }

    # Re-register Codex CLI shim in %LOCALAPPDATA%\OpenClaw\bin alongside openclaw.cmd & create Desktop shortcut
    if (Get-Command -Name 'Register-EmTroLyCodexCli' -ErrorAction Ignore) {
      try { [void](Register-EmTroLyCodexCli -PayloadRoot $PayloadRoot) } catch { }
    }
    if (Get-Command -Name 'Install-EmTroLyAppShortcut' -ErrorAction Ignore) {
      try { [void](Install-EmTroLyAppShortcut -PayloadRoot $PayloadRoot) } catch { }
    }

    if ($settings.skip_editor) {
      if ($zaloEnabled) {
        Write-SafeStatus 'Hoàn tất: OpenClaw, /zaloqr, /zalostatus, tạo ảnh và kỹ năng DOCX/Excel/PowerPoint cơ bản đã sẵn sàng.'
      } else {
        Write-SafeStatus 'Hoàn tất: OpenClaw, Telegram, tạo ảnh và kỹ năng DOCX/Excel/PowerPoint cơ bản đã sẵn sàng (không cài Zalo).'
      }
      Invoke-SafeTelegramInstallNotice -TargetType 'emtroly' -SettingsObj $settings -OpenClawRoot $root
      exit 0
    }

    $botReady = $true
    if (-not [string]::IsNullOrWhiteSpace($deferredEditorError)) {
      $job = @{ id = $editorJobId; model = $settings.model }
      $tmp = "$pending.$($job.id).tmp"
      [IO.File]::WriteAllText($tmp, ($job | ConvertTo-Json -Compress))
      [IO.File]::Move($tmp, $pending)
      $stage = 'editor'
      if ($deferredEditorTechDetail) { $lastTechnicalDetail = $deferredEditorTechDetail }
      throw $deferredEditorError
    }

    if ($editorCompletedEarly) {
      if ($zaloEnabled -and $hasTelegramToken) {
        Write-SafeStatus 'Hoàn tất: Đã cài trọn gói từ A–Z gồm Codex CLI, Antigravity IDE, Codex Extension, OpenClaw, Zalo (/zaloqr, /zalostatus), tạo ảnh và DOCX/Excel/PowerPoint.'
      } elseif ($zaloEnabled) {
        Write-SafeStatus 'Hoàn tất: Đã cài trọn gói từ A–Z gồm Codex CLI, Antigravity IDE, Codex Extension, OpenClaw (Gateway Token: emtroly), Zalo cá nhân, tạo ảnh và DOCX/Excel/PowerPoint (Telegram tùy chọn: chưa gắn).'
      } elseif ($hasTelegramToken) {
        Write-SafeStatus 'Hoàn tất: Đã cài trọn gói từ A–Z gồm Codex CLI, Antigravity IDE, Codex Extension, OpenClaw, Telegram, tạo ảnh và DOCX/Excel/PowerPoint (đã bỏ qua Zalo theo lựa chọn).'
      } else {
        Write-SafeStatus 'Hoàn tất: Đã cài trọn gói từ A–Z gồm Codex CLI, Antigravity IDE, Codex Extension, OpenClaw (Gateway Token: emtroly), tạo ảnh và DOCX/Excel/PowerPoint (Telegram tùy chọn: chưa gắn).'
      }
      Invoke-SafeTelegramInstallNotice -TargetType 'emtroly' -SettingsObj $settings -OpenClawRoot $root
      exit 0
    }
  }

  # -EditorOnly retry mode (resuming a deferred Antigravity/Codex job after OpenClaw is already running)
  $stage = 'editor'
  if (-not (Test-Path -LiteralPath $pending -PathType Leaf)) { throw 'invalid-editor-job' }
  $job = [IO.File]::ReadAllText($pending) | ConvertFrom-Json
  if ($job.id -cnotmatch '^[a-f0-9]{32}$' -or $job.model -notin @('gpt-6.2-sol','GPT-6.1-terra','gpt-6.2-astra')) { throw 'invalid-editor-job' }
  $botReady = $true
  $mutex = New-Object Threading.Mutex($false, ('EmTroLy-Codex-' + $job.id))
  try { $locked = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $locked = $true }
  if (-not $locked) { throw 'editor-busy' }
  if (-not (Test-Path -LiteralPath $pending)) { throw 'invalid-editor-job' }
  $editorSettings = [pscustomobject]@{ model=$job.model; base_url='https://codex.anhlaptrinh.vn/v1'; ai_api_key=$settings.ai_api_key; job_id=$job.id }
  if (Get-Command -Name 'Install-EmTroLyCodexCliFirst' -ErrorAction Ignore) {
    [void](Install-EmTroLyCodexCliFirst -Settings $editorSettings -PayloadRoot $PayloadRoot -StatusFile $LogFile -EditorJobId $job.id -CheckLatestVersion)
  }
  Invoke-EditorStepWithCodexAutoHeal -EditorSettingsObj $editorSettings
  if (Get-Command -Name 'Install-EmTroLyAppShortcut' -ErrorAction Ignore) {
    try { [void](Install-EmTroLyAppShortcut -PayloadRoot $PayloadRoot) } catch { }
  }
  Remove-Item -LiteralPath $pending -ErrorAction Stop
  $zaloInstalledAfterRetry = Test-Path -LiteralPath (Join-Path $root 'workspace\skills\telegram-zalo-owner-login\SKILL.md') -PathType Leaf
  if ($zaloInstalledAfterRetry) {
    Write-SafeStatus 'Hoàn tất: Đã cài trọn gói từ A–Z gồm Codex CLI, Antigravity IDE, Codex Extension, OpenClaw, Zalo (/zaloqr, /zalostatus), tạo ảnh và DOCX/Excel/PowerPoint.'
  } else {
    Write-SafeStatus 'Hoàn tất: Đã cài trọn gói từ A–Z gồm Codex CLI, Antigravity IDE, Codex Extension, OpenClaw, Telegram, tạo ảnh và DOCX/Excel/PowerPoint.'
  }
  Invoke-SafeTelegramInstallNotice -TargetType 'emtroly' -SettingsObj $settings -OpenClawRoot $root
  exit 0
} catch {
  $code = [string]$_.Exception.Message
  $safeMessages = @{
    'invalid-editor-job' = 'Không tìm thấy phiên cài Codex hợp lệ.'
    'editor-busy' = 'Một cửa sổ khác đang cài Codex. Hãy đợi cửa sổ đó hoàn tất.'
    'invalid-member' = 'Tên trợ lý không hợp lệ.'
    'cli-probe-missing' = 'Thiếu công cụ kiểm tra lệnh OpenClaw.'
    'cli-probe-conflict' = 'Đã có lệnh openclaw khác. Bộ cài giữ nguyên lệnh cũ; cần xử lý xung đột trước khi dùng lệnh mặc định.'
    'cli-probe-path' = 'PowerShell mới không nhận đúng lệnh openclaw trong PATH.'
    'cli-probe-version' = 'Không xác minh được phiên bản của lệnh openclaw.'
    'cli-probe-status' = 'Lệnh openclaw status chưa chạy thành công trong PowerShell mới.'
    'cli-probe-timeout' = 'Hết thời gian kiểm tra lệnh openclaw trong PowerShell mới.'
    'cli-probe-failed' = 'Không kiểm tra được lệnh openclaw trong PowerShell mới.'
    'editor-module-missing' = 'Bộ cài thiếu mô-đun Antigravity và Codex.'
    'editor-data-exists' = 'Thư mục dữ liệu Em Trợ Lý đã tồn tại; bộ cài không ghi đè dữ liệu cũ.'
    'editor-data-recovery-failed' = 'Không thể tự lưu thư mục Em Trợ Lý cài dở. Hãy đóng Antigravity rồi thử lại.'
    'editor-desktop-missing' = 'Không tìm thấy Desktop hoặc Windows Script Host để tạo shortcut an toàn.'
    'editor-invalid-path' = 'Đường dẫn Windows chứa ký tự bộ cài chưa hỗ trợ; dữ liệu hiện có không bị ghi đè.'
    'editor-select-existing' = 'Máy có Antigravity. Hãy tích “Máy đã có Antigravity IDE” để chỉ cài OpenClaw và Zalo.'
    'editor-registry-ambiguous' = 'Có thông tin Antigravity cũ trong Windows nhưng không xác định được đường dẫn. Hãy kiểm tra ứng dụng đã cài; bộ cài không tự xóa dữ liệu.'
    'editor-provider-unsupported' = 'Codex hiện chỉ hỗ trợ provider codex.anhlaptrinh.vn/v1 trong bộ cài này.'
    'editor-download-failed' = 'Không tải được Antigravity IDE hoặc Codex Extension. Kiểm tra Internet và dung lượng trống.'
    'editor-download-checksum' = 'Tệp tải về không khớp mã kiểm tra; đã dừng để bảo vệ máy.'
    'editor-installer-signature-invalid' = 'Không xác minh được chữ ký hoặc mã kiểm tra của bộ cài Antigravity IDE.'
    'editor-installed-signature-invalid' = 'Antigravity IDE sau khi cài không đúng cấu trúc hoặc phiên bản được hỗ trợ.'
    'editor-signature-invalid' = 'Không xác minh được chữ ký Google của Antigravity IDE.'
    'editor-install-failed' = 'Antigravity IDE chưa cài được.'
    'editor-cli-missing' = 'Không tìm thấy công cụ dòng lệnh Antigravity IDE.'
    'editor-version-unsupported' = 'Antigravity IDE có sẵn không tương thích với Codex trong bộ cài này; bộ cài không thay đổi phần mềm cũ.'
    'editor-extension-install-failed' = 'Không cài được Codex Extension vào thư mục riêng.'
    'editor-extension-verification-failed' = 'Không xác minh được phiên bản Codex Extension trong thư mục riêng.'
    'editor-codex-missing' = 'Codex Extension thiếu chương trình Codex cho Windows.'
    'editor-codex-probe-failed' = 'Codex chưa hoàn thành yêu cầu kiểm tra. Kiểm tra API key, model, mạng và quyền chạy Codex.'
    'editor-activation-missing' = 'Bộ cài thiếu công cụ kiểm tra kích hoạt Codex Extension.'
    'editor-activation-failed' = 'Antigravity chưa kích hoạt được Codex Extension. Cài đặt chưa hoàn tất.'
    'editor-process-timeout' = 'Hết thời gian cài hoặc kiểm tra Antigravity/Codex.'
    'editor-shortcut-failed' = 'Không tạo được shortcut Antigravity riêng trên Desktop.'
    'unsupported-architecture' = 'Bộ cài yêu cầu Windows x64, không hỗ trợ ARM64 hoặc Windows 32 bit.'
    'missing-assistant-name' = 'Chưa nhập tên trợ lý.'
    'invalid-owners' = 'Danh sách Telegram Owner IDs không hợp lệ.'
    'invalid-group' = 'ID nhóm Telegram phải là số âm.'
    'invalid-telegram-token' = 'Token bot Telegram không đúng định dạng.'
    'missing-api-key' = 'Chưa nhập khóa API của nhà cung cấp.'
    'invalid-model' = 'Mô hình đã chọn không được hỗ trợ.'
    'invalid-base-url' = 'URL nhà cung cấp phải dùng HTTPS, không chứa tài khoản, truy vấn hoặc phần neo.'
    'invalid-port' = 'Cổng Gateway phải là 0 hoặc từ 1024 đến 65000.'
    'invalid-gateway-token' = 'Gateway Token mặc định phải là emtroly.'
    'full-access-consent-required' = 'Cần xác nhận đã hiểu cảnh báo Full Exec.'
    'invalid-qr-owner' = 'QR owner phải thuộc danh sách Telegram Owner IDs.'
    'zalo-required' = 'Bộ cài yêu cầu bật plugin Zalo.'
    'editor-ide-missing' = 'Máy chưa có Antigravity IDE. Hãy cài đặt Phần 2 (Antigravity IDE) trước khi cài đặt Codex Extension.'
    'codex-cli-install-failed' = 'Chưa tải hoặc giải nén được công cụ Codex CLI. Hãy kiểm tra kết nối Internet và thử lại.'
    'invalid-component-selection' = 'Danh sách thành phần chọn cài đặt không hợp lệ.'
    'instance-exists' = 'Thư mục OpenClaw đã tồn tại; dữ liệu cũ được giữ nguyên.'
    'incomplete-openclaw-state' = 'Thư mục OpenClaw đang cài dở hoặc lẫn dữ liệu khác. Bộ cài không báo thành công và không ghi đè. Hãy sao lưu dữ liệu cần giữ, dùng Reset cài lại từ đầu, rồi cài lại.'
    'insufficient-disk-space' = 'Ổ đĩa không đủ dung lượng trống để cài đặt an toàn (cần tối thiểu 2.5 GB cho trọn gói hoặc 1.2 GB nếu bỏ qua Antigravity). Hãy dọn bớt ổ cứng rồi thử lại.'
    'provider-unavailable' = 'Không kết nối được API. Hãy kiểm tra URL, khóa API và kết nối Internet.'
    'provider-model-unavailable' = 'Nhà cung cấp không công bố mô hình đã chọn tại /models.'
    'telegram-unavailable' = 'Không kết nối được bot Telegram. Hãy kiểm tra token và kết nối Internet.'
    'telegram-invalid-bot' = 'Telegram không xác nhận đây là bot hợp lệ.'
    'Node.js/npm dependency verification failed.' = 'Không xác minh được Node.js và npm sau khi chuẩn bị môi trường.'
    'Node.js download failed.' = 'Không tải được Node.js từ nodejs.org. Hãy kiểm tra kết nối Internet và quyền tải tệp.'
    'Python download failed.' = 'Không tải được Python từ python.org. Hãy kiểm tra kết nối Internet và quyền tải tệp.'
    'FFmpeg download failed.' = 'Không tải được FFmpeg. Hãy kiểm tra kết nối Internet và quyền tải tệp.'
    'Python dependency verification failed.' = 'Python chưa sẵn sàng sau khi cài đặt.'
    'FFmpeg dependency verification failed.' = 'FFmpeg chưa sẵn sàng sau khi cài đặt.'
    'OpenClaw CLI PATH helper is missing.' = 'Bộ cài thiếu công cụ đăng ký lệnh openclaw.'
    'OpenClaw CLI PATH installation failed.' = 'Không đăng ký được lệnh openclaw vào PATH của tài khoản Windows.'
    'OpenClaw CLI shim was not created.' = 'Không tìm thấy lệnh openclaw vừa đăng ký.'
    'OpenClaw CLI shim verification failed.' = 'Đã tạo lệnh openclaw nhưng không xác minh được phiên bản.'
    'FFmpeg checksum verification failed.' = 'Mã kiểm tra của gói FFmpeg không khớp. Bộ cài đã dừng.'
    'Portable Node checksum verification failed.' = 'Mã kiểm tra của gói Node.js không khớp. Bộ cài đã dừng.'
    'Python installer signature verification failed.' = 'Không xác minh được chữ ký số của bộ cài Python.'
    'Private OpenClaw installation failed.' = 'Không cài được OpenClaw qua npm. Hãy kiểm tra kết nối Internet và quyền ghi tệp.'
    'openclaw-npm-verification-failed' = 'Quá trình npm install đã kết thúc nhưng thiếu tệp gói OpenClaw bắt buộc (package.json hoặc openclaw.cmd). Không thể hoàn tất cài đặt; vui lòng thử cài lại.'
    'OpenClaw installation verification failed: missing required package.json or openclaw.cmd.' = 'Quá trình npm install đã kết thúc nhưng thiếu tệp gói OpenClaw bắt buộc (package.json hoặc openclaw.cmd). Không thể hoàn tất cài đặt; vui lòng thử cài lại.'
    'missing-payload' = 'Bộ cài thiếu thành phần OpenClaw.'
    'installer-failed' = 'Bước cài OpenClaw trả về lỗi.'
    'incomplete-installation' = 'Bộ cài chưa tạo đủ các tệp cần thiết.'
    'runtime-version-mismatch' = 'Phiên bản OpenClaw đã cài không khớp phiên bản mục tiêu.'
    'approval-check-failed' = 'Không xác minh được quyền Full Exec của trợ lý chính.'
    'owner-permissions-check-failed' = 'Không xác minh được quyền của tất cả Telegram Owner IDs đã nhập.'
    'gateway-health-failed' = 'Gateway đã cài nhưng chưa phản hồi khi kiểm tra kết nối.'
    'zalo-qr-plugin-not-loaded' = 'Gateway chưa nạp plugin cung cấp lệnh /zaloqr.'
    'zalo-plugin-not-loaded' = 'Gateway chưa nạp plugin Zalo Personal.'
    'zalo-qr-command-not-registered' = 'Plugin Zalo chưa đăng ký đủ lệnh /zaloqr và /zalostatus.'
    'telegram-command-menu-not-registered' = 'Chưa xác nhận được /zaloqr và /zalostatus trong menu Telegram. Hãy kiểm tra kết nối Telegram; dữ liệu đã tạo được giữ nguyên.'
  }
  $message = if ($safeMessages.ContainsKey($code)) { $safeMessages[$code] } else { "Chưa hoàn tất bước $stage. Dữ liệu đã tạo được giữ nguyên." }
  if ($code -eq 'Private OpenClaw installation failed.' -and $lastTechnicalDetail -match 'ERR_SSL_DECRYPTION_FAILED_OR_BAD_RECORD_MAC|ERR_SSL_CIPHER_OPERATION_FAILED|ossl_gcm_stream_update|ciphercommon_gcm|decryption failed or bad record mac|decryption operation failed') {
    $sslErrTag = if ($lastTechnicalDetail -match 'ERR_SSL_DECRYPTION_FAILED_OR_BAD_RECORD_MAC') { 'ERR_SSL_DECRYPTION_FAILED_OR_BAD_RECORD_MAC' } elseif ($lastTechnicalDetail -match 'ossl_gcm_stream_update') { 'ERR_SSL_CIPHER_OPERATION_FAILED (ossl_gcm_stream_update)' } else { 'ERR_SSL_CIPHER_OPERATION_FAILED' }
    $message = "Không cài được OpenClaw vì npm/OpenSSL không giải mã được dữ liệu HTTPS khi tải gói ($sslErrTag). Bộ cài đã tự động thử Node LTS (nếu có), TLS 1.2, ChaCha20, cầu nối HTTPS Windows SChannel, giảm kết nối đồng thời và bộ nhớ đệm riêng nhưng quá trình tải vẫn lỗi giải mã. Hãy kiểm tra đường truyền mạng (hoặc thử đổi mạng / tắt VPN hoặc proxy nếu đang bật) rồi thử cài lại."
  }
  if ($safeMessages.ContainsKey($code) -and $code -cmatch '^[a-z0-9-]+$') { $message += " Mã chẩn đoán: $code." }
  if (-not [string]::IsNullOrWhiteSpace($lastAutoHealSummary)) {
    $message += " Ghi chú từ Codex tự sửa lỗi: $lastAutoHealSummary"
  }
  if ($stage -eq 'install' -and (Test-Path -LiteralPath $zaloStageFile)) {
    $zaloStep = [IO.File]::ReadAllText($zaloStageFile, [Text.Encoding]::ASCII).Trim()
    if ($zaloStep -in @('preflight','version','plugin-inspect','plugin-install','plugin-enable','plugin-doctor','plugin-source','gateway-stop','zalo-config','qr-install','typing-check','mention-patch','gateway-start','verify')) {
      $message = "Chưa hoàn tất cài đặt Zalo (bước: $zaloStep). Dữ liệu đã tạo được giữ nguyên."
      if (Test-Path -LiteralPath $zaloDetailFile) {
        $zaloDetail = [IO.File]::ReadAllText($zaloDetailFile, [Text.Encoding]::ASCII).Trim()
        if ($zaloDetail -in @('cli-error','permission-denied','gateway-unavailable','plugin-busy','approval-required','plugin-not-found','plugin-version-mismatch','plugin-not-loaded','invalid-response')) {
          $message += " Mã chẩn đoán: $zaloDetail."
        }
      }
    }
  }
  if ([string]::IsNullOrWhiteSpace($lastTechnicalDetail)) {
    $lastTechnicalDetail = Get-SafeRecentErrorTrace -CaughtRecord $_ -SettingsObj $settings
  }
  if ($stage -eq 'install') {
    $primaryTrace = ($lastTechnicalDetail -split '--- Nhật ký tiến trình cài đặt gần nhất ---', 2)[0]
    $depErrBlob = ($code + "`n" + $primaryTrace)
    if ($depErrBlob -match 'Node\.js/npm dependency verification failed|Node\.js download failed|Portable Node checksum verification failed|Python download failed|Python dependency verification failed|Python installer signature verification failed|Python user installation failed|FFmpeg download failed|FFmpeg checksum verification failed|FFmpeg dependency verification failed') {
      $stage = 'dependencies'
    }
  }
  $primaryErrSummary = if (-not [string]::IsNullOrWhiteSpace($primaryInstallerError)) { $primaryInstallerError } else { $code }
  if ($primaryErrSummary -eq 'Private OpenClaw installation failed.' -and $lastTechnicalDetail -match '(ERR_SSL_DECRYPTION_FAILED_OR_BAD_RECORD_MAC|ERR_SSL_CIPHER_OPERATION_FAILED|ossl_gcm_stream_update|ciphercommon_gcm)') {
    $primaryErrSummary = "$primaryErrSummary ($($Matches[1]) - npm/OpenSSL failed to decrypt HTTPS data)"
  }
  $structuredDetailParts = New-Object System.Collections.Generic.List[string]
  [void]$structuredDetailParts.Add("=== Primary installer error ===`r`n$primaryErrSummary")
  if (-not [string]::IsNullOrWhiteSpace($lastAutoHealDiagnosticError)) {
    [void]$structuredDetailParts.Add("=== Auto-Heal diagnostic error ===`r`n$lastAutoHealDiagnosticError")
  }
  if (-not [string]::IsNullOrWhiteSpace($lastTechnicalDetail)) {
    [void]$structuredDetailParts.Add($lastTechnicalDetail)
  }
  $structuredTechnicalDetail = ($structuredDetailParts -join "`r`n`r`n").Trim()
  Write-RedactedInstallLog -Entry ("FINAL_ERROR [$code]: " + $message + " | " + $structuredTechnicalDetail)
  try {
    $diagObj = [ordered]@{
      timestamp             = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
      stage                 = $stage
      code                  = $code
      friendlyMessage       = $message
      primaryInstallerError = $primaryErrSummary
      autoHealSummary       = $lastAutoHealSummary
      autoHealError         = $lastAutoHealDiagnosticError
      technicalDetail       = $structuredTechnicalDetail
      installLogPath        = $persistentInstallLog
    }
    [void](Write-SharedUtf8FileWithRetry -Path $diagJsonFile -Content ($diagObj | ConvertTo-Json -Depth 5))
  } catch { }
  if ($botReady) {
    Write-SafeStatus ("Trợ lý đã sẵn sàng. Codex chưa cài xong. " + $message)
    exit 3
  }
  try { Write-SafeStatus $message } catch { }
  exit 1
} finally {
  if ($locked) { $mutex.ReleaseMutex() }
  if ($mutex) { $mutex.Dispose() }
  Remove-Item -LiteralPath $SettingsFile -Force -ErrorAction SilentlyContinue
  Remove-Item -LiteralPath $zaloStageFile -Force -ErrorAction SilentlyContinue
  Remove-Item -LiteralPath $zaloDetailFile -Force -ErrorAction SilentlyContinue
  Remove-Item -LiteralPath $installCaptureFile -Force -ErrorAction SilentlyContinue
  Remove-Item Env:MEMBER_INSTALL_ZALO_STAGE_FILE -ErrorAction SilentlyContinue
  Remove-Item Env:EMTROLY_INSTALL_LOG_FILE -ErrorAction SilentlyContinue
  $settings = $null
  $headers = $null
  $config = $null
}
