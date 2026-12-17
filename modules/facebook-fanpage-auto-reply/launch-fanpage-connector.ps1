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
  $candidates = @()
  if ($env:LOCALAPPDATA) {
    $depRoot = Join-Path $env:LOCALAPPDATA 'MemberInstaller\dependencies'
    $candidates += @(
      (Join-Path $depRoot 'python313\pythonw.exe'),
      (Join-Path $depRoot 'python312\pythonw.exe'),
      (Join-Path $depRoot 'python313\python.exe'),
      (Join-Path $depRoot 'python312\python.exe')
    )
    $candidates += @(Get-ChildItem (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python3*\pythonw.exe') -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -ExpandProperty FullName)
    $candidates += @(Get-ChildItem (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python3*\python.exe') -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -ExpandProperty FullName)
  }
  if ($env:ProgramFiles) {
    $candidates += @(Get-ChildItem (Join-Path $env:ProgramFiles 'Python3*\pythonw.exe') -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -ExpandProperty FullName)
    $candidates += @(Get-ChildItem (Join-Path $env:ProgramFiles 'Python3*\python.exe') -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -ExpandProperty FullName)
  }
  foreach ($name in @('pythonw.exe', 'python.exe', 'pythonw', 'python', 'python3')) {
    foreach ($cmd in @(Get-Command $name -All -CommandType Application -ErrorAction SilentlyContinue)) {
      if ($cmd.Source -and ($cmd.Source -notmatch 'WindowsApps\\python')) { $candidates += $cmd.Source }
    }
  }
  foreach ($candidate in @($candidates | Where-Object { $_ } | Select-Object -Unique)) {
    if (($candidate -notmatch 'WindowsApps\\python') -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
      return [pscustomobject]@{ Exe = $candidate; Prefix = @() }
    }
  }
  foreach ($launcher in @('pyw.exe', 'py.exe')) {
    $py = Get-Command $launcher -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($py -and $py.Source) { return [pscustomobject]@{ Exe = $py.Source; Prefix = @('-3') } }
  }
  return $null
}

if (-not (Test-Path -LiteralPath $connector -PathType Leaf)) {
  Add-Type -AssemblyName PresentationFramework -ErrorAction SilentlyContinue
  [System.Windows.MessageBox]::Show("Không tìm thấy wizard tại:`n$connector", 'Chăm Sóc Fanpage AI', 'OK', 'Error') | Out-Null
  exit 1
}

$pyInfo = Find-PythonExecutable
if (-not $pyInfo) {
  Add-Type -AssemblyName PresentationFramework -ErrorAction SilentlyContinue
  [System.Windows.MessageBox]::Show('Máy chưa có Python để mở wizard kết nối Fanpage.', 'Chăm Sóc Fanpage AI', 'OK', 'Warning') | Out-Null
  exit 1
}

$python = $pyInfo.Exe
$style = if ($python -like '*pythonw.exe' -or $python -like '*pyw.exe') { 'Normal' } else { 'Hidden' }
$arguments = @($pyInfo.Prefix) + @('-X', 'utf8', "`"$connector`"", '--app-root', "`"$AppRoot`"")
Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $moduleDir -WindowStyle $style | Out-Null
