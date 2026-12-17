param(
  [Parameter(Mandatory=$true,Position=0)][string]$Command,
  [Parameter(ValueFromRemainingArguments=$true)][string[]]$RestArgs
)
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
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
$Python = ''
$Prefix = @()
foreach ($c in @($candidates | Where-Object { $_ } | Select-Object -Unique)) {
  if (($c -notlike '*\WindowsApps\*') -and (Test-Path -LiteralPath $c -PathType Leaf)) { $Python = $c; break }
}
if (-not $Python) {
  $Python = (Get-Command py.exe -ErrorAction Stop).Source
  $Prefix = @('-3')
}
$cliArgs = @($Prefix) + @('-X', 'utf8', (Join-Path $Root 'app\cli.py'), '--app-root', $Root, $Command) + @($RestArgs)
& $Python @cliArgs
exit $LASTEXITCODE
