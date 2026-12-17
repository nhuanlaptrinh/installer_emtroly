[CmdletBinding()]
param([switch]$Start)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path

function Find-FanpagePython {
  $candidates = @()
  if ($env:LOCALAPPDATA) {
    $depBase = Join-Path $env:LOCALAPPDATA 'MemberInstaller\dependencies'
    $candidates += (Join-Path $depBase 'python313\python.exe')
    $candidates += (Join-Path $depBase 'python312\python.exe')
    $candidates += @(Get-ChildItem (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python3*\python.exe') -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -ExpandProperty FullName)
  }
  if ($env:ProgramFiles) {
    $candidates += @(Get-ChildItem (Join-Path $env:ProgramFiles 'Python3*\python.exe') -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -ExpandProperty FullName)
  }
  foreach ($cmd in @(Get-Command python.exe -All -CommandType Application -ErrorAction SilentlyContinue)) {
    if ($cmd.Source -and ($cmd.Source -notlike '*\WindowsApps\*')) { $candidates += $cmd.Source }
  }
  foreach ($c in @($candidates | Where-Object { $_ } | Select-Object -Unique)) {
    if (($c -notlike '*\WindowsApps\*') -and (Test-Path -LiteralPath $c -PathType Leaf)) {
      $prev = $ErrorActionPreference
      try {
        $ErrorActionPreference = 'Continue'
        & $c -c 'import sqlite3,sys; sys.exit(0 if sys.version_info >= (3,10) else 1)' *> $null
        if ($LASTEXITCODE -eq 0) { return [pscustomobject]@{ Exe = $c; Prefix = @() } }
      } catch { } finally {
        $ErrorActionPreference = $prev
      }
    }
  }
  $py = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($py -and $py.Source) {
    $prev = $ErrorActionPreference
    try {
      $ErrorActionPreference = 'Continue'
      & $py.Source -3 -c 'import sqlite3,sys; sys.exit(0 if sys.version_info >= (3,10) else 1)' *> $null
      if ($LASTEXITCODE -eq 0) { return [pscustomobject]@{ Exe = $py.Source; Prefix = @('-3') } }
    } catch { } finally {
      $ErrorActionPreference = $prev
    }
  }
  throw 'Không tìm thấy Python 3.10+.'
}

$PyInfo = Find-FanpagePython
$Python = $PyInfo.Exe
$initArgs = @($PyInfo.Prefix) + @('-X', 'utf8', '-m', 'app.cli', '--app-root', $Root, 'init')
Push-Location $Root
try {
  & $Python @initArgs | Out-Host
} finally {
  Pop-Location
}
$TaskName = 'EmTroLy Fanpage Auto Reply'
$prefixStr = if ($PyInfo.Prefix.Count -gt 0) { ($PyInfo.Prefix -join ' ') + ' ' } else { '' }
$cliArgs = $prefixStr + '-X utf8 -m app.cli --app-root "' + $Root + '" run-loop'

$registeredTask = $false
try {
  $Action = New-ScheduledTaskAction -Execute $Python -Argument $cliArgs -WorkingDirectory $Root
  $Trigger = New-ScheduledTaskTrigger -AtLogOn
  $Settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Days 3650) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
  Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Description 'EmTroLy worker tự trả lời bình luận, inbox Fanpage & tổng hợp báo cáo' -Force -ErrorAction Stop | Out-Null
  $registeredTask = $true
  if ($Start) { Start-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue }
  Write-Output "Đã đăng ký Scheduled Task: $TaskName."
} catch {
  $startupDir = if ($env:EMTROLY_TEST_STARTUP_DIR) { $env:EMTROLY_TEST_STARTUP_DIR } else { [Environment]::GetFolderPath('Startup') }
  if ($startupDir -and (Test-Path -LiteralPath $startupDir -PathType Container)) {
    $vbsPath = Join-Path $startupDir 'EmTroLy Fanpage Auto Reply.vbs'
    $cleanPy = ($Python -replace '[\r\n]+', '').Trim()
    $cleanRoot = ($Root -replace '[\r\n]+', '').Trim()
    $cmdLine = '"' + $cleanPy.Replace('"', '""') + '" ' + $prefixStr + '-X utf8 -m app.cli --app-root "' + $cleanRoot.Replace('"', '""') + '" run-loop'
    $vbsLine3 = 'sh.CurrentDirectory = "' + $cleanRoot.Replace('"', '""') + '"'
    $vbsLine4 = 'sh.Run "' + $cmdLine.Replace('"', '""') + '", 0, False'
    $vbsContent = @(
      "' EmTroLy Fanpage Auto Reply Startup Worker",
      'Set sh = CreateObject("WScript.Shell")',
      $vbsLine3,
      $vbsLine4
    ) -join "`r`n"
    [IO.File]::WriteAllText($vbsPath, $vbsContent + "`r`n", [System.Text.Encoding]::Unicode)
    if ($Start) {
      Start-Process -FilePath 'wscript.exe' -ArgumentList @('//B', '//NoLogo', ('"' + $vbsPath + '"')) -WindowStyle Hidden -ErrorAction SilentlyContinue | Out-Null
    }
    Write-Output "Đã đăng ký khởi động cùng Windows (Startup): $vbsPath"
  }
}
