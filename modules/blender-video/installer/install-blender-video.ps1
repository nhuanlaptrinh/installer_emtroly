[CmdletBinding()]
param(
  [switch]$Update,
  [switch]$OpenOnly,
  [switch]$ConfigureOnly,
  [switch]$NoOpen,
  [string]$Target = '',
  [string]$TelegramConfig = '',
  [string]$TelegramMode = '',
  [string]$BotToken = '',
  [string]$OwnerIds = '',
  [string]$GroupIds = ''
)
$ErrorActionPreference = 'Stop'

function Resolve-EmTroLyPythonForBlenderVideo {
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
        & $exe -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)' *> $null
        if ($LASTEXITCODE -eq 0) { return [pscustomobject]@{ Exe = $exe; Prefix = @() } }
      } catch { } finally {
        $ErrorActionPreference = $prev
      }
    }
  }
  $pyLauncher = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue
  if ($pyLauncher -and $pyLauncher.Source) {
    return [pscustomobject]@{ Exe = $pyLauncher.Source; Prefix = @('-3') }
  }
  throw 'Không tìm thấy Python 3.10+ để cài đặt Blender Video.'
}

$pyInfo = Resolve-EmTroLyPythonForBlenderVideo
$script = Join-Path $PSScriptRoot 'install_blender_video.py'
$pyArgs = @($pyInfo.Prefix) + @('-X', 'utf8', $script)
if ($Update) { $pyArgs += '--update' }
if ($OpenOnly) { $pyArgs += '--open-only' }
if ($ConfigureOnly) { $pyArgs += '--configure-only' }
if ($NoOpen) { $pyArgs += '--no-open' }
foreach ($pair in @(
  @('--target', $Target),
  @('--telegram-config', $TelegramConfig),
  @('--telegram-mode', $TelegramMode),
  @('--bot-token', $BotToken),
  @('--owner-ids', $OwnerIds),
  @('--group-ids', $GroupIds)
)) {
  if ($pair[1]) { $pyArgs += $pair }
}
& $pyInfo.Exe @pyArgs
if ($LASTEXITCODE -ne 0) { throw "Blender Video installation failed ($LASTEXITCODE)" }
