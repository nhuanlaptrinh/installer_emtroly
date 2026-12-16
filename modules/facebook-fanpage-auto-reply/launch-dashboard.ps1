param(
  [string]$AppRoot = '',
  [int]$Port = 8825
)
$ErrorActionPreference = 'Stop'

$moduleDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $AppRoot) {
  if ($env:LOCALAPPDATA) {
    $AppRoot = Join-Path $env:LOCALAPPDATA 'EmTroLy\Apps\fanpage-auto-reply'
  } else {
    $AppRoot = Join-Path (Join-Path $HOME '.local\share\installer_emtroly\apps') 'fanpage-auto-reply'
  }
}

$cliPath = Join-Path $AppRoot 'app\cli.py'
if (-not (Test-Path -LiteralPath $cliPath -PathType Leaf)) {
  $cliPath = Join-Path $moduleDir 'app\cli.py'
}
$workDir = Split-Path -Parent (Split-Path -Parent $cliPath)

function Test-DashboardReady([string]$Url) {
  try {
    $resp = Invoke-WebRequest -UseBasicParsing -Uri "$Url/api/status" -TimeoutSec 2
    return ($resp.StatusCode -eq 200)
  } catch {
    return $false
  }
}

function Find-PythonExecutable {
  $depRoot = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'MemberInstaller\dependencies' } else { '' }
  $candidates = @(
    $(if ($depRoot) { Join-Path $depRoot 'python312\python.exe' } else { '' }),
    $(if ($depRoot) { Join-Path $depRoot 'python313\python.exe' } else { '' }),
    "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
  )
  foreach ($candidate in $candidates) {
    if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) { return $candidate }
  }
  $cmd = Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($cmd -and $cmd.Source -and ($cmd.Source -notmatch 'WindowsApps\\python')) { return $cmd.Source }
  return ''
}

$dashUrl = "http://127.0.0.1:$Port"
if (-not (Test-DashboardReady $dashUrl)) {
  $python = Find-PythonExecutable
  if (-not $python) {
    Add-Type -AssemblyName PresentationFramework -ErrorAction SilentlyContinue
    [System.Windows.MessageBox]::Show('Máy chưa có Python 3.10+ để mở Bảng điều khiển Fanpage AI.', 'Chăm Sóc Fanpage AI', 'OK', 'Warning') | Out-Null
    exit 1
  }
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = $python
  $psi.Arguments = "-X utf8 `"$cliPath`" --app-root `"$AppRoot`" dashboard --port $Port"
  $psi.WorkingDirectory = $workDir
  $psi.UseShellExecute = $false
  $psi.CreateNoWindow = $true
  [void][System.Diagnostics.Process]::Start($psi)

  for ($i = 0; $i -lt 15; $i++) {
    Start-Sleep -Milliseconds 300
    if (Test-DashboardReady $dashUrl) { break }
  }
}

Start-Process -FilePath $dashUrl | Out-Null
