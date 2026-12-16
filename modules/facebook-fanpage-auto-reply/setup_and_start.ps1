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
& $Python -X utf8 (Join-Path $Root 'app\cli.py') --app-root $Root init | Out-Host
$TaskName = 'EmTroLy Fanpage Auto Reply'
$cliArgs = '"' + (Join-Path $Root 'app\cli.py') + '" --app-root "' + $Root + '" run-loop'
$Action = New-ScheduledTaskAction -Execute $Python -Argument $cliArgs -WorkingDirectory $Root
$Trigger = New-ScheduledTaskTrigger -AtLogOn
$Settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Days 3650) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Description 'EmTroLy worker tự trả lời bình luận, inbox Fanpage & tổng hợp báo cáo' -Force | Out-Null
if ($Start) { Start-ScheduledTask -TaskName $TaskName }
Write-Output "Đã đăng ký Scheduled Task: $TaskName (mặc định PAUSED=true)."
