[CmdletBinding()]
param(
  [switch]$Update,
  [switch]$OpenOnly,
  [switch]$NoOpen
)
$ErrorActionPreference = 'Stop'

function Resolve-EmTroLySharedPython {
  $candidates = @()
  if ($env:LOCALAPPDATA) {
    $depBase = Join-Path $env:LOCALAPPDATA 'MemberInstaller\dependencies'
    $candidates += (Join-Path $depBase 'python312\python.exe')
    $candidates += (Join-Path $depBase 'python313\python.exe')
    $candidates += @(Get-ChildItem (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python3*\python.exe') -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -ExpandProperty FullName)
  }
  if ($env:ProgramFiles) {
    $candidates += @(Get-ChildItem (Join-Path $env:ProgramFiles 'Python3*\python.exe') -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -ExpandProperty FullName)
  }
  foreach ($cmd in @(Get-Command python.exe -All -CommandType Application -ErrorAction SilentlyContinue)) {
    if ($cmd.Source -and $cmd.Source -notlike '*\WindowsApps\*') { $candidates += $cmd.Source }
  }
  foreach ($exe in @($candidates | Where-Object { $_ } | Select-Object -Unique)) {
    if ($exe -notlike '*\WindowsApps\*' -and (Test-Path -LiteralPath $exe -PathType Leaf)) {
      $prev = $ErrorActionPreference
      try {
        $ErrorActionPreference = 'Continue'
        & $exe -c 'import sqlite3,sys; sys.exit(0 if sys.version_info >= (3,10) else 1)' *> $null
        if ($LASTEXITCODE -eq 0) { return $exe }
      } catch { } finally {
        $ErrorActionPreference = $prev
      }
    }
  }
  $pyLauncher = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue
  if ($pyLauncher -and $pyLauncher.Source) { return $pyLauncher.Source }
  throw 'Không tìm thấy môi trường Python 3.10+ trên máy. Hãy cài đặt Em Trợ Lý trước.'
}

$pyExe = Resolve-EmTroLySharedPython
$scriptPath = Join-Path $PSScriptRoot 'install_fanpage_auto_reply.py'
$pyArgs = @()
if ([IO.Path]::GetFileName($pyExe) -ieq 'py.exe') { $pyArgs += '-3' }
$pyArgs += @('-X', 'utf8', $scriptPath)
if ($NoOpen) { $pyArgs += '--no-open' } else { $pyArgs += '--open' }
if ($Update) { $pyArgs += '--update' }
if ($OpenOnly) { $pyArgs += '--open-only' }

$prevEap = $ErrorActionPreference
try {
  $ErrorActionPreference = 'Continue'
  & $pyExe @pyArgs
  $exitCode = $LASTEXITCODE
} finally {
  $ErrorActionPreference = $prevEap
}
exit $exitCode
