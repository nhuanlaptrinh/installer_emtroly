[CmdletBinding()]
param(
  [string]$TelegramConfig = '',
  [string]$TelegramMode = 'separate_bot',
  [string]$BotToken = '',
  [string]$OwnerIds = '',
  [string]$GroupIds = '',
  [string]$ApiKey = '',
  [string]$McpUrl = '',
  [switch]$Update,
  [switch]$ConfigureOnly,
  [switch]$SyncEnvOnly
)

$ErrorActionPreference = 'Stop'
$scriptPath = Join-Path $PSScriptRoot 'install_beatapi_mcp.py'
if (-not (Test-Path -LiteralPath $scriptPath -PathType Leaf)) {
  throw "Không tìm thấy bộ cài Muse Video 2 (BeatAPI MCP): $scriptPath"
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
if (-not $python) { throw 'Không tìm thấy Python để cài Muse Video 2 (BeatAPI MCP).' }

$argsList = @('-X', 'utf8', $scriptPath)
if ($TelegramMode) { $argsList += "--telegram-mode=$TelegramMode" }
if ($BotToken) { $argsList += "--bot-token=$BotToken" }
if ($OwnerIds) { $argsList += "--owner-ids=$OwnerIds" }
if ($GroupIds) { $argsList += "--group-ids=$GroupIds" }
if ($TelegramConfig) { $argsList += "--telegram-config=$TelegramConfig" }
if ($ApiKey) { $argsList += "--api-key=$ApiKey" }
if ($McpUrl) { $argsList += "--mcp-url=$McpUrl" }
if ($Update) { $argsList += '--update' }
if ($ConfigureOnly) { $argsList += '--configure-only' }
if ($SyncEnvOnly) { $argsList += '--sync-env-only' }
& $python @argsList
exit $LASTEXITCODE
