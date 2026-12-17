[CmdletBinding()]
param(
  [string]$TelegramConfig = '',
  [string]$TelegramMode = 'separate_bot',
  [string]$BotToken = '',
  [string]$OwnerIds = '',
  [string]$GroupIds = '',
  [switch]$Update,
  [switch]$ConfigureOnly
)

$ErrorActionPreference = 'Stop'
$scriptPath = Join-Path $PSScriptRoot 'install_higgsfield_mcp.py'
if (-not (Test-Path -LiteralPath $scriptPath -PathType Leaf)) {
  throw "Không tìm thấy bộ cài Higgsfield MCP: $scriptPath"
}

$python = $null
foreach ($candidate in @(
  $(if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'MemberInstaller\dependencies\python313\python.exe' } else { '' }),
  $(if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'MemberInstaller\dependencies\python312\python.exe' } else { '' }),
  $(Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source),
  $(Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source)
)) {
  if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf) -and $candidate -notlike '*\WindowsApps\*') {
    $python = [string]$candidate
    break
  }
}
if (-not $python) { throw 'Không tìm thấy Python để cài Higgsfield MCP.' }

$argsList = @('-X', 'utf8', $scriptPath)
if ($TelegramMode) { $argsList += "--telegram-mode=$TelegramMode" }
if ($BotToken) { $argsList += "--bot-token=$BotToken" }
if ($OwnerIds) { $argsList += "--owner-ids=$OwnerIds" }
if ($GroupIds) { $argsList += "--group-ids=$GroupIds" }
if ($TelegramConfig) { $argsList += "--telegram-config=$TelegramConfig" }
if ($Update) { $argsList += '--update' }
if ($ConfigureOnly) { $argsList += '--configure-only' }
& $python @argsList
exit $LASTEXITCODE
