param([string]$Target='', [string]$TelegramConfig='', [string]$TelegramMode='', [string]$BotToken='', [string]$OwnerIds='', [string]$GroupIds='')
$ErrorActionPreference = 'Stop'
$script = Join-Path $PSScriptRoot 'install_blender_video.py'
$pyArgs=@($script)
foreach($pair in @(@('--target',$Target),@('--telegram-config',$TelegramConfig),@('--telegram-mode',$TelegramMode),@('--bot-token',$BotToken),@('--owner-ids',$OwnerIds),@('--group-ids',$GroupIds))) { if($pair[1]){$pyArgs+=$pair} }
& python @pyArgs
if ($LASTEXITCODE -ne 0) { throw "Blender Video installation failed ($LASTEXITCODE)" }
