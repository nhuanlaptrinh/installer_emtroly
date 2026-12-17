[CmdletBinding()]
param([switch]$Start)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path

function Find-FanpagePython {
  $depBase = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'MemberInstaller\dependencies' } else { '' }
  $cands = @(
    $(if ($depBase) { Join-Path $depBase 'python312\python.exe' } else { '' }),
    $(if ($depBase) { Join-Path $depBase 'python313\python.exe' } else { '' })
  )
  foreach ($c in $cands) {
    if ($c -and (Test-Path -LiteralPath $c -PathType Leaf)) { return $c }
  }
  $cmd = Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($cmd -and $cmd.Source -and ($cmd.Source -notlike '*\WindowsApps\*')) { return $cmd.Source }
  $py = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($py -and $py.Source) { return $py.Source }
  throw 'Không tìm thấy Python 3.10+.'
}

$Python = Find-FanpagePython
& $Python -X utf8 -m app.cli --app-root $Root init | Out-Host
$TaskName = 'EmTroLy Fanpage Auto Reply'
$cliArgs = '-X utf8 -m app.cli --app-root "' + $Root + '" run-loop'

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
    $cmdLine = '"' + $Python.Replace('"', '""') + '" -X utf8 -m app.cli --app-root "' + $Root.Replace('"', '""') + '" run-loop'
    $vbsContent = @(
      "' EmTroLy Fanpage Auto Reply Startup Worker",
      'Set sh = CreateObject("WScript.Shell")',
      'sh.CurrentDirectory = "' + $Root.Replace('"', '""') + '"',
      'sh.Run "' + $cmdLine.Replace('"', '""') + '", 0, False'
    ) -join "`r`n"
    [IO.File]::WriteAllText($vbsPath, $vbsContent + "`r`n", [System.Text.Encoding]::UTF8)
    Write-Output "Đã đăng ký khởi động cùng Windows (Startup): $vbsPath"
  }
}
