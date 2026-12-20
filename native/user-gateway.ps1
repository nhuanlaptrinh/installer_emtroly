function Resolve-UserGatewayNodeExe {
  param([string]$Root = '')
  if ($Root) {
    $instPath = Join-Path $Root 'installer-instance.json'
    if (Test-Path -LiteralPath $instPath -PathType Leaf) {
      try {
        $instObj = Get-Content -LiteralPath $instPath -Encoding UTF8 -Raw | ConvertFrom-Json
        if ($instObj.PSObject.Properties['node'] -and $instObj.node -and (Test-Path -LiteralPath $instObj.node -PathType Leaf)) {
          return [string]$instObj.node
        }
      } catch { }
    }
  }
  if ($env:LOCALAPPDATA) {
    $depDir = Join-Path $env:LOCALAPPDATA 'MemberInstaller\dependencies'
    if (Test-Path -LiteralPath $depDir -PathType Container) {
      $portNode = @(Get-ChildItem -LiteralPath $depDir -Directory -Filter 'node-v*' -ErrorAction SilentlyContinue | Sort-Object Name -Descending | ForEach-Object { Join-Path $_.FullName 'node.exe' } | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1)
      if ($portNode.Count -gt 0) { return [string]$portNode[0] }
    }
  }
  $cmdNode = Get-Command node.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if (-not $cmdNode) { $cmdNode = Get-Command node -ErrorAction SilentlyContinue | Select-Object -First 1 }
  if ($cmdNode -and $cmdNode.Source) { return [string]$cmdNode.Source }
  return 'node'
}

function Test-UserGatewayWshDisabled {
  foreach ($regKey in @('HKCU:\Software\Microsoft\Windows Script Host\Settings', 'HKLM:\Software\Microsoft\Windows Script Host\Settings')) {
    try {
      $prop = Get-ItemProperty -Path $regKey -Name 'Enabled' -ErrorAction SilentlyContinue
      if ($null -ne $prop -and [int]$prop.Enabled -eq 0) { return $true }
    } catch { }
  }
  if ($env:SystemRoot) {
    $wscriptCand = Join-Path $env:SystemRoot 'System32\wscript.exe'
    $vbDllCand = Join-Path $env:SystemRoot 'System32\vbscript.dll'
    if (-not (Test-Path -LiteralPath $wscriptCand -PathType Leaf) -or -not (Test-Path -LiteralPath $vbDllCand -PathType Leaf)) {
      return $true
    }
  }
  try {
    $userChoice = Get-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\.vbs\UserChoice' -Name 'ProgId' -ErrorAction SilentlyContinue
    if ($userChoice -and $userChoice.ProgId -and ([string]$userChoice.ProgId -notmatch '^(?i)VBSFile|Applications\\wscript\.exe$')) {
      return $true
    }
  } catch { }
  return $false
}

function Install-UserGateway {
  param([string]$Root, [string]$CliEntry, [int]$Port, [string]$Python = '')
  $manifestPath = Join-Path $Root 'installer-instance.json'
  $manifest = Get-Content -LiteralPath $manifestPath -Encoding UTF8 -Raw | ConvertFrom-Json
  $resolvedNode = Resolve-UserGatewayNodeExe -Root $Root
  if ($resolvedNode -eq 'node') { $resolvedNode = (Get-Command node -ErrorAction Stop).Source }
  $manifest | Add-Member -NotePropertyName mode -NotePropertyValue 'user' -Force
  $manifest | Add-Member -NotePropertyName node -NotePropertyValue $resolvedNode -Force
  if ($Python) { $manifest | Add-Member -NotePropertyName python -NotePropertyValue $Python -Force }
  $manifest | Add-Member -NotePropertyName home -NotePropertyValue $env:USERPROFILE -Force
  $manifest | Add-Member -NotePropertyName path -NotePropertyValue $env:Path -Force
  [IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
  Copy-Item (Join-Path $PSScriptRoot 'user-gateway.ps1') (Join-Path $Root 'user-gateway.ps1') -Force
  Copy-Item (Join-Path $PSScriptRoot 'user-gateway.cjs') (Join-Path $Root 'user-gateway.cjs') -Force
  $launcher = @'
$ErrorActionPreference = 'Stop'
$instance = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'installer-instance.json') -Encoding UTF8 -Raw | ConvertFrom-Json
. (Join-Path $PSScriptRoot 'windows-instance.ps1')
. (Join-Path $PSScriptRoot 'user-gateway.ps1')
Set-OpenClawInstanceEnvironment -Root $instance.root -InstanceProfile $instance.profile -CliEntry $instance.cli_entry
$env:Path = $instance.path
Invoke-InstanceCli -Root $instance.root -CliEntry $instance.cli_entry @args
exit $LASTEXITCODE
'@
  [IO.File]::WriteAllText((Join-Path $Root 'openclaw-instance.ps1'), $launcher, [Text.UTF8Encoding]::new($false))
  $startup = [Environment]::GetFolderPath([Environment+SpecialFolder]::Startup)
  if (-not $startup) { throw 'Windows user Startup directory is unavailable.' }
  $startupFile = Join-Path $startup ("OpenClaw-$($manifest.profile).vbs")
  $startupCmdFile = Join-Path $startup ("OpenClaw-$($manifest.profile).cmd")
  $psExePath = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
  $command = '"' + $psExePath + '" -NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + (Join-Path $Root 'openclaw-instance.ps1') + '" gateway start'
  $wshDisabled = Test-UserGatewayWshDisabled
  if ($wshDisabled) {
    if (Test-Path -LiteralPath $startupFile -PathType Leaf) {
      Remove-Item -LiteralPath $startupFile -Force -ErrorAction SilentlyContinue
    }
    $escapedCmd = $command.Replace('%', '%%')
    $cmdBody = "@echo off`r`nchcp 65001 >nul`r`nstart `"`" /min $escapedCmd`r`n"
    [IO.File]::WriteAllText($startupCmdFile, $cmdBody, [Text.UTF8Encoding]::new($false))
  } else {
    if (Test-Path -LiteralPath $startupCmdFile -PathType Leaf) {
      Remove-Item -LiteralPath $startupCmdFile -Force -ErrorAction SilentlyContinue
    }
    $body = 'CreateObject("WScript.Shell").Run "' + $command.Replace('"','""') + '", 0, False'
    [IO.File]::WriteAllText($startupFile, $body, [Text.Encoding]::Unicode)
  }
  $ensureVbs = Join-Path $Root 'user-gateway-ensure.vbs'
  $ensureCmd = '"' + $resolvedNode + '" "' + (Join-Path $Root 'user-gateway.cjs') + '" ensure'
  $ensureBody = 'CreateObject("WScript.Shell").Run "' + $ensureCmd.Replace('"','""') + '", 0, False'
  [IO.File]::WriteAllText($ensureVbs, $ensureBody, [Text.Encoding]::Unicode)
  $tempPrefix = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\') + '\'
  $rootFull = [IO.Path]::GetFullPath($Root)
  if ($env:EMTROLY_SKIP_WATCHDOG_TASK -ne '1' -and -not $rootFull.StartsWith($tempPrefix, [StringComparison]::OrdinalIgnoreCase)) {
    try {
      $taskName = "OpenClaw-Watchdog-$($manifest.profile)"
      $wscriptExe = Join-Path $env:SystemRoot 'System32\wscript.exe'
      $schtasksExe = Join-Path $env:SystemRoot 'System32\schtasks.exe'
      if (Test-Path -LiteralPath $schtasksExe -PathType Leaf) {
        if (-not $wshDisabled -and (Test-Path -LiteralPath $wscriptExe -PathType Leaf)) {
          $tr = "`"$wscriptExe`" //B //NoLogo `"$ensureVbs`""
        } else {
          $cjsWatch = Join-Path $Root 'user-gateway.cjs'
          $tr = "`"$psExePath`" -NoLogo -NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -Command `"& '$($resolvedNode.Replace('''',''''''))' '$($cjsWatch.Replace('''',''''''))' ensure`""
        }
        & $schtasksExe /Create /F /RL LIMITED /SC MINUTE /MO 2 /TN $taskName /TR $tr *> $null
      }
    } catch { }
  }
}

function Test-StaleGatewayPidRecord {
  param(
    [Parameter(Mandatory=$true)][string]$PidPath,
    [psobject]$Record = $null,
    [int]$StaleSeconds = 60
  )
  if ($env:EMTROLY_STALE_PID_SECONDS -match '^[1-9][0-9]*$') {
    $StaleSeconds = [int]$env:EMTROLY_STALE_PID_SECONDS
  }
  $ageSec = 0.0
  try {
    $ageSec = ([DateTime]::UtcNow - (Get-Item -LiteralPath $PidPath).LastWriteTimeUtc).TotalSeconds
  } catch { }
  if ($Record -and $Record.PSObject.Properties['startedAt'] -and $Record.startedAt) {
    try {
      $startedUtc = [DateTimeOffset]::FromUnixTimeMilliseconds([long]$Record.startedAt).UtcDateTime
      $ageSec = [Math]::Max($ageSec, ([DateTime]::UtcNow - $startedUtc).TotalSeconds)
    } catch { }
  }
  return ($ageSec -ge $StaleSeconds)
}

function Invoke-InstanceCli {
  param([string]$Root, [string]$CliEntry, [Parameter(ValueFromRemainingArguments=$true)][string[]]$Arguments)
  $nodeExe = Resolve-UserGatewayNodeExe -Root $Root
  if ($nodeExe -ne 'node' -and (Test-Path -LiteralPath $nodeExe -PathType Leaf)) {
    $nodeDir = Split-Path -Parent $nodeExe
    if ($nodeDir -and (($env:Path -split ';') -notcontains $nodeDir)) { $env:Path = "$nodeDir;$env:Path" }
  }
  if ($Arguments.Count -lt 2 -or $Arguments[0] -ne 'gateway' -or $Arguments[1] -notin @('install','start','stop','restart','status')) {
    & $nodeExe $CliEntry @Arguments
    $global:LASTEXITCODE = $LASTEXITCODE
    return
  }
  $action = $Arguments[1]
  if ($action -eq 'install') { $global:LASTEXITCODE = 0; return }
  if ($action -eq 'status') {
    $prevGwStEap = $ErrorActionPreference
    try {
      $ErrorActionPreference = 'Continue'
      if ($Arguments -contains '--require-rpc') {
        & $nodeExe $CliEntry @Arguments
      } else {
        & $nodeExe $CliEntry gateway health --json 2>$null
      }
      $global:LASTEXITCODE = $LASTEXITCODE
    } finally {
      $ErrorActionPreference = $prevGwStEap
    }
    return
  }
  $pidPath = Join-Path $Root 'user-gateway.pid.json'
  $stopSentinel = Join-Path $Root 'user-gateway.stop'
  $manualStopSentinel = Join-Path $Root 'user-gateway.manual-stop'
  $target = $null
  $supervisorProc = $null
  if (Test-Path $pidPath) {
    $record = $null
    try {
      $record = Get-Content -LiteralPath $pidPath -Raw | ConvertFrom-Json
    } catch {
      if (Test-StaleGatewayPidRecord -PidPath $pidPath) {
        Remove-Item -LiteralPath $pidPath -Force -ErrorAction SilentlyContinue
      } else {
        throw 'Gateway PID file is corrupted or being written.'
      }
    }
    if ($record) {
      if ($record.PSObject.Properties['supervisorPid'] -and $record.supervisorPid) {
        $supCandidate = Get-CimInstance Win32_Process -Filter "ProcessId = $($record.supervisorPid)" -ErrorAction SilentlyContinue
        if ($supCandidate -and $supCandidate.CommandLine -like '*user-gateway.cjs*') {
          $supervisorProc = $supCandidate
        }
      }
      if (-not $record.pid) {
        $launcherRunning = @(Get-CimInstance Win32_Process -Filter "Name = 'node.exe'" -ErrorAction SilentlyContinue | Where-Object {
          $_.CommandLine -like '*user-gateway.cjs*' -and $_.CommandLine -like "*$Root*"
        }).Count -gt 0
        $preBootNullPid = $false
        try {
          $osBootCheck = (Get-CimInstance Win32_OperatingSystem -ErrorAction Stop).LastBootUpTime.ToUniversalTime()
          if ((Get-Item -LiteralPath $pidPath).LastWriteTimeUtc -lt $osBootCheck) { $preBootNullPid = $true }
        } catch { }
        if (-not $launcherRunning -and ($preBootNullPid -or (Test-StaleGatewayPidRecord -PidPath $pidPath -Record $record))) {
          Remove-Item -LiteralPath $pidPath -Force -ErrorAction SilentlyContinue
        } else {
          throw 'Gateway startup is still in progress. Wait before retrying.'
        }
      } else {
        $target = Get-CimInstance Win32_Process -Filter "ProcessId = $($record.pid)" -ErrorAction Stop
        $belongsToInstance = $target -and ($target.CommandLine -match '\bgateway\s+run\b') -and (
          $target.CommandLine -like "*$CliEntry*" -or
          ($Root -and $target.CommandLine.IndexOf($Root, [StringComparison]::OrdinalIgnoreCase) -ge 0 -and $target.CommandLine -match 'openclaw\.mjs')
        )
        if ($target -and -not $belongsToInstance) {
          $staleFromPreBoot = $false
          try {
            $osBootUtc = (Get-CimInstance Win32_OperatingSystem -ErrorAction Stop).LastBootUpTime.ToUniversalTime()
            $pidWriteUtc = (Get-Item -LiteralPath $pidPath).LastWriteTimeUtc
            if ($pidWriteUtc -lt $osBootUtc) { $staleFromPreBoot = $true }
          } catch { }
          if ($staleFromPreBoot -and $action -eq 'start') {
            Remove-Item -LiteralPath $pidPath -Force -ErrorAction SilentlyContinue
            $target = $null
          } else {
            throw 'Saved PID belongs to another process. Nothing was stopped.'
          }
        }
        if (-not $target -and -not $supervisorProc -and (Test-Path -LiteralPath $pidPath)) { Remove-Item -LiteralPath $pidPath -Force -ErrorAction SilentlyContinue }
      }
    }
  }
  if ($action -in @('stop','restart') -and ($target -or $supervisorProc)) {
    if ($action -eq 'stop') {
      [IO.File]::WriteAllText($manualStopSentinel, 'manual-stop', [Text.UTF8Encoding]::new($false))
    }
    [IO.File]::WriteAllText($stopSentinel, 'stop', [Text.UTF8Encoding]::new($false))
    # Give supervisor up to 2.5s to self-terminate gracefully via stopSentinel (crucial if started under UAC Admin)
    for ($graceIdx = 0; $graceIdx -lt 10; $graceIdx++) {
      $supAlive = $supervisorProc -and (Get-Process -Id ([int]$record.supervisorPid) -ErrorAction SilentlyContinue)
      $gwAlive = $target -and (Get-Process -Id ([int]$record.pid) -ErrorAction SilentlyContinue)
      if (-not $supAlive -and -not $gwAlive) { break }
      Start-Sleep -Milliseconds 250
    }
    if ($supervisorProc) {
      Stop-Process -Id ([int]$record.supervisorPid) -Force -ErrorAction SilentlyContinue
      Wait-Process -Id ([int]$record.supervisorPid) -Timeout 10 -ErrorAction SilentlyContinue
    }
    if ($target) {
      Stop-Process -Id $record.pid -Force -ErrorAction SilentlyContinue
      Wait-Process -Id $record.pid -Timeout 30 -ErrorAction SilentlyContinue
    }
    Remove-Item -LiteralPath $pidPath -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $stopSentinel -Force -ErrorAction SilentlyContinue
    $target = $null
    $supervisorProc = $null
  } elseif ($action -eq 'stop') {
    [IO.File]::WriteAllText($manualStopSentinel, 'manual-stop', [Text.UTF8Encoding]::new($false))
  }
  if ($action -in @('start','restart') -and -not $target) {
    if (Test-Path -LiteralPath $manualStopSentinel) {
      Remove-Item -LiteralPath $manualStopSentinel -Force -ErrorAction SilentlyContinue
    }
    $cjsPath = Join-Path $Root 'user-gateway.cjs'
    $spawnedDetached = $false
    $tempPrefix = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\') + '\'
    $rootFull = [IO.Path]::GetFullPath($Root)
    if ($env:EMTROLY_INPROC_SPAWN -ne '1' -and -not $env:EMTROLY_SUPERVISOR_BACKOFF_MS -and -not $rootFull.StartsWith($tempPrefix, [StringComparison]::OrdinalIgnoreCase)) {
      try {
        $startupCfg = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ ShowWindow = [uint16]0 } -ErrorAction Stop
        $wmiRes = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
          CommandLine = "`"$nodeExe`" `"$cjsPath`" start"
          CurrentDirectory = $Root
          ProcessStartupInformation = $startupCfg
        } -ErrorAction Stop
        if ($null -ne $wmiRes -and [int]$wmiRes.ReturnValue -eq 0) {
          $spawnedDetached = $true
        }
      } catch { }
    }
    if (-not $spawnedDetached) {
      & $nodeExe $cjsPath start
      if ($LASTEXITCODE -ne 0) { throw 'User gateway start failed.' }
    }
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
      Start-Sleep -Seconds 2
      $prevHealthEap = $ErrorActionPreference
      $healthExit = 1
      try {
        $ErrorActionPreference = 'Continue'
        & $nodeExe $CliEntry gateway health --json *> $null
        $healthExit = $LASTEXITCODE
      } catch {
        $healthExit = 1
      } finally {
        $ErrorActionPreference = $prevHealthEap
      }
      if ($healthExit -eq 0) { $global:LASTEXITCODE = 0; return }
    }
    throw 'User gateway did not become healthy. Inspect user-gateway.log; do not start another gateway.'
  }
  if ($action -in @('start','restart') -and $target) {
    $prevExistingHealthEap = $ErrorActionPreference
    $existingHealthExit = 1
    try {
      $ErrorActionPreference = 'Continue'
      & $nodeExe $CliEntry gateway health --json *> $null
      $existingHealthExit = $LASTEXITCODE
    } catch {
      $existingHealthExit = 1
    } finally {
      $ErrorActionPreference = $prevExistingHealthEap
    }
    if ($existingHealthExit -eq 0) { $global:LASTEXITCODE = 0; return }
    throw 'User gateway process exists but is not healthy. Inspect user-gateway.log; do not start another gateway.'
  }
  $global:LASTEXITCODE = 0
}
