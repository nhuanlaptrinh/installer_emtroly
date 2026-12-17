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
  $candidates = @()
  if ($env:LOCALAPPDATA) {
    $depRoot = Join-Path $env:LOCALAPPDATA 'MemberInstaller\dependencies'
    $candidates += (Join-Path $depRoot 'python313\python.exe')
    $candidates += (Join-Path $depRoot 'python312\python.exe')
    $candidates += @(Get-ChildItem (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python3*\python.exe') -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -ExpandProperty FullName)
  }
  if ($env:ProgramFiles) {
    $candidates += @(Get-ChildItem (Join-Path $env:ProgramFiles 'Python3*\python.exe') -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -ExpandProperty FullName)
  }
  foreach ($cmd in @(Get-Command python.exe -All -CommandType Application -ErrorAction SilentlyContinue)) {
    if ($cmd.Source -and ($cmd.Source -notmatch 'WindowsApps\\python')) { $candidates += $cmd.Source }
  }
  foreach ($candidate in @($candidates | Where-Object { $_ } | Select-Object -Unique)) {
    if (($candidate -notmatch 'WindowsApps\\python') -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
      return [pscustomobject]@{ Exe = $candidate; Prefix = '' }
    }
  }
  $py = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($py -and $py.Source) {
    return [pscustomobject]@{ Exe = $py.Source; Prefix = '-3 ' }
  }
  return $null
}

$dashUrl = "http://127.0.0.1:$Port"
if (-not (Test-DashboardReady $dashUrl)) {
  $pyInfo = Find-PythonExecutable
  if (-not $pyInfo) {
    Add-Type -AssemblyName PresentationFramework -ErrorAction SilentlyContinue
    [System.Windows.MessageBox]::Show('Máy chưa có Python 3.10+ để mở Bảng điều khiển Fanpage AI.', 'Chăm Sóc Fanpage AI', 'OK', 'Warning') | Out-Null
    exit 1
  }
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = $pyInfo.Exe
  $psi.Arguments = "$($pyInfo.Prefix)-X utf8 `"$cliPath`" --app-root `"$AppRoot`" dashboard --port $Port"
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
