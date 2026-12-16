param(
  [string]$AppRoot = ''
)
$ErrorActionPreference = 'Stop'

$moduleDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$connector = Join-Path $moduleDir 'installer\connect_fanpage.py'
if (-not $AppRoot) {
  if ($env:LOCALAPPDATA) {
    $AppRoot = Join-Path $env:LOCALAPPDATA 'EmTroLy\Apps\fanpage-auto-reply'
  } else {
    $AppRoot = Join-Path (Join-Path $HOME '.local\share\installer_emtroly\apps') 'fanpage-auto-reply'
  }
}

function Find-PythonExecutable {
  $depRoot = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'MemberInstaller\dependencies' } else { '' }
  $candidates = @(
    $(if ($depRoot) { Join-Path $depRoot 'python312\pythonw.exe' } else { '' }),
    $(if ($depRoot) { Join-Path $depRoot 'python313\pythonw.exe' } else { '' }),
    "$env:LOCALAPPDATA\Programs\Python\Python312\pythonw.exe",
    "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
  )
  foreach ($candidate in $candidates) {
    if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) { return $candidate }
  }
  foreach ($name in @('pythonw', 'python', 'python3')) {
    $cmd = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmd -and $cmd.Source -and ($cmd.Source -notmatch 'WindowsApps\\python')) { return $cmd.Source }
  }
  return ''
}

if (-not (Test-Path -LiteralPath $connector -PathType Leaf)) {
  Add-Type -AssemblyName PresentationFramework -ErrorAction SilentlyContinue
  [System.Windows.MessageBox]::Show("Không tìm thấy wizard tại:`n$connector", 'Chăm Sóc Fanpage AI', 'OK', 'Error') | Out-Null
  exit 1
}

$python = Find-PythonExecutable
if (-not $python) {
  Add-Type -AssemblyName PresentationFramework -ErrorAction SilentlyContinue
  [System.Windows.MessageBox]::Show('Máy chưa có Python để mở wizard kết nối Fanpage.', 'Chăm Sóc Fanpage AI', 'OK', 'Warning') | Out-Null
  exit 1
}

$style = if ($python -like '*pythonw.exe') { 'Normal' } else { 'Hidden' }
$arguments = @('-X', 'utf8', "`"$connector`"", '--app-root', "`"$AppRoot`"")
Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $moduleDir -WindowStyle $style | Out-Null
