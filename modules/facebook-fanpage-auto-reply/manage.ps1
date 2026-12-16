param(
  [Parameter(Mandatory=$true,Position=0)][string]$Command,
  [Parameter(ValueFromRemainingArguments=$true)][string[]]$RestArgs
)
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$depBase = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'MemberInstaller\dependencies' } else { '' }
$Python = ''
foreach ($c in @($(if ($depBase) { Join-Path $depBase 'python312\python.exe' } else { '' }), $(if ($depBase) { Join-Path $depBase 'python313\python.exe' } else { '' }))) {
  if ($c -and (Test-Path -LiteralPath $c -PathType Leaf)) { $Python = $c; break }
}
if (-not $Python) {
  $cmd = Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($cmd -and $cmd.Source -and ($cmd.Source -notlike '*\WindowsApps\*')) { $Python = $cmd.Source }
}
if (-not $Python) { $Python = (Get-Command py.exe -ErrorAction Stop).Source }
& $Python -X utf8 (Join-Path $Root 'app\cli.py') --app-root $Root $Command @RestArgs
exit $LASTEXITCODE
