# Smart Helpers cho giao diện Em Trợ Lý (Windows 11 WPF):
# - Đọc phiên bản ứng dụng từ MANIFEST.txt
# - Tự động lấy Telegram Owner ID & Group ID từ Bot Token (getUpdates)
# - Kiểm tra nhanh kết nối Telegram Bot + Provider API Key trước khi cài
# - Kiểm tra điều kiện hệ thống (Pre-flight: Windows x64, ổ cứng >= 2GB, kết nối mạng)
# - Trạng thái Dashboard thực (Gateway port, Telegram, Zalo, Codex/Antigravity)
# - Xuất báo cáo hỗ trợ kỹ thuật (đã tự động ẩn sạch Token & API Key)
# - Tạo lối tắt ứng dụng Quản lý "Em Tro Ly - Anh Lap Trinh" trên Desktop & Start Menu

function Write-EmTroLySharedStatusFile {
  param(
    [string]$Path = '',
    [string]$Text = '',
    [int]$MaxAttempts = 12,
    [int]$RetryDelayMs = 25
  )
  if ([string]::IsNullOrWhiteSpace($Path)) { return $false }
  $bytes = [System.Text.Encoding]::UTF8.GetBytes([string]$Text)
  for ($attempt = 1; $attempt -le $MaxAttempts; $attempt++) {
    $fs = $null
    try {
      $parent = Split-Path -Parent $Path
      if ($parent -and -not (Test-Path -LiteralPath $parent -PathType Container)) {
        [void][IO.Directory]::CreateDirectory($parent)
      }
      $share = [System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete
      $fs = New-Object System.IO.FileStream($Path, [System.IO.FileMode]::OpenOrCreate, [System.IO.FileAccess]::Write, $share)
      $fs.SetLength(0)
      if ($bytes.Length -gt 0) {
        $fs.Write($bytes, 0, $bytes.Length)
      }
      $fs.Flush()
      return $true
    } catch {
      if ($attempt -lt $MaxAttempts) {
        Start-Sleep -Milliseconds $RetryDelayMs
      }
    } finally {
      if ($null -ne $fs) {
        try { $fs.Dispose() } catch { }
      }
    }
  }
  return $false
}

function Read-EmTroLySharedUtf8File {
  param(
    [string]$Path = '',
    [int]$MaxAttempts = 5,
    [int]$RetryDelayMs = 20
  )
  if ([string]::IsNullOrWhiteSpace($Path) -or -not (Test-Path -LiteralPath $Path -PathType Leaf)) {
    return ''
  }
  for ($attempt = 1; $attempt -le $MaxAttempts; $attempt++) {
    $fs = $null
    $sr = $null
    try {
      $share = [System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete
      $fs = New-Object System.IO.FileStream($Path, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, $share)
      $sr = New-Object System.IO.StreamReader($fs, [System.Text.Encoding]::UTF8, $true)
      return $sr.ReadToEnd()
    } catch {
      if ($attempt -lt $MaxAttempts) {
        Start-Sleep -Milliseconds $RetryDelayMs
      }
    } finally {
      if ($null -ne $sr) {
        try { $sr.Dispose() } catch { }
      } elseif ($null -ne $fs) {
        try { $fs.Dispose() } catch { }
      }
    }
  }
  return ''
}

function Get-EmTroLyAssumedInstalledFilePath {
  if (-not $env:LOCALAPPDATA) { return '' }
  return (Join-Path $env:LOCALAPPDATA 'AnhLapTrinh\EmTroLy\assumed-installed.json')
}

function Get-EmTroLyAssumedInstalledInfo {
  $marker = Get-EmTroLyAssumedInstalledFilePath
  if ([string]::IsNullOrWhiteSpace($marker) -or -not (Test-Path -LiteralPath $marker -PathType Leaf)) {
    return $null
  }
  try {
    $raw = Read-EmTroLySharedUtf8File -Path $marker
    if (-not [string]::IsNullOrWhiteSpace($raw)) {
      return ($raw | ConvertFrom-Json)
    }
  } catch { }
  return [pscustomobject]@{ enabled = $true; customRoot = '' }
}

function Test-EmTroLyAssumedInstalled {
  $marker = Get-EmTroLyAssumedInstalledFilePath
  return (-not [string]::IsNullOrWhiteSpace($marker) -and (Test-Path -LiteralPath $marker -PathType Leaf))
}

function Set-EmTroLyAssumedInstalled {
  param([string]$CustomRoot = '')
  $marker = Get-EmTroLyAssumedInstalledFilePath
  if ([string]::IsNullOrWhiteSpace($marker)) { return $false }
  try {
    $dir = Split-Path -Parent $marker
    if ($dir -and -not (Test-Path -LiteralPath $dir -PathType Container)) {
      [void][IO.Directory]::CreateDirectory($dir)
    }
    $payload = ([ordered]@{
      enabled    = $true
      markedAt   = [DateTimeOffset]::UtcNow.ToString('o')
      customRoot = if ($CustomRoot) { $CustomRoot.Trim() } else { '' }
    } | ConvertTo-Json -Compress) + "`n"
    [IO.File]::WriteAllText($marker, $payload, (New-Object System.Text.UTF8Encoding($false)))
    if (Get-Command -Name 'Set-EmTroLyPrivateFileAcl' -ErrorAction Ignore) {
      Set-EmTroLyPrivateFileAcl $marker
    }
    return $true
  } catch {
    return $false
  }
}

function Clear-EmTroLyAssumedInstalled {
  $marker = Get-EmTroLyAssumedInstalledFilePath
  if ($marker -and (Test-Path -LiteralPath $marker -PathType Leaf)) {
    Remove-Item -LiteralPath $marker -Force -ErrorAction SilentlyContinue
  }
}

function Resolve-EmTroLyExistingOpenClawRoot {
  param([string]$PreferredCustomRoot = '')
  $candidates = New-Object System.Collections.Generic.List[string]
  if (-not [string]::IsNullOrWhiteSpace($PreferredCustomRoot)) {
    [void]$candidates.Add($PreferredCustomRoot.Trim())
  }
  $assumedObj = Get-EmTroLyAssumedInstalledInfo
  if ($assumedObj -and $assumedObj.PSObject.Properties['customRoot'] -and -not [string]::IsNullOrWhiteSpace([string]$assumedObj.customRoot)) {
    [void]$candidates.Add(([string]$assumedObj.customRoot).Trim())
  }
  if (-not [string]::IsNullOrWhiteSpace($env:OPENCLAW_STATE_DIR)) {
    [void]$candidates.Add($env:OPENCLAW_STATE_DIR.Trim())
  }
  $uHome = if ($env:EMTROLY_TEST_USERPROFILE) { $env:EMTROLY_TEST_USERPROFILE } elseif ($env:USERPROFILE) { $env:USERPROFILE } else { '' }
  if ($uHome) {
    [void]$candidates.Add((Join-Path $uHome 'openclaw'))
    [void]$candidates.Add((Join-Path $uHome '.openclaw-member-emtroly'))
    foreach ($mDir in @(Get-ChildItem -Path $uHome -Directory -Filter '.openclaw-member-*' -Force -ErrorAction SilentlyContinue | Sort-Object LastWriteTimeUtc -Descending)) {
      [void]$candidates.Add($mDir.FullName)
    }
    [void]$candidates.Add((Join-Path $uHome '.openclaw'))
  }
  $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
  foreach ($cand in $candidates) {
    if ([string]::IsNullOrWhiteSpace($cand)) { continue }
    $clean = $cand.Trim().TrimEnd('\')
    if (-not $seen.Add($clean)) { continue }
    $cfgFile = Join-Path $clean 'openclaw.json'
    $instMarker = Join-Path $clean '.emtroly-installing.json'
    if ((Test-Path -LiteralPath $cfgFile -PathType Leaf) -and -not (Test-Path -LiteralPath $instMarker -PathType Leaf)) {
      return $clean
    }
  }
  return ''
}

if (-not (Get-Command -Name 'Get-EmTroLyInstalledState' -ErrorAction Ignore)) {
  function Get-EmTroLyInstalledState {
    $defaultRoot = if ($env:USERPROFILE) { Join-Path $env:USERPROFILE 'openclaw' } else { '' }
    $defaultCfg = if ($defaultRoot) { Join-Path $defaultRoot 'openclaw.json' } else { '' }
    $installingMarker = if ($defaultRoot) { Join-Path $defaultRoot '.emtroly-installing.json' } else { '' }
    $hasInstallingMarker = ($installingMarker -and (Test-Path -LiteralPath $installingMarker -PathType Leaf))
    $hasNativeConfig = ($defaultCfg -and (Test-Path -LiteralPath $defaultCfg -PathType Leaf) -and (-not $hasInstallingMarker))
    $assumed = [bool](Test-EmTroLyAssumedInstalled)

    $codexInfo = if (Get-Command -Name 'Find-EmTroLyCodexCli' -ErrorAction Ignore) {
      Find-EmTroLyCodexCli
    } else {
      [pscustomobject]@{ Available = $false; Executable = ''; CodexHome = ''; Source = 'none'; Label = '' }
    }

    $root = $defaultRoot
    $configPath = $defaultCfg
    $hasLocalConfig = $hasNativeConfig
    if (-not $hasNativeConfig -and $assumed) {
      $detectedRoot = Resolve-EmTroLyExistingOpenClawRoot
      if (-not [string]::IsNullOrWhiteSpace($detectedRoot)) {
        $root = $detectedRoot
        $configPath = Join-Path $detectedRoot 'openclaw.json'
        $hasLocalConfig = $true
      }
    }

    if (-not $hasLocalConfig -and -not $assumed) {
      return [pscustomobject]@{
        OpenClawInstalled = $false
        AssumedInstalled  = $false
        HasNativeConfig   = $false
        HasLocalConfig    = $false
        Root              = $defaultRoot
        AccountName       = 'emtroly'
        AssistantName     = 'Em Trợ Lý'
        BaseUrl           = 'https://codex.anhlaptrinh.vn/v1'
        Model             = 'gpt-6.2-sol'
        OwnerIds          = ''
        GroupId           = ''
        GatewayPort       = '0'
        Audience          = ''
        Addressing        = ''
        Style             = ''
        HasTelegramToken  = $false
        HasProviderSecret = (-not [string]::IsNullOrWhiteSpace($codexInfo.CodexHome))
        ZaloInstalled     = $false
        CodexInstalled    = [bool]$codexInfo.Available
      }
    }

    if (-not $hasLocalConfig -and $assumed) {
      return [pscustomobject]@{
        OpenClawInstalled = $true
        AssumedInstalled  = $true
        HasNativeConfig   = $false
        HasLocalConfig    = $false
        Root              = $defaultRoot
        AccountName       = 'emtroly'
        AssistantName     = 'Em Trợ Lý'
        BaseUrl           = 'https://codex.anhlaptrinh.vn/v1'
        Model             = 'gpt-6.2-sol'
        OwnerIds          = ''
        GroupId           = ''
        GatewayPort       = '18789'
        Audience          = ''
        Addressing        = ''
        Style             = ''
        HasTelegramToken  = $false
        HasProviderSecret = $true
        ZaloInstalled     = $false
        CodexInstalled    = [bool]$codexInfo.Available
      }
    }

    $assistantName = 'Em Trợ Lý'
    $baseUrl = 'https://codex.anhlaptrinh.vn/v1'
    $model = 'gpt-6.2-sol'
    $ownerIds = ''
    $groupId = ''
    $gatewayPort = '0'
    $accountName = 'emtroly'
    $inlineHasToken = $false
    $inlineZaloEnabled = $false
    try {
      $cfg = (Read-EmTroLySharedUtf8File -Path $configPath) | ConvertFrom-Json
      if ($cfg.agents -and $cfg.agents.entries -and $cfg.agents.entries.main -and $cfg.agents.entries.main.name) {
        $assistantName = [string]$cfg.agents.entries.main.name
      }
      if ($cfg.models -and $cfg.models.providers -and $cfg.models.providers.customer) {
        if ($cfg.models.providers.customer.baseUrl) {
          $baseUrl = ([string]$cfg.models.providers.customer.baseUrl).TrimEnd('/')
        }
        if ($cfg.models.providers.customer.models -and @($cfg.models.providers.customer.models).Count -gt 0) {
          $mId = [string]@($cfg.models.providers.customer.models)[0].id
          if ($mId) { $model = $mId }
        }
      }
      if ($cfg.agents -and $cfg.agents.defaults -and $cfg.agents.defaults.model -and $cfg.agents.defaults.model.primary) {
        $primary = [string]$cfg.agents.defaults.model.primary
        if ($primary -match '^[^/]+/(.+)$') { $model = $Matches[1] }
      }
      if ($cfg.gateway -and $cfg.gateway.port) { $gatewayPort = [string]$cfg.gateway.port }
      if (($cfg.plugins -and $cfg.plugins.entries -and $cfg.plugins.entries.zalouser -and $cfg.plugins.entries.zalouser.enabled -eq $true) -or
          ($cfg.channels -and $cfg.channels.zalouser -and $cfg.channels.zalouser.enabled -eq $true)) {
        $inlineZaloEnabled = $true
      }
      if ($cfg.channels -and $cfg.channels.telegram) {
        if ($cfg.channels.telegram.botToken -and ([string]$cfg.channels.telegram.botToken).Trim().Length -gt 10) {
          $inlineHasToken = $true
        }
        if ($cfg.channels.telegram.defaultAccount) {
          $accountName = [string]$cfg.channels.telegram.defaultAccount
        } elseif ($cfg.channels.telegram.accounts) {
          $accProps = @($cfg.channels.telegram.accounts.PSObject.Properties | Select-Object -First 1)
          if ($accProps.Count -gt 0) { $accountName = [string]$accProps[0].Name }
        }
        if ($cfg.channels.telegram.accounts -and $cfg.channels.telegram.accounts.$accountName) {
          $account = $cfg.channels.telegram.accounts.$accountName
          if ($account.botToken -and ([string]$account.botToken).Trim().Length -gt 10) {
            $inlineHasToken = $true
          }
          $detectedGroups = New-Object System.Collections.Generic.List[string]
          if ($account.groups) {
            foreach ($grpProp in @($account.groups.PSObject.Properties | Where-Object { $_.Name -match '^-[1-9][0-9]*$' })) {
              $gid = [string]$grpProp.Name
              if (-not $detectedGroups.Contains($gid)) { [void]$detectedGroups.Add($gid) }
            }
          }
          if ($detectedGroups.Count -eq 0 -and $account.groupAllowFrom) {
            foreach ($gItem in @($account.groupAllowFrom | Where-Object { [string]$_ -match '^-[1-9][0-9]*$' })) {
              $gid = ([string]$gItem).Trim()
              if (-not $detectedGroups.Contains($gid)) { [void]$detectedGroups.Add($gid) }
            }
          }
          if ($detectedGroups.Count -gt 0) { $groupId = ($detectedGroups -join ',') }
        }
      }
      $ownersList = @()
      if ($cfg.commands -and $cfg.commands.ownerAllowFrom) {
        foreach ($item in @($cfg.commands.ownerAllowFrom)) {
          $txt = [string]$item
          if ($txt -match '^telegram:([1-9][0-9]*)$' -and $Matches[1] -notin $ownersList) { $ownersList += $Matches[1] }
        }
      }
      if ($ownersList.Count -eq 0 -and $cfg.channels -and $cfg.channels.telegram -and $cfg.channels.telegram.allowFrom) {
        foreach ($item in @($cfg.channels.telegram.allowFrom)) {
          $txt = ([string]$item).Trim()
          if ($txt -match '^[1-9][0-9]*$' -and $txt -notin $ownersList) { $ownersList += $txt }
        }
      }
      $ownerIds = ($ownersList -join ',')
    } catch { }
    if (($gatewayPort -eq '0' -or [string]::IsNullOrWhiteSpace($gatewayPort)) -and $root) {
      $instFile = Join-Path $root 'installer-instance.json'
      if (Test-Path -LiteralPath $instFile -PathType Leaf) {
        try {
          $instJsonObj = (Read-EmTroLySharedUtf8File -Path $instFile) | ConvertFrom-Json
          if ($instJsonObj -and $instJsonObj.port) { $gatewayPort = [string]$instJsonObj.port }
        } catch { }
      }
      if (($gatewayPort -eq '0' -or [string]::IsNullOrWhiteSpace($gatewayPort)) -and -not $hasNativeConfig) {
        $gatewayPort = '18789'
      }
    }
    $tokenFile = Join-Path $root 'telegram.token'
    $secretFile = Join-Path $root 'member-provider.secret'
    $hasToken = ((Test-Path -LiteralPath $tokenFile -PathType Leaf) -and ((Get-Item -LiteralPath $tokenFile).Length -gt 5)) -or $inlineHasToken
    $hasSecret = ((Test-Path -LiteralPath $secretFile -PathType Leaf) -and ((Get-Item -LiteralPath $secretFile).Length -gt 3)) -or
      (-not [string]::IsNullOrWhiteSpace($codexInfo.CodexHome)) -or $assumed
    $zaloCredPath = Join-Path $root 'credentials\zalouser'
    $hasZaloCreds = (Test-Path -LiteralPath $zaloCredPath -PathType Container) -and @(Get-ChildItem -LiteralPath $zaloCredPath -Recurse -File -ErrorAction SilentlyContinue).Count -gt 0
    $hasZalo = (Test-Path -LiteralPath (Join-Path $root 'workspace\skills\telegram-zalo-owner-login\SKILL.md') -PathType Leaf) -or $inlineZaloEnabled -or $hasZaloCreds
    return [pscustomobject]@{
      OpenClawInstalled = $true
      AssumedInstalled  = [bool]$assumed
      HasNativeConfig   = [bool]$hasNativeConfig
      HasLocalConfig    = $true
      Root              = $root
      AccountName       = $accountName
      AssistantName     = $assistantName
      BaseUrl           = $baseUrl
      Model             = $model
      OwnerIds          = $ownerIds
      GroupId           = $groupId
      GatewayPort       = $gatewayPort
      Audience          = ''
      Addressing        = ''
      Style             = ''
      HasTelegramToken  = [bool]$hasToken
      HasProviderSecret = [bool]$hasSecret
      ZaloInstalled     = [bool]$hasZalo
      CodexInstalled    = [bool]$codexInfo.Available
    }
  }
}

function Get-EmTroLyAppVersion {
  param([string]$PayloadRoot = '')
  $installerVer = '2026.12.20.1'
  $openClawVer = '2026.12.12'
  if ($PayloadRoot) {
    $manifestPath = Join-Path $PayloadRoot 'MANIFEST.txt'
    if (Test-Path -LiteralPath $manifestPath -PathType Leaf) {
      try {
        foreach ($line in [IO.File]::ReadAllLines($manifestPath, [System.Text.Encoding]::UTF8)) {
          if ($line -match '^installer_version=(.+)$') { $installerVer = $Matches[1].Trim() }
          elseif ($line -match '^openclaw=(.+)$') { $openClawVer = $Matches[1].Trim() }
        }
      } catch { }
    }
  }
  return [pscustomobject]@{
    InstallerVersion = $installerVer
    OpenClawVersion  = $openClawVer
    Display          = "v$installerVer · OpenClaw $openClawVer"
  }
}

function Get-SafeProp($Obj, [string]$Name) {
  if ($null -eq $Obj) { return $null }
  if ($Obj -is [System.Collections.IDictionary]) {
    if ($Obj.Contains($Name)) { return $Obj[$Name] }
    return $null
  }
  $p = $Obj.PSObject.Properties[$Name]
  if ($p) { return $p.Value }
  return $null
}

function Remove-EmTroLyInvisibleChars([string]$Value) {
  if ($null -eq $Value) { return '' }
  return ([regex]::Replace($Value, '[\u200B\u200C\u200D\u200E\u200F\u202A-\u202E\u2060\u2066-\u2069\uFEFF\u00A0]', '')).Trim()
}

function Normalize-EmTroLyTelegramToken([string]$RawToken) {
  $clean = Remove-EmTroLyInvisibleChars $RawToken
  $clean = [regex]::Replace($clean, '\s+', '')
  if ($clean -match '(?i)(?:^|/)bot([0-9]{5,}:[A-Za-z0-9_-]{20,})(?:[/?#]|$)') {
    return $Matches[1]
  }
  if ($clean -match '^(?i)bot([0-9]{5,}:[A-Za-z0-9_-]{20,})$') {
    return $Matches[1]
  }
  return $clean
}

function Normalize-EmTroLyApiKey([string]$RawApiKey) {
  $clean = Remove-EmTroLyInvisibleChars $RawApiKey
  $clean = [regex]::Replace($clean, '^[''"“”‘’\s]+|[''"“”‘’\s]+$', '')
  $clean = [regex]::Replace($clean, '(?i)^(?:authorization\s*:\s*)?bearer\s+', '')
  $clean = [regex]::Replace($clean, '[''"“”‘’\s\p{Cc}\p{Cf}]+', '')
  return $clean.Trim()
}

function Normalize-EmTroLyCustomerInputs {
  param([Parameter(Mandatory=$true)]$Inputs)
  $tok = Normalize-EmTroLyTelegramToken ([string](Get-SafeProp $Inputs 'telegram_token'))
  $apiKey = Normalize-EmTroLyApiKey ([string](Get-SafeProp $Inputs 'ai_api_key'))

  $rawOwners = Remove-EmTroLyInvisibleChars ([string](Get-SafeProp $Inputs 'owner_ids'))
  $ownerSeen = New-Object 'System.Collections.Generic.HashSet[string]'
  $ownerList = New-Object 'System.Collections.Generic.List[string]'
  foreach ($part in @([regex]::Split($rawOwners, '[,;\s]+'))) {
    $trimmed = (Remove-EmTroLyInvisibleChars $part).Trim()
    if ($trimmed -match '^(?i)(?:telegram|tg|user|id):([1-9][0-9]*)$') {
      $trimmed = $Matches[1]
    }
    if ($trimmed -and $ownerSeen.Add($trimmed)) {
      [void]$ownerList.Add($trimmed)
    }
  }
  $ownersClean = ($ownerList -join ',')

  $rawGroup = (Remove-EmTroLyInvisibleChars ([string](Get-SafeProp $Inputs 'group_id'))).Trim()
  $groupTokens = New-Object System.Collections.Generic.List[string]
  foreach ($seg in [regex]::Split($rawGroup, '[,;\r\n]+|\s+(?=[\-\u2010\u2011\u2012\u2013\u2014\u2212])')) {
    $grpTok = [regex]::Replace((Remove-EmTroLyInvisibleChars $seg), '\s+', '')
    $grpTok = [regex]::Replace($grpTok, '^[\u2010\u2011\u2012\u2013\u2014\u2212]+', '-')
    if (-not [string]::IsNullOrWhiteSpace($grpTok) -and -not $groupTokens.Contains($grpTok)) {
      [void]$groupTokens.Add($grpTok)
    }
  }
  $groupClean = ($groupTokens -join ',')

  $rawUrl = Remove-EmTroLyInvisibleChars ([string](Get-SafeProp $Inputs 'base_url'))
  if ($rawUrl -match '^\[[^\]]*\]\((https?://[^)\s]+)\)$') { $rawUrl = $Matches[1].Trim() }
  $baseUrlClean = $rawUrl.TrimEnd('/')
  $baseUrlClean = ([regex]::Replace($baseUrlClean, '(?i)/(chat/completions|completions|responses|models)$', '')).TrimEnd('/')
  $parsedUri = $null
  if ([uri]::TryCreate($baseUrlClean, [UriKind]::Absolute, [ref]$parsedUri)) {
    if ($parsedUri.Host -in @('codex.anhlaptrinh.vn', 'cdx.anhlaptrinh.vn', '9router.anhlaptrinh.vn') -and
        ($parsedUri.AbsolutePath -eq '' -or $parsedUri.AbsolutePath -eq '/')) {
      $baseUrlClean = "$baseUrlClean/v1"
    }
  }

  $rawPort = [regex]::Replace((Remove-EmTroLyInvisibleChars ([string](Get-SafeProp $Inputs 'gateway_port'))), '\s+', '')
  if ([string]::IsNullOrWhiteSpace($rawPort)) { $rawPort = '0' }

  $qrOwnerClean = [regex]::Replace((Remove-EmTroLyInvisibleChars ([string](Get-SafeProp $Inputs 'qr_owner_id'))), '\s+', '')
  if ($qrOwnerClean -match '^(?i)(?:telegram|tg|user|id):([1-9][0-9]*)$') {
    $qrOwnerClean = $Matches[1]
  }
  $cfgZaloVal = Get-SafeProp $Inputs 'configure_zalo'
  $cfgZalo = if ($null -eq $cfgZaloVal) { $true } else { [bool]$cfgZaloVal }
  if ($cfgZalo -and [string]::IsNullOrWhiteSpace($qrOwnerClean) -and $ownerList.Count -gt 0 -and $ownerList[0] -match '^[1-9][0-9]*$') {
    $qrOwnerClean = [string]$ownerList[0]
  }

  $memberRaw = (Remove-EmTroLyInvisibleChars ([string](Get-SafeProp $Inputs 'member'))).ToLowerInvariant()
  if ([string]::IsNullOrWhiteSpace($memberRaw)) { $memberRaw = 'emtroly' }

  return [pscustomobject]@{
    member             = $memberRaw
    assistant_name     = Remove-EmTroLyInvisibleChars ([string](Get-SafeProp $Inputs 'assistant_name'))
    telegram_token     = $tok
    gateway_token      = 'emtroly'
    ai_api_key         = $apiKey
    owner_ids          = $ownersClean
    group_id           = $groupClean
    base_url           = $baseUrlClean
    model              = Remove-EmTroLyInvisibleChars ([string](Get-SafeProp $Inputs 'model'))
    gateway_port       = $rawPort
    qr_owner_id        = $qrOwnerClean
    audience           = Remove-EmTroLyInvisibleChars ([string](Get-SafeProp $Inputs 'audience'))
    addressing         = Remove-EmTroLyInvisibleChars ([string](Get-SafeProp $Inputs 'addressing'))
    style              = Remove-EmTroLyInvisibleChars ([string](Get-SafeProp $Inputs 'style'))
    configure_zalo     = $cfgZalo
    skip_editor        = [bool](Get-SafeProp $Inputs 'skip_editor')
    accept_full_access = [bool](Get-SafeProp $Inputs 'accept_full_access')
  }
}

function Get-EmTroLyTelegramPrivacyNote($MeResult) {
  $canRead = Get-SafeProp $MeResult 'can_read_all_group_messages'
  if ($null -ne $canRead -and $canRead -eq $false) {
    return 'Lưu ý: Bot đang bật Privacy Mode — hãy mở @BotFather gõ /setprivacy → chọn Bot → Disable (hoặc cấp quyền Admin nhóm cho Bot) để Bot đọc được tin nhắn trong nhóm.'
  }
  return ''
}

function Get-TelegramIdsFromBotUpdates {
  param([Parameter(Mandatory=$true)][string]$TelegramToken)
  $tok = Normalize-EmTroLyTelegramToken $TelegramToken
  if ($tok -notmatch '^[0-9]{5,}:[A-Za-z0-9_-]{20,}$') {
    return [pscustomobject]@{
      Ok               = $false
      BotUsername      = ''
      SuggestedOwnerId = ''
      SuggestedGroupId = ''
      Owners           = @()
      Groups           = @()
      Message          = 'Telegram Bot Token chưa đúng định dạng (ví dụ: 123456789:ABCdef...).'
    }
  }
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  try {
    $irmCmd = Get-Command Invoke-RestMethod -ErrorAction SilentlyContinue
    $isMockedIrm = ($irmCmd -and $irmCmd.CommandType -eq 'Function')
    if ($isMockedIrm) {
      $me = Invoke-RestMethod -UseBasicParsing -Method Get -Uri ("https://api.telegram.org/bot$tok/getMe") -TimeoutSec 15 -MaximumRedirection 0
    } else {
      $meResp = Invoke-WebRequest -UseBasicParsing -Method Get -Uri ("https://api.telegram.org/bot$tok/getMe") -TimeoutSec 15 -MaximumRedirection 0
      $meText = if ($meResp.RawContentStream) {
        $meResp.RawContentStream.Position = 0
        [System.Text.Encoding]::UTF8.GetString($meResp.RawContentStream.ToArray())
      } else { [string]$meResp.Content }
      $me = $meText | ConvertFrom-Json
    }
    $meRes = Get-SafeProp $me 'result'
    if (-not (Get-SafeProp $me 'ok') -or -not (Get-SafeProp $meRes 'is_bot')) {
      return [pscustomobject]@{ Ok = $false; BotUsername = ''; SuggestedOwnerId = ''; SuggestedGroupId = ''; Owners = @(); Groups = @(); Message = 'Telegram không xác nhận đây là Bot hợp lệ.' }
    }
    $meUser = Get-SafeProp $meRes 'username'
    $meFirst = Get-SafeProp $meRes 'first_name'
    $botUser = if ($meUser) { '@' + [string]$meUser } else { [string]$meFirst }
    $privWarning = Get-EmTroLyTelegramPrivacyNote $meRes
    $canReadAll = (Get-SafeProp $meRes 'can_read_all_group_messages') -eq $true
    if ($isMockedIrm) {
      $updates = Invoke-RestMethod -UseBasicParsing -Method Get -Uri ("https://api.telegram.org/bot$tok/getUpdates?limit=50") -TimeoutSec 15 -MaximumRedirection 0
    } else {
      $updResp = Invoke-WebRequest -UseBasicParsing -Method Get -Uri ("https://api.telegram.org/bot$tok/getUpdates?limit=50") -TimeoutSec 15 -MaximumRedirection 0
      $updText = if ($updResp.RawContentStream) {
        $updResp.RawContentStream.Position = 0
        [System.Text.Encoding]::UTF8.GetString($updResp.RawContentStream.ToArray())
      } else { [string]$updResp.Content }
      $updates = $updText | ConvertFrom-Json
    }
    $ownerMap = [ordered]@{}
    $groupMap = [ordered]@{}

    foreach ($upd in @(Get-SafeProp $updates 'result')) {
      $candidates = @()
      foreach ($prop in @('message', 'edited_message', 'channel_post', 'my_chat_member', 'chat_member')) {
        $val = Get-SafeProp $upd $prop
        if ($val) { $candidates += $val }
      }
      $cbq = Get-SafeProp $upd 'callback_query'
      if ($cbq) {
        $cbFrom = Get-SafeProp $cbq 'from'
        if ($cbFrom) { $candidates += [pscustomobject]@{ from = $cbFrom; chat = $null } }
        $cbMsg = Get-SafeProp $cbq 'message'
        if ($cbMsg) { $candidates += $cbMsg }
      }
      foreach ($item in $candidates) {
        $fromObj = Get-SafeProp $item 'from'
        if ($fromObj -and (-not (Get-SafeProp $fromObj 'is_bot'))) {
          $uid = [string](Get-SafeProp $fromObj 'id')
          if ($uid -match '^[1-9][0-9]*$' -and -not $ownerMap.Contains($uid)) {
            $nameParts = @()
            $fn = Get-SafeProp $fromObj 'first_name'
            $un = Get-SafeProp $fromObj 'username'
            if ($fn) { $nameParts += [string]$fn }
            if ($un) { $nameParts += ('@' + [string]$un) }
            $ownerMap[$uid] = if ($nameParts.Count -gt 0) { ($nameParts -join ' ') } else { $uid }
          }
        }
        $chatObj = Get-SafeProp $item 'chat'
        if ($chatObj) {
          $cid = [string](Get-SafeProp $chatObj 'id')
          if ($cid -match '^-[1-9][0-9]*$' -and -not $groupMap.Contains($cid)) {
            $title = Get-SafeProp $chatObj 'title'
            $groupMap[$cid] = if ($title) { [string]$title } else { 'Nhóm Telegram' }
          } elseif ($cid -match '^[1-9][0-9]*$' -and [string](Get-SafeProp $chatObj 'type') -eq 'private' -and -not $ownerMap.Contains($cid)) {
            $cu = Get-SafeProp $chatObj 'username'
            $cf = Get-SafeProp $chatObj 'first_name'
            $pName = if ($cu) { '@' + [string]$cu } elseif ($cf) { [string]$cf } else { $cid }
            $ownerMap[$cid] = $pName
          }
        }
      }
    }

    $ownerItems = @($ownerMap.Keys | ForEach-Object { [pscustomobject]@{ Id = $_; Label = $ownerMap[$_] } })
    $groupItems = @($groupMap.Keys | ForEach-Object { [pscustomobject]@{ Id = $_; Label = $groupMap[$_] } })
    $firstOwner = if ($ownerItems.Count -gt 0) { [string]$ownerItems[0].Id } else { '' }
    $firstGroup = if ($groupItems.Count -gt 0) { [string]$groupItems[0].Id } else { '' }
    $allGroupsCsv = (@($groupItems | ForEach-Object { [string]$_.Id }) -join ',')

    if ($ownerItems.Count -eq 0 -and $groupItems.Count -eq 0) {
      $emptyMsg = "Đã tìm thấy bot $botUser nhưng chưa có tin nhắn gần đây. Hãy mở Telegram nhắn /start cho $botUser (hoặc nhắn trong nhóm nếu muốn gắn nhóm), sau đó bấm lại nút này!"
      if ($privWarning) { $emptyMsg += " $privWarning" }
      return [pscustomobject]@{
        Ok                      = $true
        BotUsername             = $botUser
        SuggestedOwnerId        = ''
        SuggestedGroupId        = ''
        Owners                  = @()
        Groups                  = @()
        CanReadAllGroupMessages = $canReadAll
        PrivacyWarning          = $privWarning
        Message                 = $emptyMsg
      }
    }

    $summaryParts = @("Bot $botUser hợp lệ.")
    if ($firstOwner) { $summaryParts += "Owner ID: $firstOwner ($($ownerMap[$firstOwner]))." }
    if ($groupItems.Count -eq 1) {
      $summaryParts += "Group ID: $firstGroup ($($groupMap[$firstGroup]))."
      if ($privWarning) { $summaryParts += $privWarning }
    } elseif ($groupItems.Count -gt 1) {
      $grpLabels = (@($groupItems | ForEach-Object { "$($_.Id) ($($_.Label))" }) -join '; ')
      $summaryParts += "Group IDs ($($groupItems.Count)): $grpLabels."
      if ($privWarning) { $summaryParts += $privWarning }
    } else {
      $summaryParts += 'Group ID: bỏ qua (không bắt buộc — có thể thêm nhóm sau bất cứ lúc nào).'
    }

    return [pscustomobject]@{
      Ok                      = $true
      BotUsername             = $botUser
      SuggestedOwnerId        = $firstOwner
      SuggestedGroupId        = $allGroupsCsv
      Owners                  = $ownerItems
      Groups                  = $groupItems
      CanReadAllGroupMessages = $canReadAll
      PrivacyWarning          = $privWarning
      Message                 = ($summaryParts -join ' ')
    }
  } catch {
    return [pscustomobject]@{
      Ok               = $false
      BotUsername      = ''
      SuggestedOwnerId = ''
      SuggestedGroupId = ''
      Owners           = @()
      Groups           = @()
      Message          = 'Không kết nối được Telegram API hoặc Bot Token không đúng. Hãy kiểm tra lại Token và Internet.'
    }
  }
}

function Test-EmTroLyLiveCredentials {
  param(
    [string]$TelegramToken = '',
    [string]$BaseUrl = 'https://codex.anhlaptrinh.vn/v1',
    [string]$ApiKey = '',
    [string]$Model = 'gpt-6.2-sol',
    [string]$OpenClawRoot = ''
  )
  Set-EmTroLyTlsSecurityProtocol
  $tok = Normalize-EmTroLyTelegramToken $TelegramToken
  $key = Normalize-EmTroLyApiKey $ApiKey
  if ([string]::IsNullOrWhiteSpace($tok) -and $OpenClawRoot) {
    $tPath = Join-Path $OpenClawRoot 'telegram.token'
    if (Test-Path -LiteralPath $tPath -PathType Leaf) {
      try { $tok = Normalize-EmTroLyTelegramToken ([IO.File]::ReadAllText($tPath, [System.Text.Encoding]::UTF8)) } catch { }
    }
  }
  if ([string]::IsNullOrWhiteSpace($key) -and $OpenClawRoot) {
    $kPath = Join-Path $OpenClawRoot 'member-provider.secret'
    if (Test-Path -LiteralPath $kPath -PathType Leaf) {
      try { $key = Normalize-EmTroLyApiKey ([IO.File]::ReadAllText($kPath, [System.Text.Encoding]::UTF8)) } catch { }
    }
  }

  $tgOk = $false
  $tgSkipped = $false
  $tgText = 'Chưa nhập Bot Token'
  $privWarn = ''
  if ([string]::IsNullOrWhiteSpace($tok)) {
    $tgSkipped = $true
    $tgText = 'Bỏ qua (tùy chọn — dùng Dashboard Web / Zalo)'
  } elseif ($tok -match '^[0-9]{5,}:[A-Za-z0-9_-]{20,}$') {
    try {
      $me = Invoke-RestMethod -UseBasicParsing -Method Get -Uri ("https://api.telegram.org/bot$tok/getMe") -TimeoutSec 15 -MaximumRedirection 0
      if ($me.ok -and $me.result.is_bot) {
        $tgOk = $true
        $tgText = 'Bot @' + [string]$me.result.username + ' sẵn sàng'
        $privWarn = Get-EmTroLyTelegramPrivacyNote $me.result
      } else {
        $tgText = 'Token không phải bot hợp lệ'
      }
    } catch {
      $tgText = 'Không kết nối được Telegram hoặc sai Token'
    }
  } else {
    $tgText = 'Token sai định dạng'
  }

  $apiOk = $false
  $apiText = 'Chưa nhập API Key'
  $cleanBase = $BaseUrl.Trim().TrimEnd('/')
  if (-not [string]::IsNullOrWhiteSpace($key) -and $cleanBase -match '^https://') {
    $irmCmdLive = Get-Command -Name 'Invoke-RestMethod' -ErrorAction Ignore
    $isMockedLive = ($irmCmdLive -and $irmCmdLive.CommandType -eq 'Function')
    if (-not $isMockedLive -and $cleanBase -ceq 'https://codex.anhlaptrinh.vn/v1' -and (Get-Command -Name 'Test-EmTroLyLicenseKey' -ErrorAction Ignore)) {
      $licResLive = Test-EmTroLyLicenseKey -ApiKey $key -AuthorityBaseUrl $cleanBase
      if ($licResLive.Valid) {
        $matched = @($licResLive.Models | Where-Object { $_ -ieq $Model })
        if ($matched.Count -gt 0) {
          $apiOk = $true
          $apiText = "API hợp lệ · Model $($matched[0]) sẵn sàng"
        } else {
          $apiOk = $true
          $apiText = "API hợp lệ ($($licResLive.Models.Count) models)"
        }
      } else {
        $apiText = [string]$licResLive.Message
      }
    } else {
      try {
        $headers = @{ Authorization = "Bearer $key"; Accept = 'application/json'; 'User-Agent' = 'AnhLapTrinh-EmTroLy/1.0' }
        $resp = Invoke-RestMethod -UseBasicParsing -Method Get -Uri "$cleanBase/models" -Headers $headers -TimeoutSec 15 -MaximumRedirection 0
        $ids = @($resp.data | ForEach-Object { [string]$_.id } | Where-Object { $_ })
        $matched = @($ids | Where-Object { $_ -ieq $Model })
        if ($matched.Count -gt 0) {
          $apiOk = $true
          $apiText = "API hợp lệ · Model $($matched[0]) sẵn sàng"
        } else {
          $apiText = "Kết nối được API nhưng thiếu model $Model"
        }
      } catch {
        $apiText = 'API Key không hợp lệ hoặc không kết nối được máy chủ AI'
      }
    }
  }

  $summaryMsg = "Telegram: $tgText · AI: $apiText"
  if ($privWarn) { $summaryMsg += " · $privWarn" }
  return [pscustomobject]@{
    AllOk          = (($tgOk -or $tgSkipped) -and $apiOk)
    TelegramOk     = $tgOk
    TelegramMsg    = $tgText
    PrivacyWarning = $privWarn
    ApiOk          = $apiOk
    ApiMsg         = $apiText
    Summary        = $summaryMsg
  }
}

function Test-EmTroLyTcpEndpoint {
  param([string]$TargetHost, [int]$Port = 443, [int]$TimeoutMs = 3500)
  $candidates = @()
  try {
    $resolvedIps = @([System.Net.Dns]::GetHostAddresses($TargetHost))
    $v4 = @($resolvedIps | Where-Object { $_.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetwork })
    $v6 = @($resolvedIps | Where-Object { $_.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetworkV6 })
    $candidates = @($v4 + $v6)
  } catch { $candidates = @() }
  if ($candidates.Count -gt 0) {
    $perTryMs = [Math]::Max(1200, [int][Math]::Min($TimeoutMs, [Math]::Ceiling($TimeoutMs / [Math]::Min(2, $candidates.Count))))
    foreach ($ip in @($candidates | Select-Object -First 3)) {
      $tcpIp = New-Object System.Net.Sockets.TcpClient($ip.AddressFamily)
      try {
        $iarIp = $tcpIp.BeginConnect($ip, $Port, $null, $null)
        if ($iarIp.AsyncWaitHandle.WaitOne($perTryMs, $false)) {
          $tcpIp.EndConnect($iarIp)
          return $true
        }
      } catch { } finally {
        try { $tcpIp.Close() } catch { }
      }
    }
    return $false
  }
  $tcp = New-Object System.Net.Sockets.TcpClient
  try {
    $iar = $tcp.BeginConnect($TargetHost, $Port, $null, $null)
    if (-not $iar.AsyncWaitHandle.WaitOne($TimeoutMs, $false)) { return $false }
    $tcp.EndConnect($iar)
    return $true
  } catch {
    return $false
  } finally {
    try { $tcp.Close() } catch { }
  }
}

function Test-EmTroLyPreflightChecks {
  $results = @()

  $isX64 = ($env:PROCESSOR_ARCHITECTURE -eq 'AMD64' -and $env:PROCESSOR_ARCHITEW6432 -ne 'ARM64')
  $results += [pscustomobject]@{
    Name   = 'Hệ điều hành Windows 64-bit (x64)'
    Ok     = $isX64
    Detail = if ($isX64) { 'Hỗ trợ đầy đủ (AMD64)' } else { 'Yêu cầu Windows 64-bit x64' }
  }

  $freeGb = 0.0
  $diskOk = $true
  $driveLetter = 'C'
  try {
    if ($env:USERPROFILE -and $env:USERPROFILE.Length -ge 2) { $driveLetter = $env:USERPROFILE.Substring(0, 1) }
    $drv = New-Object System.IO.DriveInfo($driveLetter)
    $freeGb = [Math]::Round(($drv.AvailableFreeSpace / 1GB), 1)
    $diskOk = ($freeGb -ge 2.0)
  } catch { }
  $results += [pscustomobject]@{
    Name   = "Dung lượng trống ổ đĩa ${driveLetter}:"
    Ok     = $diskOk
    Detail = if ($diskOk) { "Còn trống $freeGb GB (đạt yêu cầu >= 2 GB)" } else { "Chỉ còn $freeGb GB (cần tối thiểu 2 GB để cài trọn gói)" }
  }

  $tgReach = Test-EmTroLyTcpEndpoint -TargetHost 'api.telegram.org' -Port 443
  $results += [pscustomobject]@{
    Name   = 'Kết nối máy chủ Telegram (api.telegram.org)'
    Ok     = $tgReach
    Detail = if ($tgReach) { 'Thông suốt (HTTPS 443)' } else { 'Bị chặn hoặc mất mạng — kiểm tra VPN / tường lửa' }
  }

  $aiReach = Test-EmTroLyTcpEndpoint -TargetHost 'codex.anhlaptrinh.vn' -Port 443
  $results += [pscustomobject]@{
    Name   = 'Kết nối máy chủ AI (codex.anhlaptrinh.vn)'
    Ok     = $aiReach
    Detail = if ($aiReach) { 'Thông suốt (HTTPS 443)' } else { 'Không kết nối được máy chủ AI' }
  }

  $nodeReach = Test-EmTroLyTcpEndpoint -TargetHost 'nodejs.org' -Port 443
  $results += [pscustomobject]@{
    Name   = 'Kết nối tải gói môi trường (nodejs.org)'
    Ok     = $nodeReach
    Detail = if ($nodeReach) { 'Thông suốt (HTTPS 443)' } else { 'Không truy cập được nodejs.org' }
  }

  return $results
}

function Get-EmTroLyLiveDashboardStatus {
  $st = if (Get-Command -Name 'Get-EmTroLyInstalledState' -ErrorAction Ignore) {
    Get-EmTroLyInstalledState
  } else { $null }
  if (-not $st) { return $null }

  $portNum = 0
  [void][int]::TryParse([string]$st.GatewayPort, [ref]$portNum)
  $gatewayOnline = $false
  if ($st.OpenClawInstalled) {
    if ($portNum -ge 1024) {
      $gatewayOnline = Test-EmTroLyTcpEndpoint -TargetHost '127.0.0.1' -Port $portNum -TimeoutMs 450
    } elseif (Test-EmTroLyTcpEndpoint -TargetHost '127.0.0.1' -Port 18789 -TimeoutMs 450) {
      $portNum = 18789
      $gatewayOnline = $true
    } elseif ($st.PSObject.Properties['AssumedInstalled'] -and $st.AssumedInstalled) {
      $portNum = 18789
    }
  }

  $ownerCount = @($st.OwnerIds -split ',' | Where-Object { $_ -match '^[1-9][0-9]*$' }).Count
  $desktopDir = [Environment]::GetFolderPath('Desktop')
  $progMenu = [Environment]::GetFolderPath('Programs')
  $modSt = if (Get-Command -Name 'Get-EmTroLyModularStatus' -ErrorAction Ignore) { Get-EmTroLyModularStatus } else { $null }
  $hasAntigravityShortcut = ($desktopDir -and ((Test-Path -LiteralPath (Join-Path $desktopDir 'Antigravity IDE.lnk') -PathType Leaf) -or (Test-Path -LiteralPath (Join-Path $desktopDir 'Antigravity.lnk') -PathType Leaf) -or (Test-Path -LiteralPath (Join-Path $desktopDir 'EmTroLy - Antigravity.lnk') -PathType Leaf))) -or
    ($progMenu -and ((Test-Path -LiteralPath (Join-Path $progMenu 'Antigravity IDE.lnk') -PathType Leaf) -or (Test-Path -LiteralPath (Join-Path $progMenu 'Antigravity IDE\Antigravity IDE.lnk') -PathType Leaf) -or (Test-Path -LiteralPath (Join-Path $progMenu 'EmTroLy - Antigravity.lnk') -PathType Leaf))) -or
    ($modSt -and [bool]$modSt.AntigravityInstalled)
  $codexCliReady = if ($modSt) { [bool]$modSt.CodexCliInstalled } else { [bool]$st.CodexInstalled }
  $ideReady = if ($modSt) { [bool]$modSt.AntigravityInstalled } else { $hasAntigravityShortcut }
  $codexExtReady = if ($modSt) { [bool]$modSt.CodexExtensionInstalled } else { $false }

  $zaloCredDir = if ($st.Root) { Join-Path $st.Root 'credentials\zalouser' } else { '' }
  $legacyLinked = ($zaloCredDir -and (Test-Path -LiteralPath $zaloCredDir -PathType Container) -and @(Get-ChildItem -LiteralPath $zaloCredDir -Recurse -File -ErrorAction SilentlyContinue).Count -gt 0)

  $zaloLinked = [bool]$legacyLinked
  $zaloConnected = [bool]$legacyLinked
  $hasZaloStatusCache = $false
  $zaloStatusPath = if ($st.Root) { Join-Path $st.Root 'state\emtroly-zalo-status.json' } else { '' }
  if ($zaloStatusPath -and (Test-Path -LiteralPath $zaloStatusPath -PathType Leaf)) {
    try {
      $zObj = [IO.File]::ReadAllText($zaloStatusPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
      $hasZaloStatusCache = $true
      $isLinked = ($zObj.linked -eq $true -or $zObj.connected -eq $true)
      if ($isLinked) {
        $zaloLinked = $true
        $zaloConnected = ($zObj.connected -eq $true)
      } else {
        $zaloLinked = $false
        $zaloConnected = $false
      }
    } catch { }
  }

  $gwUrl = if ($portNum -ge 1024) { "http://127.0.0.1:$portNum/?token=emtroly" } else { '' }
  $ocVerDash = if (Get-Command -Name 'Get-EmTroLyOpenClawVersionInfo' -ErrorAction Ignore) {
    Get-EmTroLyOpenClawVersionInfo -OpenClawRoot ([string]$st.Root)
  } else { $null }
  return [pscustomobject]@{
    State                    = $st
    GatewayOnline            = $gatewayOnline
    GatewayPort              = $portNum
    GatewayToken             = 'emtroly'
    GatewayUrl               = $gwUrl
    OwnerCount               = $ownerCount
    HasAntigravityShortcut   = $hasAntigravityShortcut
    CodexCliInstalled        = $codexCliReady
    AntigravityInstalled     = $ideReady
    CodexExtensionInstalled  = $codexExtReady
    OpenClawInstalledVersion = if ($ocVerDash) { [string]$ocVerDash.InstalledVersion } else { '' }
    OpenClawTargetVersion    = if ($ocVerDash) { [string]$ocVerDash.TargetVersion } else { '2026.12.12' }
    OpenClawNeedsUpgrade     = if ($ocVerDash) { [bool]$ocVerDash.NeedsUpgrade } else { $false }
    ZaloLinked               = [bool]$zaloLinked
    ZaloConnected            = [bool]$zaloConnected
    HasZaloStatusCache       = [bool]$hasZaloStatusCache
  }
}

function Export-EmTroLySupportReport {
  param(
    [string]$OutputPath = '',
    [string]$PayloadRoot = ''
  )
  $desktop = [Environment]::GetFolderPath('Desktop')
  if ([string]::IsNullOrWhiteSpace($OutputPath)) {
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $targetDir = if ($desktop -and (Test-Path -LiteralPath $desktop -PathType Container)) { $desktop } else { $env:TEMP }
    $OutputPath = Join-Path $targetDir "BaoCao-HoTro-EmTroLy-$stamp.txt"
  }

  $root = if ($env:USERPROFILE) { Join-Path $env:USERPROFILE 'openclaw' } else { '' }
  $ver = Get-EmTroLyAppVersion -PayloadRoot $PayloadRoot
  $secrets = @()
  foreach ($secFile in @('telegram.token', 'member-provider.secret')) {
    if ($root) {
      $fp = Join-Path $root $secFile
      if (Test-Path -LiteralPath $fp -PathType Leaf) {
        try {
          $v = ([IO.File]::ReadAllText($fp, [System.Text.Encoding]::UTF8)).Trim()
          if ($v) { $secrets += $v }
        } catch { }
      }
    }
  }
  if ($env:LOCALAPPDATA) {
    $authPath = Join-Path $env:LOCALAPPDATA 'EmTroLy\Codex\auth.json'
    if (Test-Path -LiteralPath $authPath -PathType Leaf) {
      try {
        $ak = [string](([IO.File]::ReadAllText($authPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json).OPENAI_API_KEY)
        if ($ak) { $secrets += $ak }
      } catch { }
    }
  }
  if (Get-Command -Name 'Get-EmTroLyAllAppEnvSecrets' -ErrorAction Ignore) {
    try {
      foreach ($envSec in @(Get-EmTroLyAllAppEnvSecrets -PayloadRoot $PayloadRoot)) {
        if ($envSec -and $envSec.Length -ge 6) { $secrets += $envSec }
      }
    } catch { }
  }
  if (Get-Command -Name 'Get-EmTroLySavedLicenseKey' -ErrorAction Ignore) {
    try {
      $savedLicKey = Get-EmTroLySavedLicenseKey
      if ($savedLicKey) { $secrets += $savedLicKey }
    } catch { }
  }
  if (Get-Command -Name 'Get-EmTroLySavedSetupDraft' -ErrorAction Ignore) {
    try {
      $savedDraft = Get-EmTroLySavedSetupDraft
      if ($savedDraft) {
        if ($savedDraft.telegram_token) { $secrets += [string]$savedDraft.telegram_token }
        if ($savedDraft.ai_api_key) { $secrets += [string]$savedDraft.ai_api_key }
      }
    } catch { }
  }

  $sb = New-Object System.Text.StringBuilder
  [void]$sb.AppendLine('============================================================')
  [void]$sb.AppendLine('  BAO CAO HO TRO KY THUAT - ANH LAP TRINH (EM TRO LY)')
  [void]$sb.AppendLine('  (Da tu dong an toan bo Bot Token, API Key & Gateway Token)')
  [void]$sb.AppendLine('============================================================')
  [void]$sb.AppendLine("Thoi diem xuat : $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')")
  [void]$sb.AppendLine("Phien ban app  : $($ver.Display)")
  [void]$sb.AppendLine("Windows OS     : $([Environment]::OSVersion.VersionString) ($($env:PROCESSOR_ARCHITECTURE))")
  [void]$sb.AppendLine('')

  [void]$sb.AppendLine('[1] TRANG THAI CAI DAT')
  if (Get-Command -Name 'Get-EmTroLyInstalledState' -ErrorAction Ignore) {
    $st = Get-EmTroLyInstalledState
    [void]$sb.AppendLine("  OpenClaw da cai : $($st.OpenClawInstalled)")
    [void]$sb.AppendLine("  Ten tro ly      : $($st.AssistantName)")
    [void]$sb.AppendLine("  Model           : $($st.Model)")
    [void]$sb.AppendLine("  Gateway Port    : $($st.GatewayPort)")
    [void]$sb.AppendLine("  Co Bot Token    : $($st.HasTelegramToken)")
    [void]$sb.AppendLine("  Co API Secret   : $($st.HasProviderSecret)")
    [void]$sb.AppendLine("  Zalo da cai     : $($st.ZaloInstalled)")
    [void]$sb.AppendLine("  Codex CLI       : $($st.CodexInstalled)")
  }
  [void]$sb.AppendLine('')

  [void]$sb.AppendLine('[2] CONG CU TRONG PATH')
  foreach ($tool in @('node.exe', 'npm.cmd', 'python.exe', 'ffmpeg.exe', 'openclaw.cmd', 'codex.cmd', 'codex.exe')) {
    $cmd = @(Get-Command $tool -CommandType Application -ErrorAction Ignore | Select-Object -First 1)
    $loc = if ($cmd.Count -gt 0) { $cmd[0].Source } else { '(khong tim thay)' }
    [void]$sb.AppendLine("  $($tool.PadRight(14)) : $loc")
  }
  [void]$sb.AppendLine('')

  [void]$sb.AppendLine('[3] KIEM TRA KET NOI & O CUNG (PRE-FLIGHT)')
  foreach ($chk in (Test-EmTroLyPreflightChecks)) {
    $mark = if ($chk.Ok) { '[OK]' } else { '[WARN]' }
    [void]$sb.AppendLine("  $mark $($chk.Name): $($chk.Detail)")
  }
  [void]$sb.AppendLine('')

  $gwLogPath = if ($root) { Join-Path $root 'user-gateway.log' } else { '' }
  $healLogPath = if ($root) { Join-Path $root 'logs\codex-autoheal.log' } else { '' }
  $instLogPath = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'EmTroLyUI\logs\install-latest.log' } else { '' }
  foreach ($logInfo in @(
    @{ Title = '[4] NHAT KY GATEWAY (40 DONG CUOI)'; Path = $gwLogPath; Tail = 40 },
    @{ Title = '[5] NHAT KY CODEX AUTO-HEAL (30 DONG CUOI)'; Path = $healLogPath; Tail = 30 },
    @{ Title = '[6] NHAT KY CAI DAT GAN NHAT (60 DONG CUOI)'; Path = $instLogPath; Tail = 60 }
  )) {
    [void]$sb.AppendLine($logInfo.Title)
    if ($logInfo.Path -and (Test-Path -LiteralPath $logInfo.Path -PathType Leaf)) {
      try {
        $lines = @(Get-Content -LiteralPath $logInfo.Path -Tail $logInfo.Tail -ErrorAction SilentlyContinue)
        if ($lines.Count -eq 0) { [void]$sb.AppendLine('  (trong)') }
        foreach ($l in $lines) { [void]$sb.AppendLine('  ' + $l) }
      } catch { [void]$sb.AppendLine('  (khong doc duoc tep)') }
    } else {
      [void]$sb.AppendLine('  (chua co tep nhat ky)')
    }
    [void]$sb.AppendLine('')
  }

  $rawReport = $sb.ToString()
  $safeReport = if (Get-Command -Name 'Remove-SensitiveStrings' -ErrorAction Ignore) {
    Remove-SensitiveStrings -Text $rawReport -Secrets $secrets
  } else {
    $tmp = $rawReport
    foreach ($sec in $secrets) {
      if ($sec -and $sec.Length -ge 6) { $tmp = $tmp.Replace($sec, '[REDACTED_SECRET]') }
    }
    $tmp = [regex]::Replace($tmp, '[0-9]{5,}:[A-Za-z0-9_-]{20,}', '[REDACTED_TELEGRAM_TOKEN]')
    $tmp = [regex]::Replace($tmp, 'sk-[A-Za-z0-9_-]{12,}', '[REDACTED_API_KEY]')
    $tmp = [regex]::Replace($tmp, '("token"\s*:\s*")[0-9a-fA-F]{24,}(")', '$1[REDACTED_GATEWAY_TOKEN]$2')
    $tmp
  }

  $utf8NoBomRep = New-Object System.Text.UTF8Encoding($false)
  try {
    $parentRep = Split-Path -Parent $OutputPath
    if ($parentRep -and -not (Test-Path -LiteralPath $parentRep -PathType Container)) {
      [void][IO.Directory]::CreateDirectory($parentRep)
    }
    [IO.File]::WriteAllText($OutputPath, $safeReport, $utf8NoBomRep)
    return $OutputPath
  } catch {
    $leafRep = Split-Path -Leaf $OutputPath
    if (-not $leafRep) { $leafRep = "BaoCao-HoTro-EmTroLy-$(Get-Date -Format 'yyyyMMdd-HHmmss').txt" }
    $fallbackDir = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'EmTroLyUI\logs' } else { $env:TEMP }
    [void][IO.Directory]::CreateDirectory($fallbackDir)
    $fallbackOut = Join-Path $fallbackDir $leafRep
    [IO.File]::WriteAllText($fallbackOut, $safeReport, $utf8NoBomRep)
    return $fallbackOut
  }
}

function Install-EmTroLyAppShortcut {
  param([string]$PayloadRoot = '')
  if (-not $env:LOCALAPPDATA) { return [pscustomobject]@{ Created = $false; Path = '' } }
  $emUiDir = Join-Path $env:LOCALAPPDATA 'EmTroLyUI'
  $emWinDir = Join-Path $emUiDir 'windows-installer'
  [void][IO.Directory]::CreateDirectory($emWinDir)

  if ($PayloadRoot -and (Test-Path -LiteralPath $PayloadRoot -PathType Container)) {
    if (-not (Get-Command -Name 'Sync-EmTroLyUiPayload' -ErrorAction Ignore)) {
      $codexCliCandidate = Join-Path $PayloadRoot 'windows-installer\codex-cli.ps1'
      if (-not (Test-Path -LiteralPath $codexCliCandidate -PathType Leaf) -and $PSScriptRoot) {
        $codexCliCandidate = Join-Path $PSScriptRoot 'codex-cli.ps1'
      }
      if (Test-Path -LiteralPath $codexCliCandidate -PathType Leaf) {
        . ([ScriptBlock]::Create([IO.File]::ReadAllText($codexCliCandidate, [System.Text.Encoding]::UTF8)))
      }
    }
    if (Get-Command -Name 'Sync-EmTroLyUiPayload' -ErrorAction Ignore) {
      Sync-EmTroLyUiPayload -PayloadRoot $PayloadRoot -UiDir $emUiDir
    }
  }

  $psExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
  $wscriptExe = Join-Path $env:SystemRoot 'System32\wscript.exe'
  $nativeHost = Join-Path $emUiDir 'EmTroLyHost.exe'
  $wizardDst = Join-Path $emWinDir 'wizard.ps1'
  $icoDst = Join-Path $emWinDir 'alt.ico'
  $vbsPath = Join-Path $emUiDir 'launch-emtroly-ui.vbs'
  $tempPrefix = ([IO.Path]::GetTempPath()).TrimEnd('\')
  $isSandboxedEnv = (-not [string]::IsNullOrEmpty($env:TEST_MODE)) -or
    (-not [string]::IsNullOrEmpty($env:EMTROLY_TEST_USERPROFILE)) -or
    ($tempPrefix -and $emUiDir.StartsWith($tempPrefix, [System.StringComparison]::OrdinalIgnoreCase))
  $desktopDir = if ($isSandboxedEnv) {
    if ($env:USERPROFILE) { Join-Path $env:USERPROFILE 'Desktop' } else { '' }
  } else {
    [Environment]::GetFolderPath('Desktop')
  }
  $programsBase = if ($isSandboxedEnv) {
    if ($env:APPDATA) { Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs' } else { '' }
  } else {
    [Environment]::GetFolderPath('Programs')
  }
  $startMenuDir = if ($programsBase) { Join-Path $programsBase 'Anh Lap Trinh' } else { '' }
  $createdPath = ''

  $hasAnyTargetDir = ($desktopDir -and (Test-Path -LiteralPath $desktopDir -PathType Container)) -or
    ($programsBase -and (Test-Path -LiteralPath $programsBase -PathType Container))
  $wshDisabled = $false
  foreach ($wshReg in @('HKCU:\Software\Microsoft\Windows Script Host\Settings', 'HKLM:\Software\Microsoft\Windows Script Host\Settings')) {
    try {
      $wshProp = Get-ItemProperty -Path $wshReg -Name 'Enabled' -ErrorAction SilentlyContinue
      if ($null -ne $wshProp -and [int]$wshProp.Enabled -eq 0) { $wshDisabled = $true; break }
    } catch { }
  }

  if ((Test-Path -LiteralPath $wizardDst -PathType Leaf) -and ((Test-Path -LiteralPath $nativeHost -PathType Leaf) -or (Test-Path -LiteralPath $wscriptExe -PathType Leaf) -or (Test-Path -LiteralPath $psExe -PathType Leaf)) -and $hasAnyTargetDir) {
    try {
      $useNativeHost = Test-Path -LiteralPath $nativeHost -PathType Leaf
      $useVbsLauncher = (-not $useNativeHost) -and (-not $wshDisabled) -and (Test-Path -LiteralPath $wscriptExe -PathType Leaf)
      if ($useVbsLauncher) {
        $vbsBody = @"
Option Explicit
Dim shell, command
Set shell = CreateObject("WScript.Shell")
shell.CurrentDirectory = "$($emUiDir.Replace('"','""'))"
command = Chr(34) & "$($psExe.Replace('"','""'))" & Chr(34) & " -STA -NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File " & Chr(34) & "$($wizardDst.Replace('"','""'))" & Chr(34) & " -PayloadRoot " & Chr(34) & "$($emUiDir.Replace('"','""'))" & Chr(34)
shell.Run command, 0, False
Set shell = Nothing
"@
        [IO.File]::WriteAllText($vbsPath, $vbsBody, [System.Text.Encoding]::Unicode)
      }

      $wsh = New-Object -ComObject WScript.Shell
      $targets = @()
      if ($desktopDir -and (Test-Path -LiteralPath $desktopDir -PathType Container)) {
        $targets += (Join-Path $desktopDir 'Em Tro Ly - Anh Lap Trinh.lnk')
      }
      if ($startMenuDir) {
        [void][IO.Directory]::CreateDirectory($startMenuDir)
        $targets += (Join-Path $startMenuDir 'Em Tro Ly - Anh Lap Trinh.lnk')
      }
      foreach ($lnkPath in $targets) {
        for ($scTry = 1; $scTry -le 3; $scTry++) {
          try {
            $sc = $wsh.CreateShortcut($lnkPath)
            if ($useNativeHost) {
              $sc.TargetPath = $nativeHost
              $sc.Arguments = '-PayloadRoot "' + $emUiDir + '"'
            } elseif ($useVbsLauncher) {
              $sc.TargetPath = $wscriptExe
              $sc.Arguments = '//B //Nologo "' + $vbsPath + '"'
            } else {
              $sc.TargetPath = $psExe
              $sc.Arguments = '-STA -NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $wizardDst + '" -PayloadRoot "' + $emUiDir + '"'
            }
            $sc.WorkingDirectory = $emUiDir
            $sc.Description = 'Anh Lap Trinh - Em Tro Ly (Quan ly, Cau hinh & Codex CLI)'
            if (Test-Path -LiteralPath $icoDst -PathType Leaf) {
              $sc.IconLocation = "$icoDst,0"
            }
            $sc.Save()
            if (-not $createdPath) { $createdPath = $lnkPath }
            break
          } catch {
            if ($scTry -lt 3) { Start-Sleep -Milliseconds (400 * $scTry) }
          }
        }
      }
    } catch { }
  }
  return [pscustomobject]@{
    Created = (-not [string]::IsNullOrWhiteSpace($createdPath))
    Path    = $createdPath
  }
}

function Get-EmTroLyMachineBindingId {
  if (-not [string]::IsNullOrWhiteSpace($env:EMTROLY_TEST_MACHINE_ID)) {
    return $env:EMTROLY_TEST_MACHINE_ID.Trim()
  }
  try {
    $reg = Get-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Cryptography' -Name 'MachineGuid' -ErrorAction Stop
    if ($reg -and $reg.MachineGuid) {
      return ([string]$reg.MachineGuid).Trim()
    }
  } catch { }
  return ("{0}|{1}" -f $env:COMPUTERNAME, $env:USERNAME)
}

function Get-EmTroLyActivationFilePath {
  if (-not $env:LOCALAPPDATA) { return '' }
  return (Join-Path $env:LOCALAPPDATA 'AnhLapTrinh\EmTroLy\activation.dat')
}

function Get-EmTroLySignedOutFlagPath {
  if (-not $env:LOCALAPPDATA) { return '' }
  return (Join-Path $env:LOCALAPPDATA 'AnhLapTrinh\EmTroLy\signed-out.flag')
}

function Test-EmTroLyLicenseSignedOut {
  $flag = Get-EmTroLySignedOutFlagPath
  return (-not [string]::IsNullOrWhiteSpace($flag) -and (Test-Path -LiteralPath $flag -PathType Leaf))
}

function Get-EmTroLySetupDraftFilePath {
  if (-not $env:LOCALAPPDATA) { return '' }
  return (Join-Path $env:LOCALAPPDATA 'AnhLapTrinh\EmTroLy\setup-draft.dat')
}

function Save-EmTroLySetupDraft {
  param([Parameter(Mandatory=$true)]$Draft)
  $draftFile = Get-EmTroLySetupDraftFilePath
  if ([string]::IsNullOrWhiteSpace($draftFile)) { return $false }
  try {
    Add-Type -AssemblyName System.Security -ErrorAction SilentlyContinue
    $machineId = Get-EmTroLyMachineBindingId
    $payload = [ordered]@{
      machine            = $machineId
      savedAt            = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
      telegram_token     = ([string](Get-SafeProp $Draft 'telegram_token')).Trim()
      ai_api_key         = ([string](Get-SafeProp $Draft 'ai_api_key')).Trim()
      owner_ids          = ([string](Get-SafeProp $Draft 'owner_ids')).Trim()
      group_id           = ([string](Get-SafeProp $Draft 'group_id')).Trim()
      model              = ([string](Get-SafeProp $Draft 'model')).Trim()
      assistant_name     = ([string](Get-SafeProp $Draft 'assistant_name')).Trim()
      base_url           = ([string](Get-SafeProp $Draft 'base_url')).Trim().TrimEnd('/')
      gateway_port       = ([string](Get-SafeProp $Draft 'gateway_port')).Trim()
      qr_owner_id        = ([string](Get-SafeProp $Draft 'qr_owner_id')).Trim()
      audience           = ([string](Get-SafeProp $Draft 'audience')).Trim()
      addressing         = ([string](Get-SafeProp $Draft 'addressing')).Trim()
      style              = ([string](Get-SafeProp $Draft 'style')).Trim()
      configure_zalo     = [bool](Get-SafeProp $Draft 'configure_zalo')
      skip_editor        = [bool](Get-SafeProp $Draft 'skip_editor')
      accept_full_access = [bool](Get-SafeProp $Draft 'accept_full_access')
    }
    $plainJson = $payload | ConvertTo-Json -Depth 4 -Compress
    $plainBytes = [System.Text.Encoding]::UTF8.GetBytes($plainJson)
    $entropyBytes = [System.Text.Encoding]::UTF8.GetBytes("EmTroLy-SetupDraft-v1|$machineId")
    $cipherBytes = [System.Security.Cryptography.ProtectedData]::Protect(
      $plainBytes,
      $entropyBytes,
      [System.Security.Cryptography.DataProtectionScope]::CurrentUser
    )
    $encoded = [Convert]::ToBase64String($cipherBytes)
    $draftDir = Split-Path -Parent $draftFile
    [void][IO.Directory]::CreateDirectory($draftDir)
    $tmpFile = "$draftFile.tmp"
    [IO.File]::WriteAllText($tmpFile, "$encoded`n", [System.Text.Encoding]::ASCII)
    Set-EmTroLyPrivateFileAcl $tmpFile
    Move-Item -LiteralPath $tmpFile -Destination $draftFile -Force
    Set-EmTroLyPrivateFileAcl $draftFile
    return $true
  } catch {
    return $false
  }
}

function Get-EmTroLySavedSetupDraft {
  $draftFile = Get-EmTroLySetupDraftFilePath
  if ([string]::IsNullOrWhiteSpace($draftFile) -or -not (Test-Path -LiteralPath $draftFile -PathType Leaf)) {
    return $null
  }
  try {
    Add-Type -AssemblyName System.Security -ErrorAction SilentlyContinue
    $machineId = Get-EmTroLyMachineBindingId
    $rawCipher = ([IO.File]::ReadAllText($draftFile, [System.Text.Encoding]::ASCII)).Trim()
    if ([string]::IsNullOrWhiteSpace($rawCipher)) { return $null }
    $cipherBytes = [Convert]::FromBase64String($rawCipher)
    $entropyBytes = [System.Text.Encoding]::UTF8.GetBytes("EmTroLy-SetupDraft-v1|$machineId")
    $plainBytes = [System.Security.Cryptography.ProtectedData]::Unprotect(
      $cipherBytes,
      $entropyBytes,
      [System.Security.Cryptography.DataProtectionScope]::CurrentUser
    )
    $obj = [System.Text.Encoding]::UTF8.GetString($plainBytes) | ConvertFrom-Json
    if ($obj -and ([string]$obj.machine -ceq $machineId)) {
      return $obj
    }
  } catch { }
  return $null
}

function Clear-EmTroLySavedSetupDraft {
  $draftFile = Get-EmTroLySetupDraftFilePath
  if ($draftFile -and (Test-Path -LiteralPath $draftFile -PathType Leaf)) {
    Remove-Item -LiteralPath $draftFile -Force -ErrorAction SilentlyContinue
  }
}

function Protect-EmTroLyMachineActivationPayload([string]$ApiKey) {
  Add-Type -AssemblyName System.Security -ErrorAction SilentlyContinue
  $machineId = Get-EmTroLyMachineBindingId
  $payloadJson = (@{
    key         = $ApiKey.Trim()
    machine     = $machineId
    activatedAt = [DateTimeOffset]::UtcNow.ToString('o')
  } | ConvertTo-Json -Compress)
  $plainBytes = [System.Text.Encoding]::UTF8.GetBytes($payloadJson)
  $entropyBytes = [System.Text.Encoding]::UTF8.GetBytes("EmTroLy-Machine-v1|$machineId")
  $cipherBytes = [System.Security.Cryptography.ProtectedData]::Protect(
    $plainBytes,
    $entropyBytes,
    [System.Security.Cryptography.DataProtectionScope]::CurrentUser
  )
  return [Convert]::ToBase64String($cipherBytes)
}

function Unprotect-EmTroLyMachineActivationPayload([string]$Base64Cipher) {
  if ([string]::IsNullOrWhiteSpace($Base64Cipher)) { return '' }
  try {
    Add-Type -AssemblyName System.Security -ErrorAction SilentlyContinue
    $machineId = Get-EmTroLyMachineBindingId
    $cipherBytes = [Convert]::FromBase64String($Base64Cipher.Trim())
    $entropyBytes = [System.Text.Encoding]::UTF8.GetBytes("EmTroLy-Machine-v1|$machineId")
    $plainBytes = [System.Security.Cryptography.ProtectedData]::Unprotect(
      $cipherBytes,
      $entropyBytes,
      [System.Security.Cryptography.DataProtectionScope]::CurrentUser
    )
    $obj = [System.Text.Encoding]::UTF8.GetString($plainBytes) | ConvertFrom-Json
    if ($obj -and ([string]$obj.machine -ceq $machineId) -and (-not [string]::IsNullOrWhiteSpace([string]$obj.key))) {
      return ([string]$obj.key).Trim()
    }
  } catch { }
  return ''
}

function Get-EmTroLySavedLicenseKey {
  if (Test-EmTroLyLicenseSignedOut) { return '' }
  $actFile = Get-EmTroLyActivationFilePath
  if ($actFile -and (Test-Path -LiteralPath $actFile -PathType Leaf)) {
    try {
      $rawCipher = ([IO.File]::ReadAllText($actFile, [System.Text.Encoding]::ASCII)).Trim()
      $unsealed = Unprotect-EmTroLyMachineActivationPayload -Base64Cipher $rawCipher
      if ($unsealed) { return $unsealed }
    } catch { }
  }

  $legacyKey = ''
  if ($env:LOCALAPPDATA) {
    $licFile = Join-Path $env:LOCALAPPDATA 'EmTroLyUI\license.key'
    if (Test-Path -LiteralPath $licFile -PathType Leaf) {
      try {
        $v = ([IO.File]::ReadAllText($licFile, [System.Text.Encoding]::UTF8)).Trim()
        if ($v) { $legacyKey = $v }
      } catch { }
    }
  }
  if (-not $legacyKey -and $env:USERPROFILE) {
    $candRoots = @((Join-Path $env:USERPROFILE 'openclaw'), (Join-Path $env:USERPROFILE '.openclaw-member-emtroly'))
    foreach ($mDir in @(Get-ChildItem -Path $env:USERPROFILE -Directory -Filter '.openclaw-member-*' -Force -ErrorAction SilentlyContinue | Sort-Object LastWriteTimeUtc -Descending)) {
      $candRoots += $mDir.FullName
    }
    $candRoots += (Join-Path $env:USERPROFILE '.openclaw')
    foreach ($cr in @($candRoots | Select-Object -Unique)) {
      $secCand = Join-Path $cr 'member-provider.secret'
      if (Test-Path -LiteralPath $secCand -PathType Leaf) {
        try {
          $vSec = ([IO.File]::ReadAllText($secCand, [System.Text.Encoding]::UTF8)).Trim()
          if ($vSec) { $legacyKey = $vSec; break }
        } catch { }
      }
      $cfgCand = Join-Path $cr 'openclaw.json'
      if (Test-Path -LiteralPath $cfgCand -PathType Leaf) {
        try {
          $cfgObj = (Read-EmTroLySharedUtf8File -Path $cfgCand) | ConvertFrom-Json
          if ($cfgObj -and $cfgObj.models -and $cfgObj.models.providers) {
            foreach ($pProp in @($cfgObj.models.providers.PSObject.Properties)) {
              $prov = $pProp.Value
              if ($prov -and $prov.baseUrl -and ([string]$prov.baseUrl).Trim().TrimEnd('/') -ceq 'https://codex.anhlaptrinh.vn/v1') {
                $inlineKey = ([string]$prov.apiKey).Trim()
                if ($inlineKey -and $inlineKey -notmatch '^\$\{' -and $inlineKey.Length -ge 8) {
                  $legacyKey = $inlineKey
                  break
                }
              }
            }
          }
          if ($legacyKey) { break }
        } catch { }
      }
    }
    if (-not $legacyKey) {
      $uCodexCfg = Join-Path $env:USERPROFILE '.codex\config.toml'
      $uCodexAuth = Join-Path $env:USERPROFILE '.codex\auth.json'
      if ((Test-Path -LiteralPath $uCodexCfg -PathType Leaf) -and (Test-Path -LiteralPath $uCodexAuth -PathType Leaf)) {
        try {
          $tomlTxt = [IO.File]::ReadAllText($uCodexCfg, [System.Text.Encoding]::UTF8)
          if ($tomlTxt -match 'https://codex\.anhlaptrinh\.vn/v1') {
            $uAuthObj = [IO.File]::ReadAllText($uCodexAuth, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
            $vCodex = ([string]$uAuthObj.OPENAI_API_KEY).Trim()
            if ($vCodex) { $legacyKey = $vCodex }
          }
        } catch { }
      }
    }
  }
  if (-not $legacyKey -and $env:LOCALAPPDATA) {
    $authFile = Join-Path $env:LOCALAPPDATA 'EmTroLy\Codex\auth.json'
    if (Test-Path -LiteralPath $authFile -PathType Leaf) {
      try {
        $aObj = [IO.File]::ReadAllText($authFile, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
        $v3 = ([string]$aObj.OPENAI_API_KEY).Trim()
        if ($v3) { $legacyKey = $v3 }
      } catch { }
    }
  }
  if ($legacyKey) {
    try { Save-EmTroLyLicenseKey -ApiKey $legacyKey } catch { }
    return $legacyKey
  }
  return ''
}

function Set-EmTroLyPrivateFileAcl([string]$FilePath) {
  if ([string]::IsNullOrWhiteSpace($FilePath) -or -not (Test-Path -LiteralPath $FilePath -PathType Leaf)) { return }
  try {
    $acl = New-Object System.Security.AccessControl.FileSecurity
    $acl.SetAccessRuleProtection($true, $false)
    $userSid = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $sysSid = New-Object System.Security.Principal.SecurityIdentifier('S-1-5-18')
    foreach ($sid in @($userSid, $sysSid)) {
      $rule = New-Object System.Security.AccessControl.FileSystemAccessRule(
        $sid,
        [System.Security.AccessControl.FileSystemRights]::FullControl,
        [System.Security.AccessControl.AccessControlType]::Allow
      )
      $acl.AddAccessRule($rule)
    }
    [IO.File]::SetAccessControl($FilePath, $acl)
  } catch { }
}

function Save-EmTroLyLicenseKey {
  param(
    [Parameter(Mandatory=$true)][string]$ApiKey,
    [string]$PreviousApiKey = ''
  )
  $cleanKey = Normalize-EmTroLyApiKey $ApiKey
  if ([string]::IsNullOrWhiteSpace($cleanKey)) { return }
  $utf8NoBom = New-Object System.Text.UTF8Encoding($false)

  if ($env:LOCALAPPDATA) {
    $signOutFlag = Get-EmTroLySignedOutFlagPath
    if ($signOutFlag -and (Test-Path -LiteralPath $signOutFlag -PathType Leaf)) {
      Remove-Item -LiteralPath $signOutFlag -Force -ErrorAction SilentlyContinue
    }
    $sealedSaved = $false
    $actFile = Get-EmTroLyActivationFilePath
    if ($actFile) {
      try {
        $actDir = Split-Path -Parent $actFile
        [void][IO.Directory]::CreateDirectory($actDir)
        $sealed = Protect-EmTroLyMachineActivationPayload -ApiKey $cleanKey
        [IO.File]::WriteAllText($actFile, "$sealed`n", [System.Text.Encoding]::ASCII)
        Set-EmTroLyPrivateFileAcl $actFile
        $sealedSaved = $true
      } catch { }
    }

    $uiDir = Join-Path $env:LOCALAPPDATA 'EmTroLyUI'
    $licFile = Join-Path $uiDir 'license.key'
    if ($sealedSaved) {
      # DPAPI machine-bound activation succeeded: remove legacy plaintext license.key to avoid plain key on disk
      if (Test-Path -LiteralPath $licFile -PathType Leaf) {
        Remove-Item -LiteralPath $licFile -Force -ErrorAction SilentlyContinue
      }
    } else {
      try {
        [void][IO.Directory]::CreateDirectory($uiDir)
        [IO.File]::WriteAllText($licFile, "$cleanKey`n", $utf8NoBom)
        Set-EmTroLyPrivateFileAcl $licFile
      } catch { }
    }

    $authFile = Join-Path $env:LOCALAPPDATA 'EmTroLy\Codex\auth.json'
    if (Test-Path -LiteralPath $authFile -PathType Leaf) {
      try {
        $authJson = @{ OPENAI_API_KEY = $cleanKey } | ConvertTo-Json -Compress
        [IO.File]::WriteAllText($authFile, $authJson, $utf8NoBom)
      } catch { }
    }
  }

  $skipHostAppSync = ($env:EMTROLY_SKIP_APP_KEY_SYNC -eq '1')
  if (-not $skipHostAppSync -and $env:USERPROFILE) {
    try {
      $realHostProfile = [Environment]::GetFolderPath('UserProfile')
      $isUnmockedHostProfile = (
        $realHostProfile -and
        ([IO.Path]::GetFullPath($env:USERPROFILE).TrimEnd('\') -ieq [IO.Path]::GetFullPath($realHostProfile).TrimEnd('\'))
      )
      if ($isUnmockedHostProfile) {
        $tempRootFull = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\')
        $localAppFull = if ($env:LOCALAPPDATA) { [IO.Path]::GetFullPath($env:LOCALAPPDATA).TrimEnd('\') } else { '' }
        $localInTemp = ($localAppFull -and $localAppFull.StartsWith($tempRootFull + '\', [System.StringComparison]::OrdinalIgnoreCase))
        if (-not [string]::IsNullOrWhiteSpace($env:EMTROLY_TEST_MACHINE_ID) -or $localInTemp) {
          $skipHostAppSync = $true
        }
      }
    } catch { }
  }

  $prevSecretKey = ($PreviousApiKey | Out-String).Trim()
  if (-not $skipHostAppSync -and $env:USERPROFILE) {
    $secFile = Join-Path $env:USERPROFILE 'openclaw\member-provider.secret'
    if (Test-Path -LiteralPath $secFile -PathType Leaf) {
      try {
        $onDiskPrev = ([IO.File]::ReadAllText($secFile, $utf8NoBom)).Trim()
        if (-not $prevSecretKey) { $prevSecretKey = $onDiskPrev }
        [IO.File]::WriteAllText($secFile, "$cleanKey`n", $utf8NoBom)
        Set-EmTroLyPrivateFileAcl $secFile
      } catch { }
    }
  }

  # Sync video app .env keys that were tracking the previous EmTroLy key (never clobber unrelated custom keys)
  $syncEnvTargets = @()
  if (-not $skipHostAppSync -and $env:LOCALAPPDATA) {
    $syncEnvTargets += @{ Path = (Join-Path $env:LOCALAPPDATA 'EmTroLy\Apps\mc-video\raw-editor\.env'); Key = 'PBAI_CODEX_API_KEY' }
  }
  if (-not $skipHostAppSync -and $env:USERPROFILE) {
    $syncEnvTargets += @{ Path = (Join-Path $env:USERPROFILE 'openclaw\video-factory\.env'); Key = 'TOKEN_CODEX_API_KEY' }
  }
  foreach ($item in $syncEnvTargets) {
    if ($item.Path -and (Test-Path -LiteralPath $item.Path -PathType Leaf)) {
      try {
        $rawLines = @([IO.File]::ReadAllLines($item.Path, $utf8NoBom))
        $changedEnv = $false
        for ($li = 0; $li -lt $rawLines.Count; $li++) {
          $ln = $rawLines[$li]
          if ($ln -match "^\s*$([regex]::Escape($item.Key))\s*=\s*(.*)$") {
            $curVal = $Matches[1].Trim().Trim('"', "'")
            if ([string]::IsNullOrWhiteSpace($curVal) -or $curVal -like 'sk-your*' -or ($prevSecretKey -and $curVal -ceq $prevSecretKey)) {
              if ($curVal -cne $cleanKey) {
                $rawLines[$li] = "$($item.Key)=$cleanKey"
                $changedEnv = $true
              }
            }
          }
        }
        if ($changedEnv) {
          [IO.File]::WriteAllText($item.Path, (($rawLines -join "`n").TrimEnd() + "`n"), $utf8NoBom)
          Set-EmTroLyPrivateFileAcl $item.Path
        }
      } catch { }
    }
  }

  # Update stale legacy User-level TOKEN_CODEX_API_KEY in HKCU\Environment only on real host profile when already present
  if ($env:EMTROLY_SKIP_USER_ENV_SYNC -ne '1' -and $env:USERPROFILE) {
    try {
      $realProfile = [Environment]::GetFolderPath('UserProfile')
      if ($realProfile -and ([IO.Path]::GetFullPath($env:USERPROFILE).TrimEnd('\') -ieq [IO.Path]::GetFullPath($realProfile).TrimEnd('\'))) {
        $existingUserTokenKey = [Environment]::GetEnvironmentVariable('TOKEN_CODEX_API_KEY', 'User')
        if (-not [string]::IsNullOrWhiteSpace($existingUserTokenKey) -and $existingUserTokenKey.Trim() -cne $cleanKey) {
          [Environment]::SetEnvironmentVariable('TOKEN_CODEX_API_KEY', $cleanKey, 'User')
          $env:TOKEN_CODEX_API_KEY = $cleanKey
        }
      }
    } catch { }
  }
}

function Invoke-EmTroLyLicenseSignOut {
  # UI-only license sign-out: keeps running OpenClaw Gateway & installed Codex CLI intact,
  # but forces re-entering a valid codex.anhlaptrinh.vn API token on the app UI (even across restarts).
  if ($env:LOCALAPPDATA) {
    $actFile = Get-EmTroLyActivationFilePath
    if ($actFile -and (Test-Path -LiteralPath $actFile -PathType Leaf)) {
      Remove-Item -LiteralPath $actFile -Force -ErrorAction SilentlyContinue
    }
    $licFile = Join-Path $env:LOCALAPPDATA 'EmTroLyUI\license.key'
    if (Test-Path -LiteralPath $licFile -PathType Leaf) {
      Remove-Item -LiteralPath $licFile -Force -ErrorAction SilentlyContinue
    }
    $flagFile = Get-EmTroLySignedOutFlagPath
    if ($flagFile) {
      try {
        [void][IO.Directory]::CreateDirectory((Split-Path -Parent $flagFile))
        $flagBody = (@{ signedOutAt = [DateTimeOffset]::UtcNow.ToString('o') } | ConvertTo-Json -Compress) + "`n"
        [IO.File]::WriteAllText($flagFile, $flagBody, (New-Object System.Text.UTF8Encoding($false)))
        Set-EmTroLyPrivateFileAcl $flagFile
      } catch { }
    }
    $existingDraft = Get-EmTroLySavedSetupDraft
    if ($existingDraft -and $existingDraft.ai_api_key) {
      $existingDraft.ai_api_key = ''
      [void](Save-EmTroLySetupDraft -Draft $existingDraft)
    }
  }
}

function Test-EmTroLyHasAnyFootprint {
  if ($env:USERPROFILE) {
    if (Test-Path -LiteralPath (Join-Path $env:USERPROFILE 'openclaw')) { return $true }
  }
  if ($env:LOCALAPPDATA) {
    foreach ($rel in @(
      'EmTroLy',
      'MemberInstaller',
      'EmTroLyUI\license.key',
      'AnhLapTrinh\EmTroLy\activation.dat',
      'AnhLapTrinh\EmTroLy\setup-draft.dat',
      'AnhLapTrinh\EmTroLy\assumed-installed.json',
      'AnhLapTrinh\EmTroLy\signed-out.flag'
    )) {
      if (Test-Path -LiteralPath (Join-Path $env:LOCALAPPDATA $rel)) { return $true }
    }
    $ocBin = Join-Path $env:LOCALAPPDATA 'OpenClaw\bin'
    if ((Test-Path -LiteralPath $ocBin -PathType Container) -and
        @(Get-ChildItem -LiteralPath $ocBin -Filter '*.cmd' -File -ErrorAction SilentlyContinue).Count -gt 0) {
      return $true
    }
    $progLocal = Join-Path $env:LOCALAPPDATA 'Programs'
    if ((Test-Path -LiteralPath $progLocal -PathType Container) -and
        @(Get-ChildItem -LiteralPath $progLocal -Directory -Filter 'EmTroLy-Antigravity-IDE-*' -ErrorAction SilentlyContinue).Count -gt 0) {
      return $true
    }
  }
  $deskDir = if ($env:EMTROLY_TEST_DESKTOP_DIR) { $env:EMTROLY_TEST_DESKTOP_DIR } else { [Environment]::GetFolderPath('Desktop') }
  if ($deskDir -and (Test-Path -LiteralPath $deskDir -PathType Container)) {
    foreach ($lnk in @('EmTroLy - Antigravity.lnk', 'Em Tro Ly - Anh Lap Trinh.lnk')) {
      if (Test-Path -LiteralPath (Join-Path $deskDir $lnk) -PathType Leaf) { return $true }
    }
  }
  $progMenu = if ($env:EMTROLY_TEST_PROGRAMS_DIR) { $env:EMTROLY_TEST_PROGRAMS_DIR } else { [Environment]::GetFolderPath('Programs') }
  if ($progMenu -and (Test-Path -LiteralPath $progMenu -PathType Container)) {
    if (Test-Path -LiteralPath (Join-Path $progMenu 'EmTroLy - Antigravity.lnk') -PathType Leaf) { return $true }
    if (Test-Path -LiteralPath (Join-Path $progMenu 'Anh Lap Trinh\Em Tro Ly - Anh Lap Trinh.lnk') -PathType Leaf) { return $true }
  }
  return $false
}

function Get-EmTroLyModularStatus {
  $userHomeRoot = if ($env:EMTROLY_TEST_USERPROFILE) { $env:EMTROLY_TEST_USERPROFILE } elseif ($env:USERPROFILE) { $env:USERPROFILE } else { '' }
  $targetIdeVer = '2.10.0'
  $targetMinProdVer = '1.107.0'
  $targetExtVer = '26.51215.41732'

  $normalizeExtVer = {
    param([string]$Raw)
    $clean = ([string]$Raw).Trim().TrimStart('v', 'V')
    $parts = @($clean -split '\.')
    if ($parts.Count -ge 2) {
      $mInt = 0
      if ([int]::TryParse($parts[1], [ref]$mInt) -and $mInt -ge 50101 -and $mInt -le 51231) {
        $parts[1] = [string]($mInt - 50000)
        return ($parts -join '.')
      }
    }
    return $clean
  }

  $codexInstalled = $false
  $codexCliVer = ''
  $codexNeedsUpgrade = $false
  $codexIsHigher = $false
  $codexDetail = 'Chưa cài đặt — chỉ cần bấm Cài phần này (~20 giây, không cần Telegram)'
  $emBase = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'EmTroLy' } else { '' }
  if (Get-Command -Name 'Find-EmTroLyCodexCli' -ErrorAction Ignore) {
    $cInfo = Find-EmTroLyCodexCli
    if ($cInfo -and $cInfo.PSObject.Properties['Version'] -and $cInfo.Version) {
      $codexCliVer = ([string]$cInfo.Version).Trim()
    }
    $hasCfg = ($emBase -and (Test-Path -LiteralPath (Join-Path $emBase 'Codex\config.toml') -PathType Leaf)) -or
      ($userHomeRoot -and (Test-Path -LiteralPath (Join-Path $userHomeRoot '.codex\config.toml') -PathType Leaf))
    if ($cInfo.Available -and ($cInfo.Source -in @('emtroly', 'extension') -or $hasCfg)) {
      $codexInstalled = $true
      $verSuffix = if ($codexCliVer) { "v$codexCliVer · " } else { '' }
      if ($codexCliVer) {
        $cmpCdx = Compare-EmTroLyVersion -Current (& $normalizeExtVer $codexCliVer) -Target (& $normalizeExtVer $targetExtVer)
        $codexNeedsUpgrade = ($cmpCdx -lt 0)
        $codexIsHigher = ($cmpCdx -gt 0)
      }
      if ($codexNeedsUpgrade) {
        $codexDetail = "Đã cài v$codexCliVer (có bản v$targetExtVer trong Em Trợ Lý — tự nâng cấp khi chạy)"
      } elseif ($codexIsHigher) {
        $codexDetail = "Đã có sẵn v$codexCliVer (cao hơn bản v$targetExtVer — giữ nguyên không cần nâng cấp)"
      } else {
        $codexDetail = "Đã sẵn sàng (${verSuffix}Chuẩn hệ điều hành · lệnh codex)"
      }
    } elseif ($cInfo.Available) {
      $codexInstalled = $true
      $codexDetail = "Đã có trên máy ($($cInfo.Executable))"
    }
  }

  $ideInstalled = $false
  $idePath = ''
  $ideVer = ''
  $ideMarketingVer = ''
  $ideDataFolder = '.antigravity-ide'
  $ideCandidates = @()
  # Prioritize standard OS installation locations (just like manual installation)
  if ($env:LOCALAPPDATA) {
    $progLocal = Join-Path $env:LOCALAPPDATA 'Programs'
    if (Test-Path -LiteralPath $progLocal -PathType Container) {
      $ideCandidates += (Join-Path $progLocal 'Antigravity IDE')
      $ideCandidates += (Join-Path $progLocal 'Antigravity')
    }
  }
  foreach ($pf in @($env:ProgramFiles, ${env:ProgramFiles(x86)})) {
    if ($pf) {
      $ideCandidates += (Join-Path $pf 'Antigravity IDE')
      $ideCandidates += (Join-Path $pf 'Antigravity')
    }
  }
  if ($emBase) {
    $recFile = Join-Path $emBase 'editor-app-path.txt'
    if (Test-Path -LiteralPath $recFile -PathType Leaf) {
      try {
        $recVal = ([IO.File]::ReadAllText($recFile, [System.Text.Encoding]::UTF8)).Trim()
        if ($recVal -and $recVal -notmatch '\\EmTroLy-Antigravity-IDE-') { $ideCandidates += $recVal }
      } catch { }
    }
  }
  foreach ($candDir in @($ideCandidates | Select-Object -Unique)) {
    if (-not $candDir -or -not (Test-Path -LiteralPath $candDir -PathType Container)) { continue }
    $prodJson = Join-Path $candDir 'resources\app\product.json'
    $exeA = Join-Path $candDir 'Antigravity IDE.exe'
    $exeB = Join-Path $candDir 'Antigravity.exe'
    if ((Test-Path -LiteralPath $prodJson -PathType Leaf) -and ((Test-Path -LiteralPath $exeA -PathType Leaf) -or (Test-Path -LiteralPath $exeB -PathType Leaf))) {
      try {
        $prod = [IO.File]::ReadAllText($prodJson, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
        if ($prod.applicationName -in @('antigravity-ide', 'antigravity')) {
          $ideInstalled = $true
          $idePath = $candDir
          $ideVer = [string]$prod.version
          $ideMarketingVer = if ($prod.PSObject.Properties['ideVersion'] -and $prod.ideVersion) { ([string]$prod.ideVersion).Trim() } else { '' }
          if ($prod.PSObject.Properties['dataFolderName'] -and -not [string]::IsNullOrWhiteSpace([string]$prod.dataFolderName)) {
            $ideDataFolder = ([string]$prod.dataFolderName).Trim()
          }
          break
        }
      } catch { }
    }
  }

  $ideNeedsUpgrade = $false
  $ideIsHigher = $false
  if ($ideInstalled) {
    $cmpIde = if ($ideMarketingVer) {
      Compare-EmTroLyVersion -Current $ideMarketingVer -Target $targetIdeVer
    } else {
      Compare-EmTroLyVersion -Current $ideVer -Target $targetMinProdVer
    }
    $ideNeedsUpgrade = ($cmpIde -lt 0)
    $ideIsHigher = ($cmpIde -gt 0)
  }

  $agyCliExe = if ($userHomeRoot) { Join-Path $userHomeRoot '.gemini\bin\agy.exe' } else { '' }
  $hasAgyCli = ($agyCliExe -and (Test-Path -LiteralPath $agyCliExe -PathType Leaf) -and ((Get-Item -LiteralPath $agyCliExe).Length -gt 0))
  $agyCliVer = ''
  if ($hasAgyCli) {
    $agySidecarPath = Join-Path $userHomeRoot '.gemini\bin\agy.version.json'
    if (Test-Path -LiteralPath $agySidecarPath -PathType Leaf) {
      try {
        $scObj = [IO.File]::ReadAllText($agySidecarPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
        if ($scObj -and $scObj.version) { $agyCliVer = [string]$scObj.version }
      } catch { }
    }
  }
  $agyCliDetail = if ($hasAgyCli) {
    if ($agyCliVer) {
      "Đã sẵn sàng (v$agyCliVer · .gemini\bin\agy.exe — mở IDE ổn định)"
    } else {
      "Đã sẵn sàng (.gemini\bin\agy.exe — bấm Cập nhật bổ sung nếu cần nâng bản mới)"
    }
  } else {
    "Chưa có (.gemini\bin\agy.exe, ~234 MB) — bấm 'Cập nhật bổ sung' để sửa lỗi mở IDE trắng màn hình"
  }
  $dispIdeLabel = if ($ideMarketingVer) { $ideMarketingVer } else { $ideVer }
  $ideDetail = if ($ideInstalled) {
    if ($ideNeedsUpgrade) {
      "Đã cài v$dispIdeLabel (cũ hơn bản v$targetIdeVer trong Em Trợ Lý — sẽ nâng cấp tại chỗ)"
    } elseif ($ideIsHigher) {
      "Đã có sẵn v$dispIdeLabel (cao hơn bản v$targetIdeVer — giữ nguyên không cần nâng cấp)"
    } elseif (-not $hasAgyCli) {
      "Đã cài v$dispIdeLabel (thiếu runtime CLI agy.exe — cập nhật mục bổ sung ngay bên dưới)"
    } elseif ($env:LOCALAPPDATA -and $idePath.StartsWith($env:LOCALAPPDATA, [StringComparison]::OrdinalIgnoreCase)) {
      $relIde = '%LOCALAPPDATA%' + $idePath.Substring($env:LOCALAPPDATA.Length)
      "Đã cài đặt chuẩn (v$dispIdeLabel · $relIde)"
    } else {
      "Đã cài đặt chuẩn (v$dispIdeLabel · $idePath)"
    }
  } else {
    "Chưa cài đặt — tự tải và cài đặt Antigravity IDE v$targetIdeVer chuẩn như cài tay trên máy"
  }

  $extInstalled = $false
  $extVer = ''
  $extNeedsUpgrade = $false
  $extIsHigher = $false
  $extSearchDirs = @()
  if ($userHomeRoot) {
    $extSearchDirs += (Join-Path $userHomeRoot ($ideDataFolder + '\extensions'))
    $extSearchDirs += (Join-Path $userHomeRoot '.antigravity-ide\extensions')
    $extSearchDirs += (Join-Path $userHomeRoot '.antigravity\extensions')
  }
  foreach ($extRoot in @($extSearchDirs | Select-Object -Unique)) {
    if (-not $extRoot -or -not (Test-Path -LiteralPath $extRoot -PathType Container)) { continue }
    foreach ($ed in @(Get-ChildItem -LiteralPath $extRoot -Directory -Filter 'openai.chatgpt-*' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending)) {
      $pkgPath = Join-Path $ed.FullName 'package.json'
      $binPath = Join-Path $ed.FullName 'bin\windows-x86_64\codex.exe'
      if ((Test-Path -LiteralPath $pkgPath -PathType Leaf) -and (Test-Path -LiteralPath $binPath -PathType Leaf)) {
        try {
          $pkg = [IO.File]::ReadAllText($pkgPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
          if ($pkg.publisher -eq 'openai' -and $pkg.name -eq 'chatgpt') {
            $candVer = ([string]$pkg.version).Trim()
            if (-not $extInstalled -or ($candVer -and (Compare-EmTroLyVersion -Current (& $normalizeExtVer $candVer) -Target (& $normalizeExtVer $extVer)) -gt 0)) {
              $extInstalled = $true
              $extVer = $candVer
            }
          }
        } catch { }
      }
    }
  }
  if ($extInstalled -and $extVer) {
    $cmpExt = Compare-EmTroLyVersion -Current (& $normalizeExtVer $extVer) -Target (& $normalizeExtVer $targetExtVer)
    $extNeedsUpgrade = ($cmpExt -lt 0)
    $extIsHigher = ($cmpExt -gt 0)
  }
  $extDetail = if ($extInstalled) {
    if ($extNeedsUpgrade) {
      "Đã cài v$extVer (cũ hơn bản v$targetExtVer — sẽ nâng cấp tại chỗ trong Antigravity IDE)"
    } elseif ($extIsHigher) {
      "Đã có sẵn v$extVer (cao hơn bản v$targetExtVer — giữ nguyên không cần nâng cấp)"
    } else {
      "Đã cài đặt chuẩn (v$extVer · dùng trực tiếp trong Antigravity IDE)"
    }
  } else {
    'Chưa cài đặt — cài tiện ích Codex trực tiếp vào Antigravity IDE chuẩn trên máy'
  }

  $ocState = if (Get-Command -Name 'Get-EmTroLyInstalledState' -ErrorAction Ignore) { Get-EmTroLyInstalledState } else { $null }
  $ocVerInfo = if (Get-Command -Name 'Get-EmTroLyOpenClawVersionInfo' -ErrorAction Ignore) {
    Get-EmTroLyOpenClawVersionInfo -OpenClawRoot $(if ($ocState) { [string]$ocState.Root } else { '' })
  } else { $null }
  $ocInstalled = ($ocState -and [bool]$ocState.OpenClawInstalled) -or ($ocVerInfo -and [bool]$ocVerInfo.Installed)
  $zaloInstalled = ($ocState -and [bool]$ocState.ZaloInstalled)
  $ocCurVer = if ($ocVerInfo) { [string]$ocVerInfo.InstalledVersion } else { '' }
  $ocTargetVer = if ($ocVerInfo) { [string]$ocVerInfo.TargetVersion } else { '2026.12.12' }
  $ocNeedsUpgrade = ($ocInstalled -and $ocVerInfo -and [bool]$ocVerInfo.NeedsUpgrade)
  $ocIsHigher = ($ocInstalled -and $ocVerInfo -and $ocVerInfo.PSObject.Properties['IsHigherVersion'] -and [bool]$ocVerInfo.IsHigherVersion)
  $ocDetail = if ($ocInstalled) {
    $zTxt = if ($zaloInstalled) { 'Có Zalo QR' } else { 'Không kèm Zalo' }
    if ($ocNeedsUpgrade) {
      "Đã cài v$ocCurVer (có bản v$ocTargetVer trong Em Trợ Lý — bấm Nâng cấp để cập nhật giữ nguyên dữ liệu)"
    } elseif ($ocIsHigher) {
      "Đã có sẵn v$ocCurVer (cao hơn bản v$ocTargetVer — giữ nguyên không cần nâng cấp)"
    } elseif ($ocState -and $ocState.OpenClawInstalled -and $ocCurVer) {
      "Đã cài đặt v$ocCurVer ($($ocState.AssistantName) · Cổng $($ocState.GatewayPort) · $zTxt)"
    } elseif ($ocCurVer) {
      "Đã có sẵn OpenClaw v$ocCurVer trên máy (giữ nguyên không cài đè)"
    } else {
      "Đã cài đặt ($($ocState.AssistantName) · Cổng $($ocState.GatewayPort) · $zTxt)"
    }
  } else {
    "Chưa cài đặt — cài Node.js, Python, FFmpeg, OpenClaw $ocTargetVer & Gateway"
  }

  return [pscustomobject]@{
    CodexCliInstalled         = $codexInstalled
    CodexCliVersion           = $codexCliVer
    CodexCliNeedsUpgrade      = [bool]$codexNeedsUpgrade
    CodexCliIsHigher          = [bool]$codexIsHigher
    CodexCliDetail            = $codexDetail
    AntigravityInstalled      = $ideInstalled
    AntigravityPath           = $idePath
    AntigravityIdeVersion     = $(if ($ideMarketingVer) { $ideMarketingVer } else { $ideVer })
    AntigravityProductVersion = $ideVer
    AntigravityTargetVersion  = $targetIdeVer
    AntigravityNeedsUpgrade   = [bool]$ideNeedsUpgrade
    AntigravityIsHigher       = [bool]$ideIsHigher
    AntigravityDetail         = $ideDetail
    AntigravityCliReady       = [bool]$hasAgyCli
    AntigravityCliVersion     = $agyCliVer
    AntigravityCliDetail      = $agyCliDetail
    CodexExtensionInstalled   = $extInstalled
    CodexExtensionVersion     = $extVer
    CodexExtensionTargetVersion = $targetExtVer
    CodexExtensionNeedsUpgrade = [bool]$extNeedsUpgrade
    CodexExtensionIsHigher    = [bool]$extIsHigher
    CodexExtensionDetail      = $extDetail
    OpenClawInstalled         = $ocInstalled
    OpenClawInstalledVersion  = $ocCurVer
    OpenClawTargetVersion     = $ocTargetVer
    OpenClawNeedsUpgrade      = [bool]$ocNeedsUpgrade
    OpenClawIsHigher          = [bool]$ocIsHigher
    ZaloInstalled             = $zaloInstalled
    OpenClawDetail            = $ocDetail
  }
}

function Invoke-EmTroLyRevokeLockdown {
  if ($env:LOCALAPPDATA) {
    $actFile = Get-EmTroLyActivationFilePath
    if ($actFile) {
      Remove-Item -LiteralPath $actFile -Force -ErrorAction SilentlyContinue
    }
    $licFile = Join-Path $env:LOCALAPPDATA 'EmTroLyUI\license.key'
    Remove-Item -LiteralPath $licFile -Force -ErrorAction SilentlyContinue
  }
  if ($env:USERPROFILE) {
    $instLauncher = Join-Path $env:USERPROFILE 'openclaw\openclaw-instance.ps1'
    if (Test-Path -LiteralPath $instLauncher -PathType Leaf) {
      try {
        $psExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        if (Test-Path -LiteralPath $psExe -PathType Leaf) {
          $psi = New-Object System.Diagnostics.ProcessStartInfo
          $psi.FileName = $psExe
          $psi.Arguments = '-NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $instLauncher + '" gateway stop'
          $psi.UseShellExecute = $false
          $psi.CreateNoWindow = $true
          $psi.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
          [void][System.Diagnostics.Process]::Start($psi)
        }
      } catch { }
    }
  }
}

function Test-EmTroLyPinnedLetsEncryptChain {
  param(
    $Certificate,
    $Chain,
    [System.Net.Security.SslPolicyErrors]$SslPolicyErrors
  )
  if ($SslPolicyErrors -eq [System.Net.Security.SslPolicyErrors]::None) { return $true }
  # Never bypass missing certificate or hostname mismatch!
  if (($SslPolicyErrors -band [System.Net.Security.SslPolicyErrors]::RemoteCertificateNotAvailable) -ne 0 -or
      ($SslPolicyErrors -band [System.Net.Security.SslPolicyErrors]::RemoteCertificateNameMismatch) -ne 0) {
    return $false
  }
  if (-not $Certificate) { return $false }

  # Official public Let's Encrypt ISRG Root X1 DER (valid 2015..2035, SHA-256: 96BCEC06264976F37460779ACF28C5A7CFE8A3C0AAE11A8FFCEE05C0BDDF08C6)
  # Handles Ghost Windows 10 / LTSC laptops where Windows Automatic Root Update is disabled or ISP blocks port-80 CRL (lencr.org).
  $isrgRootX1B64 = 'MIIFazCCA1OgAwIBAgIRAIIQz7DSQONZRGPgu2OCiwAwDQYJKoZIhvcNAQELBQAwTzELMAkGA1UEBhMCVVMxKTAnBgNVBAoTIEludGVybmV0IFNlY3VyaXR5IFJlc2VhcmNoIEdyb3VwMRUwEwYDVQQDEwxJU1JHIFJvb3QgWDEwHhcNMTUwNjA0MTEwNDM4WhcNMzUwNjA0MTEwNDM4WjBPMQswCQYDVQQGEwJVUzEpMCcGA1UEChMgSW50ZXJuZXQgU2VjdXJpdHkgUmVzZWFyY2ggR3JvdXAxFTATBgNVBAMTDElTUkcgUm9vdCBYMTCCAiIwDQYJKoZIhvcNAQEBBQADggIPADCCAgoCggIBAK3oJHP0FDfzm54rVygch77ct984kIxuPOZXoHj3dcKi/vVqbvYATyjb3miGbESTtrFj/RQSa78f0uoxmyF+0TM8ukj13Xnfs7j/EvEhmkvBioZxaUpmZmyPfjxwv60pIgbz5MDmgK7iS4+3mX6UA5/TR5d8mUgjU+g4rk8Kb4Mu0UlXjIB0ttov0DiNewNwIRt18jA8+o+u3dpjq+sWT8KOEUt+zwvo/7V3LvSye0rgTBIlDHCNAymg4VMk7BPZ7hm/ELNKjD+Jo2FR3qyHB5T0Y3HsLuJvW5iB4YlcNHlsdu87kGJ55tukmi8mxdAQ4Q7e2RCOFvu396j3x+UCB5iPNgiV5+I3lg02dZ77DnKxHZu8A/lJBdiB3QW0KtZB6awBdpUKD9jf1b0SHzUvKBds0pjBqAlkd25HN7rOrFleaJ1/ctaJxQZBKT5ZPt0m9STJEadao0xAH0ahmbWnOlFuhjuefXKnEgV4We0+UXgVCwOPjdAvBbI+e0ocS3MFEvzG6uBQE3xDk3SzynTnjh8BCNAw1FtxNrQHusEwMFxIt4I7mKZ9YIqioymCzLq9gwQbooMDQaHWBfEbwrbwqHyGO0aoSCqI3Haadr8faqU9GY/rOPNk3sgrDQoo//fb4hVC1CLQJ13hef4Y53CIrU7m2Ys6xt0nUW7/vGT1M0NPAgMBAAGjQjBAMA4GA1UdDwEB/wQEAwIBBjAPBgNVHRMBAf8EBTADAQH/MB0GA1UdDgQWBBR5tFnme7bl5AFzgAiIyBpY9umbbjANBgkqhkiG9w0BAQsFAAOCAgEAVR9YqbyyqFDQDLHYGmkgJykIrGF1XIpu+ILlaS/V9lZLubhzEFnTIZd+50xx+7LSYK05qAvqFyFWhfFQDlnrzuBZ6brJFe+GnY+EgPbk6ZGQ3BebYhtF8GaV0nxvwuo77x/Py9auJ/GpsMiu/X1+mvoiBOv/2X/qkSsisRcOj/KKNFtY2PwByVS5uCbMiogziUwthDyC3+6WVwW6LLv3xLfHTjuCvjHIInNzktHCgKQ5ORAzI4JMPJ+GslWYHb4phowim57iaztXOoJwTdwJx4nLCgdNbOhdjsnvzqvHu7UrTkXWStAmzOVyyghqpZXjFaH3pO3JLF+l+/+sKAIuvtd7u+Nxe5AW0wdeRlN8NwdCjNPElpzVmbUq4JUagEiuTDkHzsxHpFKVK7q4+63SM1N95R1NbdWhscdCb+ZAJzVcoyi3B43njTOQ5yOf+1CceWxG1bQVs5ZufpsMljq4Ui0/1lvh+wjChP4kqKOJ2qxq4RgqsahDYVvTH9w7jXbyLeiNdd8XM2w9U/t7y0Ff/9yi0GE44Za4rF2LN9d11TPAmRGunUHBcnWEvgJBQl9nJEiU0Zsnvgc/ubhPgXRR4Xq37Z0j4r7g1SgEEzwxA57demyPxgcYxn/eR44/KJ4EBs+lVDR3veyJm+kXQ99b21/+jh5Xos1AnX5iItreGCc='
  $pinnedRootSha256 = @(
    '96BCEC06264976F37460779ACF28C5A7CFE8A3C0AAE11A8FFCEE05C0BDDF08C6', # ISRG Root X1
    '69729B8E15A86EFC177A57AFB7171DFC64ADD28C2FCA8CF1507E34453CCB1470', # ISRG Root X2 (self-signed)
    'EE5F7ABD6981BB0255632CD8F49283451B4B18844D12040B44EE00F07B8FE2C6', # ISRG Root X2 (cross-signed by X1)
    '0FC0901CCA2BAE9E9FDBB02D50D02F1094F7B36672086991B9E897626DC485F0'  # ISRG Root YE
  )

  $customChain = $null
  $sha256 = $null
  try {
    $leafCert2 = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2($Certificate)
    $isrgCert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2(,[Convert]::FromBase64String($isrgRootX1B64))
    $customChain = New-Object System.Security.Cryptography.X509Certificates.X509Chain
    $customChain.ChainPolicy.RevocationMode = [System.Security.Cryptography.X509Certificates.X509RevocationMode]::NoCheck
    $customChain.ChainPolicy.VerificationFlags = [System.Security.Cryptography.X509Certificates.X509VerificationFlags]::AllowUnknownCertificateAuthority
    [void]$customChain.ChainPolicy.ExtraStore.Add($isrgCert)
    if ($Chain -and $Chain.ChainElements) {
      for ($idx = 1; $idx -lt $Chain.ChainElements.Count; $idx++) {
        [void]$customChain.ChainPolicy.ExtraStore.Add($Chain.ChainElements[$idx].Certificate)
      }
    }
    if (-not $customChain.Build($leafCert2) -or $customChain.ChainElements.Count -lt 2) {
      return $false
    }
    foreach ($st in @($customChain.ChainStatus)) {
      if ($st.Status -ne [System.Security.Cryptography.X509Certificates.X509ChainStatusFlags]::NoError -and
          $st.Status -ne [System.Security.Cryptography.X509Certificates.X509ChainStatusFlags]::UntrustedRoot) {
        return $false
      }
    }
    $sha256 = [System.Security.Cryptography.SHA256]::Create()
    for ($eIdx = $customChain.ChainElements.Count - 1; $eIdx -ge 1; $eIdx--) {
      $candCert = $customChain.ChainElements[$eIdx].Certificate
      $hashHex = ([BitConverter]::ToString($sha256.ComputeHash($candCert.RawData))).Replace('-', '')
      if ($pinnedRootSha256 -contains $hashHex) {
        return $true
      }
    }
    return $false
  } catch {
    return $false
  } finally {
    if ($null -ne $sha256) { try { $sha256.Dispose() } catch { } }
    if ($null -ne $customChain) { try { $customChain.Reset() } catch { } }
  }
}

function Resolve-EmTroLyPublicIpv4Fallback {
  param([string]$HostName = 'codex.anhlaptrinh.vn')
  if ([string]::IsNullOrWhiteSpace($HostName)) { return '' }
  $isValidPublicV4 = {
    param([string]$Ip)
    if ([string]::IsNullOrWhiteSpace($Ip) -or $Ip -notmatch '^\d{1,3}(\.\d{1,3}){3}$') { return $false }
    if ($Ip -match '^(0\.|127\.|10\.|192\.168\.|169\.254\.|172\.(1[6-9]|2[0-9]|3[0-1])\.)') { return $false }
    return $true
  }
  # 1. Try built-in Windows DnsClient directly against 1.1.1.1 / 8.8.8.8 (bypasses poisoned ISP router DNS)
  if (Get-Command -Name 'Resolve-DnsName' -ErrorAction Ignore) {
    foreach ($dnsSrv in @('1.1.1.1', '8.8.8.8')) {
      try {
        $recs = @(Resolve-DnsName -Name $HostName -Type A -Server $dnsSrv -DnsOnly -QuickTimeout -ErrorAction Stop)
        foreach ($r in $recs) {
          $candIp = ([string]$r.IPAddress).Trim()
          if (& $isValidPublicV4 $candIp) { return $candIp }
        }
      } catch { }
    }
  }
  # 2. Fallback DNS-over-HTTPS (port 443) if UDP port 53 is intercepted by router/firewall
  foreach ($dohUrl in @(
    "https://1.1.1.1/dns-query?name=$([uri]::EscapeDataString($HostName))&type=A",
    "https://8.8.8.8/resolve?name=$([uri]::EscapeDataString($HostName))&type=A"
  )) {
    $dohResp = $null
    try {
      $dohReq = [System.Net.HttpWebRequest][System.Net.WebRequest]::Create($dohUrl)
      $dohReq.Method = 'GET'
      $dohReq.Accept = 'application/dns-json'
      $dohReq.UserAgent = 'AnhLapTrinh-EmTroLy/1.0'
      $dohReq.Proxy = $null
      $dohReq.Timeout = 4000
      $dohReq.ReadWriteTimeout = 4000
      $dohResp = [System.Net.HttpWebResponse]$dohReq.GetResponse()
      $sr = New-Object System.IO.StreamReader($dohResp.GetResponseStream(), [System.Text.Encoding]::UTF8)
      $dohObj = ($sr.ReadToEnd()) | ConvertFrom-Json
      $sr.Close()
      foreach ($ans in @($dohObj.Answer)) {
        if ([int]$ans.type -eq 1 -and (& $isValidPublicV4 ([string]$ans.data).Trim())) {
          return ([string]$ans.data).Trim()
        }
      }
    } catch { } finally {
      if ($null -ne $dohResp) { try { $dohResp.Close() } catch { } }
    }
  }
  return ''
}

function Invoke-EmTroLyDirectTlsModelsProbe {
  param(
    [string]$TargetHost = 'codex.anhlaptrinh.vn',
    [string]$PathAndQuery = '/v1/models',
    [string]$ApiKey = '',
    [string]$ResolvedIpv4 = ''
  )
  $connectTarget = if (-not [string]::IsNullOrWhiteSpace($ResolvedIpv4)) { $ResolvedIpv4.Trim() } else { $TargetHost }
  $tcp = $null
  $ssl = $null
  try {
    $tcp = New-Object System.Net.Sockets.TcpClient
    $iar = $tcp.BeginConnect($connectTarget, 443, $null, $null)
    if (-not $iar.AsyncWaitHandle.WaitOne(7000, $false)) {
      return $null
    }
    $tcp.EndConnect($iar)
    $tcp.ReceiveTimeout = 8000
    $tcp.SendTimeout = 8000

    $ssl = New-Object System.Net.Security.SslStream($tcp.GetStream(), $false, {
      param($sender, $cert, $chain, $sslErr)
      # Enforce strict hostname match against $TargetHost even when connecting via $ResolvedIpv4!
      $errWithoutChain = $sslErr -band (-bnot [System.Net.Security.SslPolicyErrors]::RemoteCertificateChainErrors)
      if ($errWithoutChain -ne [System.Net.Security.SslPolicyErrors]::None) {
        return $false
      }
      return (Test-EmTroLyPinnedLetsEncryptChain -Certificate $cert -Chain $chain -SslPolicyErrors $sslErr)
    })

    $protoMask = [System.Security.Authentication.SslProtocols]::Tls12
    try { $protoMask = $protoMask -bor [System.Security.Authentication.SslProtocols]12288 } catch { }
    $ssl.AuthenticateAsClient($TargetHost, $null, $protoMask, $false)

    $reqLines = (
      "GET $PathAndQuery HTTP/1.1`r`n" +
      "Host: $TargetHost`r`n" +
      "Authorization: Bearer $ApiKey`r`n" +
      "Accept: application/json`r`n" +
      "Accept-Encoding: identity`r`n" +
      "User-Agent: AnhLapTrinh-EmTroLy/1.0`r`n" +
      "Connection: close`r`n`r`n"
    )
    $reqBytes = [System.Text.Encoding]::ASCII.GetBytes($reqLines)
    $ssl.Write($reqBytes, 0, $reqBytes.Length)
    $ssl.Flush()

    $ms = New-Object System.IO.MemoryStream
    $buf = New-Object byte[] 16384
    while ($true) {
      $read = $ssl.Read($buf, 0, $buf.Length)
      if ($read -le 0) { break }
      $ms.Write($buf, 0, $read)
      if ($ms.Length -gt 4194304) { break }
    }
    $rawAll = [System.Text.Encoding]::UTF8.GetString($ms.ToArray())
    $sepIdx = $rawAll.IndexOf("`r`n`r`n")
    if ($sepIdx -lt 0) { return $null }
    $rawHeaders = $rawAll.Substring(0, $sepIdx)
    $rawBody = $rawAll.Substring($sepIdx + 4)

    $statusMatch = [regex]::Match($rawHeaders, '^HTTP/\d\.\d\s+(\d{3})\b')
    $code = if ($statusMatch.Success) { [int]$statusMatch.Groups[1].Value } else { 0 }

    # Decode HTTP/1.1 chunked transfer-encoding if present
    if ($rawHeaders -match '(?im)^Transfer-Encoding:\s*chunked\b') {
      $decodedSb = New-Object System.Text.StringBuilder
      $pos = 0
      while ($pos -lt $rawBody.Length) {
        $lineEnd = $rawBody.IndexOf("`r`n", $pos)
        if ($lineEnd -lt 0) { break }
        $hexLen = ($rawBody.Substring($pos, $lineEnd - $pos) -split ';')[0].Trim()
        $chunkLen = 0
        try { $chunkLen = [Convert]::ToInt32($hexLen, 16) } catch { break }
        if ($chunkLen -le 0) { break }
        $dataStart = $lineEnd + 2
        if ($dataStart + $chunkLen -gt $rawBody.Length) {
          [void]$decodedSb.Append($rawBody.Substring($dataStart))
          break
        }
        [void]$decodedSb.Append($rawBody.Substring($dataStart, $chunkLen))
        $pos = $dataStart + $chunkLen + 2
      }
      $rawBody = $decodedSb.ToString()
    }

    return [pscustomobject]@{
      StatusCode = $code
      Headers    = $rawHeaders
      Body       = $rawBody.Trim()
    }
  } catch {
    return $null
  } finally {
    if ($null -ne $ssl) { try { $ssl.Close(); $ssl.Dispose() } catch { } }
    if ($null -ne $tcp) { try { $tcp.Close() } catch { } }
  }
}

function Invoke-EmTroLyCurlModelsProbe {
  param(
    [string]$ModelsUrl,
    [string]$ApiKey,
    [bool]$BypassProxy = $true,
    [string]$ResolveHost = '',
    [string]$ResolveIpv4 = ''
  )
  $curlExe = if ($env:SystemRoot) { Join-Path $env:SystemRoot 'System32\curl.exe' } else { '' }
  if (-not $curlExe -or -not (Test-Path -LiteralPath $curlExe -PathType Leaf)) {
    return $null
  }
  $hdrFile = Join-Path $env:TEMP ('emtroly-lic-hdr-' + [guid]::NewGuid().ToString('N') + '.txt')
  $prevEap = $ErrorActionPreference
  try {
    $hdrLines = "Authorization: Bearer $ApiKey`nAccept: application/json`nUser-Agent: AnhLapTrinh-EmTroLy/1.0`n"
    [IO.File]::WriteAllText($hdrFile, $hdrLines, (New-Object System.Text.UTF8Encoding($false)))
    if (Get-Command -Name 'Set-EmTroLyPrivateFileAcl' -ErrorAction Ignore) {
      Set-EmTroLyPrivateFileAcl $hdrFile
    }
    $cArgs = @(
      '--silent', '--show-error', '--ipv4', '--ssl-revoke-best-effort',
      '--max-redirs', '0', '--connect-timeout', '7', '--max-time', '12',
      '--header', "@$hdrFile",
      '--write-out', "`n__EMTROLY_HTTP_CODE__:%{http_code}"
    )
    if ($BypassProxy) {
      $cArgs += @('--noproxy', '*')
    }
    if (-not [string]::IsNullOrWhiteSpace($ResolveHost) -and -not [string]::IsNullOrWhiteSpace($ResolveIpv4)) {
      $cArgs += @('--resolve', "${ResolveHost}:443:${ResolveIpv4}")
    }
    $cArgs += $ModelsUrl
    $ErrorActionPreference = 'Continue'
    $rawOut = (& $curlExe @cArgs 2>&1 | Out-String)
    $cExit = $LASTEXITCODE
    $httpCode = 0
    $bodyText = $rawOut
    $mCode = [regex]::Match($rawOut, '(?m)__EMTROLY_HTTP_CODE__:(\d{3})\s*$')
    if ($mCode.Success) {
      $httpCode = [int]$mCode.Groups[1].Value
      $bodyText = $rawOut.Substring(0, $mCode.Index).Trim()
    }
    return [pscustomobject]@{
      ExitCode   = $cExit
      StatusCode = $httpCode
      Body       = $bodyText
    }
  } catch {
    return $null
  } finally {
    $ErrorActionPreference = $prevEap
    if (Test-Path -LiteralPath $hdrFile -PathType Leaf) {
      Remove-Item -LiteralPath $hdrFile -Force -ErrorAction SilentlyContinue
    }
  }
}

function Test-EmTroLyLicenseKey {
  param(
    [string]$ApiKey = '',
    [string]$AuthorityBaseUrl = ''
  )
  $ProgressPreference = 'SilentlyContinue'
  if (Get-Command -Name 'Set-EmTroLyTlsSecurityProtocol' -ErrorAction Ignore) {
    Set-EmTroLyTlsSecurityProtocol
  } else {
    try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]3072 -bor [Net.SecurityProtocolType]12288 }
    catch { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 }
  }
  $trimmedKey = if (Get-Command -Name 'Normalize-EmTroLyApiKey' -ErrorAction Ignore) {
    Normalize-EmTroLyApiKey $ApiKey
  } elseif ($null -ne $ApiKey) {
    $ApiKey.Trim()
  } else { '' }
  if ([string]::IsNullOrWhiteSpace($trimmedKey)) {
    return [pscustomobject]@{
      Valid        = $false
      Revoked      = $false
      NetworkError = $false
      Models       = @()
      Message      = 'Vui lòng nhập Khóa kích hoạt (Provider API Key) do Anh Lập Trình cấp.'
    }
  }
  if ($trimmedKey -match '[^\x21-\x7E]') {
    return [pscustomobject]@{
      Valid        = $false
      Revoked      = $true
      NetworkError = $false
      Models       = @()
      Message      = 'Khóa kích hoạt chứa ký tự lạ không hợp lệ. Vui lòng sao chép lại đúng mã sk-... trên codex.anhlaptrinh.vn.'
    }
  }

  $targetBase = if (-not [string]::IsNullOrWhiteSpace($AuthorityBaseUrl)) {
    $AuthorityBaseUrl.Trim().TrimEnd('/')
  } elseif (-not [string]::IsNullOrWhiteSpace($env:EMTROLY_LICENSE_API_BASE)) {
    $env:EMTROLY_LICENSE_API_BASE.Trim().TrimEnd('/')
  } else {
    'https://codex.anhlaptrinh.vn/v1'
  }

  $isTestLocal = (-not [string]::IsNullOrWhiteSpace($env:EMTROLY_LICENSE_API_BASE)) -and ($targetBase -match '^http://127\.0\.0\.1:\d+')
  if (-not $isTestLocal -and $targetBase -cne 'https://codex.anhlaptrinh.vn/v1') {
    return [pscustomobject]@{
      Valid        = $false
      Revoked      = $true
      NetworkError = $false
      Models       = @()
      Message      = 'Chỉ chấp nhận khóa bản quyền chính thức từ máy chủ codex.anhlaptrinh.vn.'
    }
  }

  $modelsUrl = "$targetBase/models"
  $irmCmd = Get-Command -Name 'Invoke-RestMethod' -ErrorAction Ignore
  $isMockedIrm = ($irmCmd -and $irmCmd.CommandType -eq 'Function')

  if ($isMockedIrm) {
    try {
      $headers = @{ Authorization = "Bearer $trimmedKey"; Accept = 'application/json'; 'User-Agent' = 'AnhLapTrinh-EmTroLy/1.0' }
      $resp = Invoke-RestMethod -UseBasicParsing -Method Get -Uri $modelsUrl -Headers $headers -TimeoutSec 12 -MaximumRedirection 0
      $ids = @($resp.data | ForEach-Object { [string]$_.id } | Where-Object { $_ })
      if ($ids.Count -eq 0) {
        return [pscustomobject]@{
          Valid        = $false
          Revoked      = $true
          NetworkError = $false
          Models       = @()
          Message      = 'Khóa kích hoạt chưa được cấp quyền mô hình trên hệ thống Anh Lập Trình.'
        }
      }
      return [pscustomobject]@{
        Valid        = $true
        Revoked      = $false
        NetworkError = $false
        Models       = $ids
        Message      = 'Đã xác thực bản quyền thành công trên hệ thống Anh Lập Trình.'
      }
    } catch {
      $statusCode = 0
      try { if ($_.Exception.Response -and $_.Exception.Response.StatusCode) { $statusCode = [int]$_.Exception.Response.StatusCode } } catch { }
      if ($statusCode -in @(401, 403)) {
        return [pscustomobject]@{
          Valid        = $false
          Revoked      = $true
          NetworkError = $false
          Models       = @()
          Message      = 'Khóa kích hoạt không hợp lệ hoặc đã bị thu hồi quyền sử dụng. Vui lòng liên hệ Anh Lập Trình.'
        }
      }
      return [pscustomobject]@{
        Valid        = $false
        Revoked      = $false
        NetworkError = $true
        Models       = @()
        Message      = 'Không kết nối được máy chủ xác thực codex.anhlaptrinh.vn. Hãy kiểm tra mạng rồi thử lại.'
      }
    }
  }

  # Tier 1 & 2 (.NET HttpWebRequest):
  #   - Attempt 1: Proxy = $null (bypasses broken Windows WPAD & dead leftover local VPN proxies like 127.0.0.1:7890)
  #   - Attempt 2: System WebProxy fallback (for corporate proxy environments)
  #   - Pinned Let's Encrypt ISRG Root X1 chain validator (fixes Ghost Windows 10 missing root CA & ISP port-80 CRL blocks)
  $lastStatusCode = 0
  $lastErrBody = ''
  $lastContentType = ''
  $lastNetDetail = ''
  $sawNameResolutionError = $false

  foreach ($useSystemProxy in @($false, $true)) {
    $httpResp = $null
    try {
      $req = [System.Net.HttpWebRequest][System.Net.WebRequest]::Create($modelsUrl)
      $req.Method = 'GET'
      $req.Accept = 'application/json'
      $req.UserAgent = 'AnhLapTrinh-EmTroLy/1.0'
      $req.Headers.Add('Authorization', "Bearer $trimmedKey")
      $req.AllowAutoRedirect = $false
      $req.KeepAlive = $false
      $req.Timeout = 7000
      $req.ReadWriteTimeout = 7000
      try { $req.ServicePoint.Expect100Continue = $false } catch { }
      if (-not $isTestLocal) {
        try {
          $req.ServerCertificateValidationCallback = {
            param($sender, $cert, $chain, $sslErr)
            Test-EmTroLyPinnedLetsEncryptChain -Certificate $cert -Chain $chain -SslPolicyErrors $sslErr
          }
        } catch { }
      }
      if (-not $useSystemProxy) {
        $req.Proxy = $null
      } else {
        $req.Proxy = [System.Net.WebRequest]::GetSystemWebProxy()
        if ($req.Proxy) { $req.Proxy.Credentials = [System.Net.CredentialCache]::DefaultCredentials }
      }

      $httpResp = [System.Net.HttpWebResponse]$req.GetResponse()
      $stream = $httpResp.GetResponseStream()
      $reader = New-Object System.IO.StreamReader($stream, [System.Text.Encoding]::UTF8)
      $rawJson = $reader.ReadToEnd()
      $reader.Close()
      $parsed = $rawJson | ConvertFrom-Json
      $ids = @($parsed.data | ForEach-Object { [string]$_.id } | Where-Object { $_ })
      if ($ids.Count -eq 0) {
        return [pscustomobject]@{
          Valid        = $false
          Revoked      = $true
          NetworkError = $false
          Models       = @()
          Message      = 'Khóa kích hoạt chưa được cấp quyền mô hình trên hệ thống Anh Lập Trình.'
        }
      }
      return [pscustomobject]@{
        Valid        = $true
        Revoked      = $false
        NetworkError = $false
        Models       = $ids
        Message      = 'Đã xác thực bản quyền thành công trên hệ thống Anh Lập Trình.'
      }
    } catch {
      $webEx = $_.Exception
      if ($webEx -and $webEx.InnerException -is [System.Net.WebException]) {
        $webEx = $webEx.InnerException
      }
      if ($webEx -is [System.Net.WebException] -and $webEx.Status -eq [System.Net.WebExceptionStatus]::NameResolutionFailure) {
        $sawNameResolutionError = $true
      }
      if ($webEx -and $webEx.Message) { $lastNetDetail = [string]$webEx.Message }
      $errResp = if ($webEx -is [System.Net.WebException]) { [System.Net.HttpWebResponse]$webEx.Response } else { $null }
      if ($errResp) {
        try { $lastStatusCode = [int]$errResp.StatusCode } catch { $lastStatusCode = 0 }
        try { $lastContentType = [string]$errResp.ContentType } catch { $lastContentType = '' }
        try {
          $errStream = $errResp.GetResponseStream()
          if ($errStream) {
            $errReader = New-Object System.IO.StreamReader($errStream, [System.Text.Encoding]::UTF8)
            $lastErrBody = $errReader.ReadToEnd()
            $errReader.Close()
          }
        } catch { }
        try { $errResp.Close() } catch { }
        break
      }
      if ($isTestLocal) { break }
    } finally {
      if ($null -ne $httpResp) {
        try { $httpResp.Close() } catch { }
      }
    }
  }

  # Tier 3 (Direct TcpClient+SslStream with 1.1.1.1/8.8.8.8 DNS + Pinned ISRG Root X1 + Native curl.exe fallback):
  # Defeats poisoned ISP router DNS + Ghost Windows 10 missing ISRG Root X1 + blocked CRL + broken IPv6 + dead local VPN proxy ALL AT ONCE!
  if (-not $isTestLocal -and $lastStatusCode -eq 0) {
    $resolvedDirectIp = if (Get-Command -Name 'Resolve-EmTroLyPublicIpv4Fallback' -ErrorAction Ignore) {
      Resolve-EmTroLyPublicIpv4Fallback -HostName 'codex.anhlaptrinh.vn'
    } else { '' }

    if (Get-Command -Name 'Invoke-EmTroLyDirectTlsModelsProbe' -ErrorAction Ignore) {
      foreach ($candIp in @(@($resolvedDirectIp, '') | Select-Object -Unique)) {
        $tlsProbe = Invoke-EmTroLyDirectTlsModelsProbe -TargetHost 'codex.anhlaptrinh.vn' -PathAndQuery '/v1/models' -ApiKey $trimmedKey -ResolvedIpv4 $candIp
        if (-not $tlsProbe) { continue }
        if ($tlsProbe.StatusCode -eq 200 -and $tlsProbe.Body -and $tlsProbe.Body.StartsWith('{')) {
          try {
            $tlsParsed = $tlsProbe.Body | ConvertFrom-Json
            $tlsIds = @($tlsParsed.data | ForEach-Object { [string]$_.id } | Where-Object { $_ })
            if ($tlsIds.Count -gt 0) {
              return [pscustomobject]@{
                Valid        = $true
                Revoked      = $false
                NetworkError = $false
                Models       = $tlsIds
                Message      = 'Đã xác thực bản quyền thành công trên hệ thống Anh Lập Trình.'
              }
            }
          } catch { }
        } elseif ($tlsProbe.StatusCode -in @(401, 403)) {
          $lastStatusCode = $tlsProbe.StatusCode
          $lastErrBody = [string]$tlsProbe.Body
          break
        }
      }
    }

    if ($lastStatusCode -eq 0 -and (Get-Command -Name 'Invoke-EmTroLyCurlModelsProbe' -ErrorAction Ignore)) {
      $curlPlans = @(@{ BypassProxy = $true; Ip = $resolvedDirectIp })
      if ($resolvedDirectIp) { $curlPlans += @{ BypassProxy = $true; Ip = '' } }
      $curlPlans += @{ BypassProxy = $false; Ip = '' }

      foreach ($plan in $curlPlans) {
        $cRes = Invoke-EmTroLyCurlModelsProbe -ModelsUrl $modelsUrl -ApiKey $trimmedKey -BypassProxy $plan.BypassProxy -ResolveHost 'codex.anhlaptrinh.vn' -ResolveIpv4 $plan.Ip
        if (-not $cRes) { continue }
        if ($cRes.StatusCode -eq 200 -and $cRes.Body -and $cRes.Body.TrimStart().StartsWith('{')) {
          try {
            $cParsed = $cRes.Body | ConvertFrom-Json
            $cIds = @($cParsed.data | ForEach-Object { [string]$_.id } | Where-Object { $_ })
            if ($cIds.Count -gt 0) {
              return [pscustomobject]@{
                Valid        = $true
                Revoked      = $false
                NetworkError = $false
                Models       = $cIds
                Message      = 'Đã xác thực bản quyền thành công trên hệ thống Anh Lập Trình.'
              }
            }
            return [pscustomobject]@{
              Valid        = $false
              Revoked      = $true
              NetworkError = $false
              Models       = @()
              Message      = 'Khóa kích hoạt chưa được cấp quyền mô hình trên hệ thống Anh Lập Trình.'
            }
          } catch { }
        } elseif ($cRes.StatusCode -in @(401, 403)) {
          $lastStatusCode = $cRes.StatusCode
          $lastErrBody = [string]$cRes.Body
          break
        }
      }
    }
  }

  if ($lastStatusCode -eq 401) {
    return [pscustomobject]@{
      Valid        = $false
      Revoked      = $true
      NetworkError = $false
      Models       = @()
      Message      = 'Khóa kích hoạt không hợp lệ hoặc đã bị thu hồi quyền sử dụng. Vui lòng kiểm tra lại đúng mã trên codex.anhlaptrinh.vn.'
    }
  }
  if ($lastStatusCode -eq 403) {
    $isCloudflareOrFirewallHtml = ($lastContentType -match '(?i)text/html') -or ($lastErrBody -match '(?i)cloudflare|just a moment|attention required|<html')
    if (-not $isCloudflareOrFirewallHtml) {
      return [pscustomobject]@{
        Valid        = $false
        Revoked      = $true
        NetworkError = $false
        Models       = @()
        Message      = 'Khóa kích hoạt không hợp lệ hoặc đã bị thu hồi quyền sử dụng. Vui lòng liên hệ Anh Lập Trình.'
      }
    }
    return [pscustomobject]@{
      Valid        = $false
      Revoked      = $false
      NetworkError = $true
      Models       = @()
      Message      = 'Mạng hoặc tường lửa đang chặn kết nối xác thực tới codex.anhlaptrinh.vn (HTTP 403). Hãy tắt VPN/Proxy hoặc đổi mạng rồi thử lại.'
    }
  }
  if ($sawNameResolutionError) {
    return [pscustomobject]@{
      Valid        = $false
      Revoked      = $false
      NetworkError = $true
      Models       = @()
      Message      = 'Nhà mạng trên máy đang chặn phân giải tên miền codex.anhlaptrinh.vn. Hãy đổi DNS sang 1.1.1.1 / 8.8.8.8 hoặc tắt VPN rồi thử lại.'
    }
  }
  return [pscustomobject]@{
    Valid        = $false
    Revoked      = $false
    NetworkError = $true
    Models       = @()
    Message      = 'Máy tính chưa kết nối được cổng HTTPS tới codex.anhlaptrinh.vn (do Tường lửa / Antivirus chặn SSL / Proxy VPN cũ). Hãy tắt VPN/Proxy hoặc kiểm tra mạng rồi thử lại.'
  }
}

function Resolve-EmTroLyAppCatalogPath([string]$PayloadRoot = '') {
  $candidates = @()
  if ($PayloadRoot) {
    $candidates += (Join-Path $PayloadRoot 'profiles\apps-catalog.json')
    $candidates += (Join-Path $PayloadRoot 'apps-catalog.json')
  }
  if ($PSScriptRoot) {
    $parent = Split-Path -Parent $PSScriptRoot
    if ($parent) {
      $candidates += (Join-Path $parent 'profiles\apps-catalog.json')
      $candidates += (Join-Path $parent 'apps-catalog.json')
    }
  }
  foreach ($cand in @($candidates | Select-Object -Unique)) {
    if ($cand -and (Test-Path -LiteralPath $cand -PathType Leaf)) {
      return $cand
    }
  }
  return ''
}

function Test-EmTroLyCatalogAppInstalled {
  param(
    [Parameter(Mandatory=$true)]$App,
    $ModularStatus = $null,
    $InstalledState = $null
  )
  $actType = if ($App.PSObject.Properties['action_type']) { ([string]$App.action_type).Trim().ToLowerInvariant() } else { '' }
  if ($actType -eq 'modular') {
    $comps = @()
    if ($App.PSObject.Properties['components'] -and $App.components) {
      $comps = @($App.components | ForEach-Object { ([string]$_).Trim().ToLowerInvariant() } | Where-Object { $_ })
    }
    if ($comps.Count -gt 0 -and $ModularStatus) {
      $allReady = $true
      foreach ($c in $comps) {
        switch ($c) {
          'codex-cli'       { if (-not [bool]$ModularStatus.CodexCliInstalled) { $allReady = $false } }
          'antigravity-ide' { if (-not [bool]$ModularStatus.AntigravityInstalled) { $allReady = $false } }
          'codex-extension' { if (-not [bool]$ModularStatus.CodexExtensionInstalled) { $allReady = $false } }
          'openclaw'        { if (-not [bool]$ModularStatus.OpenClawInstalled) { $allReady = $false } }
          default           { $allReady = $false }
        }
      }
      return $allReady
    }
    return $false
  }
  if ($actType -eq 'zalo-plugin') {
    if ($InstalledState -and [bool]$InstalledState.ZaloInstalled) { return $true }
    if ($ModularStatus -and [bool]$ModularStatus.ZaloInstalled) { return $true }
    return $false
  }
  if ($actType -eq 'video-factory') {
    $vfLoc = Get-EmTroLyVideoFactoryLocations -InstalledState $InstalledState
    if ($vfLoc.Installed) { return $true }
  }
  if ($actType -eq 'skill-pack') {
    $spId = if ($App.PSObject.Properties['skill_pack_id'] -and $App.skill_pack_id) {
      ([string]$App.skill_pack_id).Trim()
    } elseif ($App.PSObject.Properties['SkillPackId'] -and $App.SkillPackId) {
      ([string]$App.SkillPackId).Trim()
    } elseif ($App.PSObject.Properties['id'] -and $App.id) {
      ([string]$App.id).Trim()
    } else {
      ''
    }
    if ($spId) {
      return (Test-EmTroLySkillPackInstalled -PackId $spId -InstalledState $InstalledState)
    }
    return $false
  }
  if ($App.PSObject.Properties['detect_path'] -and -not [string]::IsNullOrWhiteSpace([string]$App.detect_path)) {
    $expanded = [Environment]::ExpandEnvironmentVariables([string]$App.detect_path)
    if ($expanded -and (Test-Path -LiteralPath $expanded)) { return $true }
  }
  if ($App.PSObject.Properties['detect_command'] -and -not [string]::IsNullOrWhiteSpace([string]$App.detect_command)) {
    $cmdName = ([string]$App.detect_command).Trim()
    if (@(Get-Command $cmdName -CommandType Application -ErrorAction Ignore).Count -gt 0) {
      return $true
    }
  }
  return $false
}

function Resolve-EmTroLyAppSlotSpecs {
  param(
    $App = $null,
    [string]$FieldName = 'api_keys',
    [string]$CamelFieldName = 'ApiKeys',
    [string]$DefaultPrefix = 'API_KEY',
    [string]$LabelPrefix = 'API Key'
  )
  $specs = @()
  $rawItems = $null
  if ($App) {
    if ($App.PSObject.Properties[$FieldName] -and $App.$FieldName) {
      $rawItems = $App.$FieldName
    } elseif ($App.PSObject.Properties[$CamelFieldName] -and $App.$CamelFieldName) {
      $rawItems = $App.$CamelFieldName
    }
  }
  if ($rawItems) {
    foreach ($entry in @($rawItems | Select-Object -First 6)) {
      if (-not $entry) { continue }
      $idx = $specs.Count + 1
      $rawKey = if ($entry.PSObject.Properties['env_key']) { ([string]$entry.env_key).Trim() } elseif ($entry.PSObject.Properties['EnvKey']) { ([string]$entry.EnvKey).Trim() } else { '' }
      if ([string]::IsNullOrWhiteSpace($rawKey) -or $rawKey -cnotmatch '^[A-Za-z_][A-Za-z0-9_]*$') {
        $rawKey = "${DefaultPrefix}_$idx"
      }
      $rawLabel = if ($entry.PSObject.Properties['label']) { ([string]$entry.label).Trim() } elseif ($entry.PSObject.Properties['Label']) { ([string]$entry.Label).Trim() } else { '' }
      if ([string]::IsNullOrWhiteSpace($rawLabel)) {
        $rawLabel = "$LabelPrefix $idx"
      }
      $specs += [pscustomobject]@{ EnvKey = $rawKey; Label = $rawLabel }
    }
  }
  while ($specs.Count -lt 6) {
    $idx = $specs.Count + 1
    $specs += [pscustomobject]@{ EnvKey = "${DefaultPrefix}_$idx"; Label = "$LabelPrefix $idx" }
  }
  return @($specs)
}

function Resolve-EmTroLyAppApiKeySpecs {
  param($App = $null)
  return @(Resolve-EmTroLyAppSlotSpecs -App $App -FieldName 'api_keys' -CamelFieldName 'ApiKeys' -DefaultPrefix 'API_KEY' -LabelPrefix 'API Key')
}

function Resolve-EmTroLyAppBaseUrlSpecs {
  param($App = $null)
  return @(Resolve-EmTroLyAppSlotSpecs -App $App -FieldName 'base_urls' -CamelFieldName 'BaseUrls' -DefaultPrefix 'BASE_URL' -LabelPrefix 'Base URL')
}

function Get-EmTroLyVideoFactoryLocations {
  param($InstalledState = $null)
  $st = if ($InstalledState) { $InstalledState } elseif (Get-Command -Name 'Get-EmTroLyInstalledState' -ErrorAction Ignore) { Get-EmTroLyInstalledState } else { $null }
  $ocRoot = if ($st -and $st.Root) { [string]$st.Root } elseif ($env:USERPROFILE) { Join-Path $env:USERPROFILE 'openclaw' } else { '' }
  $ocInstalled = [bool]($st -and $st.OpenClawInstalled -and $ocRoot)
  $standaloneBase = if (-not [string]::IsNullOrWhiteSpace($env:EMTROLY_VIDEO_STANDALONE_DIR)) {
    [string]$env:EMTROLY_VIDEO_STANDALONE_DIR
  } elseif (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
    Join-Path $env:LOCALAPPDATA 'EmTroLy\Apps\video-factory-ai'
  } elseif (-not [string]::IsNullOrWhiteSpace($env:USERPROFILE)) {
    Join-Path $env:USERPROFILE '.emtroly\Apps\video-factory-ai'
  } else {
    Join-Path ([IO.Path]::GetTempPath()) 'EmTroLy\Apps\video-factory-ai'
  }
  $ocMakeReel = if ($ocRoot) { Join-Path $ocRoot 'video-factory\make_reel.py' } else { '' }
  $saMakeReel = Join-Path $standaloneBase 'video-factory\make_reel.py'
  $hasOcVf = [bool]($ocMakeReel -and (Test-Path -LiteralPath $ocMakeReel -PathType Leaf))
  $hasSaVf = [bool](Test-Path -LiteralPath $saMakeReel -PathType Leaf)
  $installedStateDir = if ($hasOcVf) { $ocRoot } elseif ($hasSaVf) { $standaloneBase } else { '' }
  $targetStateDir = if ($ocInstalled) { $ocRoot } else { $standaloneBase }
  return [pscustomobject]@{
    OpenClawInstalled = $ocInstalled
    OpenClawRoot      = $ocRoot
    StandaloneRoot    = $standaloneBase
    TargetStateDir    = $targetStateDir
    InstalledStateDir = $installedStateDir
    InstalledVfDir    = if ($installedStateDir) { Join-Path $installedStateDir 'video-factory' } else { '' }
    Installed         = ($hasOcVf -or $hasSaVf)
  }
}

function Resolve-EmTroLyAppEnvPaths {
  param($AppOrId)
  $appId = if ($AppOrId -is [string]) {
    $AppOrId.Trim()
  } elseif ($AppOrId -and $AppOrId.PSObject.Properties['Id']) {
    ([string]$AppOrId.Id).Trim()
  } elseif ($AppOrId -and $AppOrId.PSObject.Properties['id']) {
    ([string]$AppOrId.id).Trim()
  } else {
    ''
  }

  $explicit = ''
  if ($AppOrId -and -not ($AppOrId -is [string])) {
    if ($AppOrId.PSObject.Properties['EnvPathOverride'] -and $AppOrId.EnvPathOverride) {
      $explicit = ([string]$AppOrId.EnvPathOverride).Trim()
    } elseif ($AppOrId.PSObject.Properties['env_path'] -and $AppOrId.env_path) {
      $explicit = ([string]$AppOrId.env_path).Trim()
    }
  }
  if (-not [string]::IsNullOrWhiteSpace($explicit)) {
    $expanded = [Environment]::ExpandEnvironmentVariables($explicit)
    return [pscustomobject]@{ ReadPath = $expanded; WritePath = $expanded }
  }

  $localBase = if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
    Join-Path $env:LOCALAPPDATA 'EmTroLy'
  } elseif (-not [string]::IsNullOrWhiteSpace($env:USERPROFILE)) {
    Join-Path $env:USERPROFILE '.emtroly'
  } else {
    Join-Path ([IO.Path]::GetTempPath()) 'EmTroLy'
  }

  if ($appId -eq 'codex-cli') {
    $p = Join-Path $localBase 'Codex\.env'
    return [pscustomobject]@{ ReadPath = $p; WritePath = $p }
  }
  if ($appId -eq 'antigravity-suite') {
    $p = Join-Path $localBase 'Antigravity\.env'
    return [pscustomobject]@{ ReadPath = $p; WritePath = $p }
  }
  if ($appId -eq 'video-factory-ai') {
    $fallback = Join-Path $localBase 'Apps\video-factory-ai\.env'
    if (-not [string]::IsNullOrWhiteSpace($env:USERPROFILE)) {
      $ocRoot = Join-Path $env:USERPROFILE 'openclaw'
      $vfDir = Join-Path $ocRoot 'video-factory'
      $ocCfg = Join-Path $ocRoot 'openclaw.json'
      $primary = Join-Path $vfDir '.env'
      if ((Test-Path -LiteralPath $vfDir -PathType Container) -or (Test-Path -LiteralPath $ocCfg -PathType Leaf)) {
        $rp = if (Test-Path -LiteralPath $primary -PathType Leaf) {
          $primary
        } elseif (Test-Path -LiteralPath $fallback -PathType Leaf) {
          $fallback
        } else {
          $primary
        }
        return [pscustomobject]@{ ReadPath = $rp; WritePath = $primary }
      }
    }
    $standaloneVfDir = Join-Path $localBase 'Apps\video-factory-ai\video-factory'
    if (Test-Path -LiteralPath $standaloneVfDir -PathType Container) {
      $saPrimary = Join-Path $standaloneVfDir '.env'
      $saRead = if (Test-Path -LiteralPath $saPrimary -PathType Leaf) {
        $saPrimary
      } elseif (Test-Path -LiteralPath $fallback -PathType Leaf) {
        $fallback
      } else {
        $saPrimary
      }
      return [pscustomobject]@{ ReadPath = $saRead; WritePath = $saPrimary }
    }
    return [pscustomobject]@{ ReadPath = $fallback; WritePath = $fallback }
  }
  if ($appId -eq 'mc-video') {
    $p = Join-Path $localBase 'Apps\mc-video\raw-editor\.env'
    return [pscustomobject]@{ ReadPath = $p; WritePath = $p }
  }
  if ($appId -eq 'openmontage-video') {
    $p = Join-Path $localBase 'Apps\openmontage-video\.env'
    return [pscustomobject]@{ ReadPath = $p; WritePath = $p }
  }

  $safeId = ($appId -replace '[^A-Za-z0-9_-]+', '_').Trim('_')
  if ([string]::IsNullOrWhiteSpace($safeId)) { $safeId = 'custom-app' }
  $p = Join-Path $localBase "Apps\$safeId\.env"
  return [pscustomobject]@{ ReadPath = $p; WritePath = $p }
}

function ConvertFrom-EmTroLyEnvText {
  param([string]$Text = '')
  $values = [ordered]@{}
  $slotMeta = @()
  $urlSlotMeta = @()
  $records = New-Object System.Collections.ArrayList
  $lines = if ([string]::IsNullOrEmpty($Text)) { @() } else { $Text -split "\r?\n" }
  if ($lines.Count -gt 0 -and $lines[$lines.Count - 1] -eq '') {
    $lines = if ($lines.Count -gt 1) { @($lines[0..($lines.Count - 2)]) } else { @() }
  }

  foreach ($rawLine in $lines) {
    $trimmed = $rawLine.Trim()
    if ($trimmed.StartsWith('# emtroly-slots:')) {
      $rawList = $trimmed.Substring('# emtroly-slots:'.Length).Trim()
      $slotMeta = @($rawList -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
      [void]$records.Add(@{ Kind = 'slot_meta'; Raw = $rawLine })
      continue
    }
    if ($trimmed.StartsWith('# emtroly-url-slots:')) {
      $rawList = $trimmed.Substring('# emtroly-url-slots:'.Length).Trim()
      $urlSlotMeta = @($rawList -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
      [void]$records.Add(@{ Kind = 'url_slot_meta'; Raw = $rawLine })
      continue
    }
    if ([string]::IsNullOrWhiteSpace($trimmed) -or $trimmed.StartsWith('#')) {
      [void]$records.Add(@{ Kind = 'raw'; Raw = $rawLine })
      continue
    }
    if ($trimmed -match '^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$') {
      $k = $Matches[1].Trim()
      $rv = $Matches[2].Trim()
      if ($rv.Length -ge 2 -and $rv.StartsWith('"') -and $rv.EndsWith('"')) {
        $inner = $rv.Substring(1, $rv.Length - 2)
        $sb = New-Object System.Text.StringBuilder
        for ($i = 0; $i -lt $inner.Length; $i++) {
          $ch = $inner[$i]
          if ($ch -eq '\' -and ($i + 1) -lt $inner.Length) {
            $nxt = $inner[$i + 1]
            if ($nxt -eq '"' -or $nxt -eq '\') {
              [void]$sb.Append($nxt); $i++; continue
            } elseif ($nxt -eq 'n') {
              [void]$sb.Append("`n"); $i++; continue
            } elseif ($nxt -eq 'r') {
              [void]$sb.Append("`r"); $i++; continue
            }
          }
          [void]$sb.Append($ch)
        }
        $val = $sb.ToString()
      } elseif ($rv.Length -ge 2 -and $rv.StartsWith("'") -and $rv.EndsWith("'")) {
        $val = $rv.Substring(1, $rv.Length - 2)
      } else {
        $val = ($rv -split '\s+#', 2)[0].Trim()
      }
      $values[$k] = $val
      [void]$records.Add(@{ Kind = 'kv'; Key = $k; Raw = $rawLine })
    } else {
      [void]$records.Add(@{ Kind = 'raw'; Raw = $rawLine })
    }
  }
  return [pscustomobject]@{
    Values      = $values
    SlotMeta    = @($slotMeta)
    UrlSlotMeta = @($urlSlotMeta)
    Records     = @($records.ToArray())
  }
}

function Format-EmTroLyEnvValue {
  param([string]$Value = '')
  if ($Value.Contains("`r") -or $Value.Contains("`n")) {
    throw 'Giá trị biến .env không được chứa ký tự xuống dòng.'
  }
  if ($Value -eq '') { return '' }
  if ($Value -match '[\s#"''=\\]') {
    $escaped = $Value.Replace('\', '\\').Replace('"', '\"')
    return "`"$escaped`""
  }
  return $Value
}

function Merge-EmTroLyEnvText {
  param(
    [string]$ExistingText = '',
    [System.Collections.IDictionary]$Updates = $null,
    [string[]]$RemoveKeys = @(),
    [string[]]$SlotNames = $null,
    [string[]]$UrlSlotNames = $null
  )
  $parsed = ConvertFrom-EmTroLyEnvText -Text $ExistingText
  $removeMap = @{}
  foreach ($rk in @($RemoveKeys)) {
    if (-not [string]::IsNullOrWhiteSpace($rk)) { $removeMap[$rk.Trim()] = $true }
  }
  $cleanUpdates = [ordered]@{}
  if ($Updates) {
    foreach ($k in $Updates.Keys) {
      $ck = ([string]$k).Trim()
      if ($ck -cnotmatch '^[A-Za-z_][A-Za-z0-9_]*$') {
        throw "Tên biến .env không hợp lệ: $ck"
      }
      $cv = [string]$Updates[$k]
      if ($cv.Contains("`r") -or $cv.Contains("`n")) {
        throw "Giá trị của $ck không được chứa ký tự xuống dòng."
      }
      $cleanUpdates[$ck] = $cv
    }
  }

  $metaSpecs = @(
    @{ Kind = 'slot_meta'; Prefix = '# emtroly-slots:'; Names = $SlotNames },
    @{ Kind = 'url_slot_meta'; Prefix = '# emtroly-url-slots:'; Names = $UrlSlotNames }
  )
  $handled = @{}
  $wroteMeta = @{}
  $outLines = New-Object System.Collections.Generic.List[string]

  foreach ($rec in $parsed.Records) {
    $matchedMeta = $null
    foreach ($ms in $metaSpecs) {
      if ($rec.Kind -eq $ms.Kind) { $matchedMeta = $ms; break }
    }
    if ($matchedMeta) {
      if ($null -ne $matchedMeta.Names) {
        if (-not $wroteMeta.ContainsKey($matchedMeta.Kind)) {
          [void]$outLines.Add("$($matchedMeta.Prefix) $($matchedMeta.Names -join ',')")
          $wroteMeta[$matchedMeta.Kind] = $true
        }
      } else {
        [void]$outLines.Add([string]$rec.Raw)
      }
      continue
    }
    if ($rec.Kind -eq 'kv') {
      $key = [string]$rec.Key
      if ($removeMap.ContainsKey($key) -and -not $cleanUpdates.Contains($key)) {
        continue
      }
      if ($handled.ContainsKey($key)) { continue }
      $handled[$key] = $true
      if ($cleanUpdates.Contains($key)) {
        [void]$outLines.Add("$key=$(Format-EmTroLyEnvValue -Value $cleanUpdates[$key])")
      } else {
        [void]$outLines.Add([string]$rec.Raw)
      }
      continue
    }
    [void]$outLines.Add([string]$rec.Raw)
  }

  $insertAt = 0
  foreach ($ms in $metaSpecs) {
    if ($null -ne $ms.Names -and -not $wroteMeta.ContainsKey($ms.Kind)) {
      $outLines.Insert($insertAt, "$($ms.Prefix) $($ms.Names -join ',')")
      $insertAt++
    }
  }

  foreach ($uk in $cleanUpdates.Keys) {
    if (-not $handled.ContainsKey($uk)) {
      [void]$outLines.Add("$uk=$(Format-EmTroLyEnvValue -Value $cleanUpdates[$uk])")
      $handled[$uk] = $true
    }
  }

  while ($outLines.Count -gt 0 -and $outLines[$outLines.Count - 1] -eq '') {
    $outLines.RemoveAt($outLines.Count - 1)
  }
  if ($outLines.Count -eq 0) { return '' }
  return (($outLines -join "`n") + "`n")
}

function Build-EmTroLyAppSlotList {
  param(
    [array]$Specs,
    [string[]]$MetaNames,
    [System.Collections.IDictionary]$ParsedValues,
    [hashtable]$UsedUpper,
    [switch]$UseSpecNames
  )
  $slots = @()
  $loadedNames = @()
  for ($i = 0; $i -lt 6; $i++) {
    $spec = $Specs[$i]
    $cand = if ($UseSpecNames) {
      $spec.EnvKey
    } elseif ($i -lt $MetaNames.Count -and $MetaNames[$i] -cmatch '^[A-Za-z_][A-Za-z0-9_]*$') {
      $MetaNames[$i]
    } else {
      $spec.EnvKey
    }
    if ($UsedUpper.ContainsKey($cand.ToUpperInvariant())) {
      $cand = $spec.EnvKey
    }
    $UsedUpper[$cand.ToUpperInvariant()] = $true
    $val = if ($ParsedValues.Contains($cand)) { [string]$ParsedValues[$cand] } else { '' }
    $loadedNames += $cand
    $slots += [pscustomobject]@{
      Index      = $i
      KeyName    = $cand
      KeyValue   = $val
      DefaultKey = $spec.EnvKey
      Label      = $spec.Label
    }
  }
  return [pscustomobject]@{ Slots = $slots; LoadedNames = $loadedNames }
}

function Get-EmTroLyAppEnvState {
  param($AppOrId)
  $appId = if ($AppOrId -is [string]) {
    $AppOrId.Trim()
  } elseif ($AppOrId -and $AppOrId.PSObject.Properties['Id']) {
    ([string]$AppOrId.Id).Trim()
  } elseif ($AppOrId -and $AppOrId.PSObject.Properties['id']) {
    ([string]$AppOrId.id).Trim()
  } else {
    ''
  }
  $pinCatalogSlotNames = ($appId -in @('social-auto-publisher', 'fanpage-auto-reply', 'beatapi-video-mcp'))
  $keySpecs = @(Resolve-EmTroLyAppApiKeySpecs -App $AppOrId)
  $urlSpecs = @(Resolve-EmTroLyAppBaseUrlSpecs -App $AppOrId)
  $paths = Resolve-EmTroLyAppEnvPaths -AppOrId $AppOrId
  $utf8NoBom = New-Object System.Text.UTF8Encoding($false)

  $parsed = ConvertFrom-EmTroLyEnvText -Text ''
  $targetRead = if (Test-Path -LiteralPath $paths.WritePath -PathType Leaf) {
    $paths.WritePath
  } elseif (Test-Path -LiteralPath $paths.ReadPath -PathType Leaf) {
    $paths.ReadPath
  } else {
    ''
  }
  if ($targetRead) {
    try {
      $rawTxt = [IO.File]::ReadAllText($targetRead, $utf8NoBom)
      $parsed = ConvertFrom-EmTroLyEnvText -Text $rawTxt
    } catch { }
  }
  if ($paths.WritePath -ne $paths.ReadPath -and
      (Test-Path -LiteralPath $paths.WritePath -PathType Leaf) -and
      (Test-Path -LiteralPath $paths.ReadPath -PathType Leaf)) {
    try {
      $fbParsed = ConvertFrom-EmTroLyEnvText -Text ([IO.File]::ReadAllText($paths.ReadPath, $utf8NoBom))
      foreach ($fk in $fbParsed.Values.Keys) {
        if (-not $parsed.Values.Contains($fk)) { $parsed.Values[$fk] = $fbParsed.Values[$fk] }
      }
      if ($parsed.SlotMeta.Count -eq 0 -and $fbParsed.SlotMeta.Count -gt 0) {
        $parsed.SlotMeta = $fbParsed.SlotMeta
      }
      if ($parsed.UrlSlotMeta.Count -eq 0 -and $fbParsed.UrlSlotMeta.Count -gt 0) {
        $parsed.UrlSlotMeta = $fbParsed.UrlSlotMeta
      }
    } catch { }
  }

  $usedUpper = @{}
  $builtKeys = Build-EmTroLyAppSlotList -Specs $keySpecs -MetaNames $parsed.SlotMeta -ParsedValues $parsed.Values -UsedUpper $usedUpper -UseSpecNames:$pinCatalogSlotNames
  $builtUrls = Build-EmTroLyAppSlotList -Specs $urlSpecs -MetaNames $parsed.UrlSlotMeta -ParsedValues $parsed.Values -UsedUpper $usedUpper -UseSpecNames:$pinCatalogSlotNames

  $otherVars = [ordered]@{}
  $managedUpper = @{}
  foreach ($s in @($builtKeys.Slots + $builtUrls.Slots)) { $managedUpper[$s.KeyName.ToUpperInvariant()] = $true }
  foreach ($vk in $parsed.Values.Keys) {
    if (-not $managedUpper.ContainsKey(([string]$vk).ToUpperInvariant())) {
      $otherVars[$vk] = $parsed.Values[$vk]
    }
  }

  $configuredCount = @($builtKeys.Slots | Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_.KeyValue) }).Count
  $configuredUrlCount = @($builtUrls.Slots | Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_.KeyValue) }).Count
  return [pscustomobject]@{
    ReadPath           = $paths.ReadPath
    EnvPath            = $paths.WritePath
    Exists             = [bool]((Test-Path -LiteralPath $paths.WritePath -PathType Leaf) -or (Test-Path -LiteralPath $paths.ReadPath -PathType Leaf))
    Slots              = $builtKeys.Slots
    LoadedSlotNames    = $builtKeys.LoadedNames
    ConfiguredCount    = $configuredCount
    UrlSlots           = $builtUrls.Slots
    LoadedUrlSlotNames = $builtUrls.LoadedNames
    ConfiguredUrlCount = $configuredUrlCount
    OtherVars          = $otherVars
    AllValues          = $parsed.Values
  }
}

function ConvertTo-EmTroLyValidatedEnvSlots {
  param(
    [array]$RawSlots,
    [array]$Specs,
    [string]$KindLabel,
    [hashtable]$SeenUpper,
    [bool]$IsUrl = $false
  )
  $normalized = @()
  for ($i = 0; $i -lt 6; $i++) {
    $entry = if ($RawSlots -and $i -lt $RawSlots.Count) { $RawSlots[$i] } else { $null }
    $rawVal = ''
    $rawName = ''
    if ($entry) {
      if ($entry -is [System.Collections.IDictionary]) {
        if ($entry.Contains('KeyValue')) { $rawVal = [string]$entry['KeyValue'] }
        elseif ($entry.Contains('key_value')) { $rawVal = [string]$entry['key_value'] }
        if ($entry.Contains('KeyName')) { $rawName = [string]$entry['KeyName'] }
        elseif ($entry.Contains('key_name')) { $rawName = [string]$entry['key_name'] }
      } else {
        if ($entry.PSObject.Properties['KeyValue']) { $rawVal = [string]$entry.KeyValue }
        elseif ($entry.PSObject.Properties['key_value']) { $rawVal = [string]$entry.key_value }
        if ($entry.PSObject.Properties['KeyName']) { $rawName = [string]$entry.KeyName }
        elseif ($entry.PSObject.Properties['key_name']) { $rawName = [string]$entry.key_name }
      }
    }
    if ($rawVal.Contains("`r") -or $rawVal.Contains("`n")) {
      throw "Giá trị $KindLabel ở dòng số $($i + 1) không được chứa ký tự xuống dòng."
    }
    if ($rawName.Contains("`r") -or $rawName.Contains("`n")) {
      throw "Tên $KindLabel ở dòng số $($i + 1) không được chứa ký tự xuống dòng."
    }
    $val = $rawVal.Trim()
    $name = $rawName.Trim()
    if ([string]::IsNullOrWhiteSpace($name)) {
      if (-not [string]::IsNullOrWhiteSpace($val)) {
        throw "Vui lòng nhập Tên $KindLabel cho dòng số $($i + 1) (ví dụ: $($Specs[$i].EnvKey))."
      }
      $name = $Specs[$i].EnvKey
    }
    if ($name -cnotmatch '^[A-Za-z_][A-Za-z0-9_]*$') {
      throw "Tên $KindLabel ở dòng số $($i + 1) ('$name') chỉ được dùng chữ cái không dấu, số, dấu '_' và không bắt đầu bằng số."
    }
    $upper = $name.ToUpperInvariant()
    if ($SeenUpper.ContainsKey($upper)) {
      throw "Các ô .env đang dùng trùng tên '$name'. Vui lòng đặt tên khác nhau."
    }
    if ($IsUrl -and -not [string]::IsNullOrWhiteSpace($val)) {
      if ($val -match '\s') {
        throw "Base URL ở dòng số $($i + 1) không được chứa khoảng trắng."
      }
      $parsedUri = $null
      if (-not [System.Uri]::TryCreate($val, [System.UriKind]::Absolute, [ref]$parsedUri) -or
          $parsedUri.Scheme -notin @('http', 'https') -or
          [string]::IsNullOrWhiteSpace($parsedUri.Host)) {
        throw "Base URL ở dòng số $($i + 1) phải bắt đầu bằng http:// hoặc https:// (ví dụ: https://api.openai.com/v1)."
      }
    }
    $SeenUpper[$upper] = $true
    $normalized += [pscustomobject]@{ KeyName = $name; KeyValue = $val }
  }
  return @($normalized)
}

function Save-EmTroLyAppEnvSlots {
  param(
    [Parameter(Mandatory=$true)]$AppOrId,
    [Parameter(Mandatory=$true)][array]$Slots,
    [string[]]$PreviousSlotNames = @(),
    [array]$UrlSlots = $null,
    [string[]]$PreviousUrlSlotNames = @()
  )
  $appId = if ($AppOrId -is [string]) {
    $AppOrId.Trim()
  } elseif ($AppOrId -and $AppOrId.PSObject.Properties['Id']) {
    ([string]$AppOrId.Id).Trim()
  } elseif ($AppOrId -and $AppOrId.PSObject.Properties['id']) {
    ([string]$AppOrId.id).Trim()
  } else {
    ''
  }
  $pinCatalogSlotNames = ($appId -in @('social-auto-publisher', 'fanpage-auto-reply', 'beatapi-video-mcp'))
  $keySpecs = @(Resolve-EmTroLyAppApiKeySpecs -App $AppOrId)
  $urlSpecs = @(Resolve-EmTroLyAppBaseUrlSpecs -App $AppOrId)
  $paths = Resolve-EmTroLyAppEnvPaths -AppOrId $AppOrId
  $utf8NoBom = New-Object System.Text.UTF8Encoding($false)

  $existingText = ''
  if (Test-Path -LiteralPath $paths.WritePath -PathType Leaf) {
    $existingText = [IO.File]::ReadAllText($paths.WritePath, $utf8NoBom)
  } elseif ($paths.WritePath -ne $paths.ReadPath -and (Test-Path -LiteralPath $paths.ReadPath -PathType Leaf)) {
    $existingText = [IO.File]::ReadAllText($paths.ReadPath, $utf8NoBom)
  }

  $existingParsed = ConvertFrom-EmTroLyEnvText -Text $existingText
  $effectiveUrlSlots = $UrlSlots
  $effectivePrevUrls = $PreviousUrlSlotNames
  if ($null -eq $effectiveUrlSlots) {
    $curState = Get-EmTroLyAppEnvState -AppOrId $AppOrId
    $effectiveUrlSlots = $curState.UrlSlots
    $effectivePrevUrls = $curState.LoadedUrlSlotNames
  }

  $seenUpper = @{}
  $normKeys = @(ConvertTo-EmTroLyValidatedEnvSlots -RawSlots $Slots -Specs $keySpecs -KindLabel 'API Key' -SeenUpper $seenUpper -IsUrl $false)
  $normUrls = @(ConvertTo-EmTroLyValidatedEnvSlots -RawSlots $effectiveUrlSlots -Specs $urlSpecs -KindLabel 'Base URL' -SeenUpper $seenUpper -IsUrl $true)

  $newKeyNames = @($normKeys | ForEach-Object { $_.KeyName })
  $newUrlNames = @($normUrls | ForEach-Object { $_.KeyName })
  $newAllMap = @{}
  foreach ($nn in @($newKeyNames + $newUrlNames)) { $newAllMap[$nn] = $true }

  $trackedOld = @{}
  $trackedSources = @($existingParsed.UrlSlotMeta) + @($PreviousSlotNames) + @($effectivePrevUrls)
  if (-not $pinCatalogSlotNames) {
    $trackedSources += @($existingParsed.SlotMeta)
  }
  foreach ($om in $trackedSources) {
    if (-not [string]::IsNullOrWhiteSpace($om)) { $trackedOld[$om.Trim()] = $true }
  }

  $removeKeys = New-Object System.Collections.Generic.List[string]
  foreach ($ok in $trackedOld.Keys) {
    if (-not $newAllMap.ContainsKey($ok)) { [void]$removeKeys.Add($ok) }
  }

  $updates = [ordered]@{}
  foreach ($pair in @($normKeys + $normUrls)) {
    if (-not [string]::IsNullOrWhiteSpace($pair.KeyValue)) {
      $updates[$pair.KeyName] = $pair.KeyValue
    } else {
      [void]$removeKeys.Add($pair.KeyName)
    }
  }

  $mergedText = Merge-EmTroLyEnvText -ExistingText $existingText -Updates $updates -RemoveKeys ($removeKeys.ToArray()) -SlotNames $newKeyNames -UrlSlotNames $newUrlNames
  $parentDir = Split-Path -Parent $paths.WritePath
  if ($parentDir -and -not (Test-Path -LiteralPath $parentDir -PathType Container)) {
    [void][IO.Directory]::CreateDirectory($parentDir)
  }
  [IO.File]::WriteAllText($paths.WritePath, $mergedText, $utf8NoBom)
  Set-EmTroLyPrivateFileAcl $paths.WritePath
  return (Get-EmTroLyAppEnvState -AppOrId $AppOrId)
}

function Get-EmTroLyAllAppEnvSecrets {
  param([string]$PayloadRoot = '')
  $catalogPath = Resolve-EmTroLyAppCatalogPath -PayloadRoot $PayloadRoot
  $appList = @()
  if ($catalogPath) {
    try {
      $raw = [IO.File]::ReadAllText($catalogPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
      if ($raw -and $raw.PSObject.Properties['apps'] -and $raw.apps) {
        $appList = @($raw.apps)
      }
    } catch { }
  }
  $secrets = New-Object System.Collections.Generic.List[string]
  $seen = @{}
  foreach ($ap in $appList) {
    try {
      $envState = Get-EmTroLyAppEnvState -AppOrId $ap
      $cands = New-Object System.Collections.Generic.List[string]
      foreach ($s in @($envState.Slots)) { [void]$cands.Add([string]$s.KeyValue) }
      foreach ($u in @($envState.UrlSlots)) {
        $uv = ([string]$u.KeyValue).Trim()
        if ($uv -and $uv -match '^https?://[^/@\s]+@') { [void]$cands.Add($uv) }
      }
      foreach ($ok in $envState.OtherVars.Keys) { [void]$cands.Add([string]$envState.OtherVars[$ok]) }
      foreach ($c in $cands) {
        $clean = ([string]$c).Trim()
        if ($clean.Length -ge 6 -and -not $seen.ContainsKey($clean)) {
          $seen[$clean] = $true
          [void]$secrets.Add($clean)
        }
      }
    } catch { }
  }
  return @($secrets.ToArray())
}

function Get-EmTroLyAppCatalog {
  param(
    [string]$PayloadRoot = ''
  )
  $catalogPath = Resolve-EmTroLyAppCatalogPath -PayloadRoot $PayloadRoot
  $rawObj = $null
  if ($catalogPath) {
    try {
      $rawObj = [IO.File]::ReadAllText($catalogPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
    } catch { $rawObj = $null }
  }

  $ms = if (Get-Command -Name 'Get-EmTroLyModularStatus' -ErrorAction Ignore) { Get-EmTroLyModularStatus } else { $null }
  $st = if (Get-Command -Name 'Get-EmTroLyInstalledState' -ErrorAction Ignore) { Get-EmTroLyInstalledState } else { $null }

  $categories = if ($rawObj -and $rawObj.PSObject.Properties['categories'] -and $rawObj.categories) {
    @($rawObj.categories)
  } else {
    @(
      [pscustomobject]@{ id = 'all'; label = 'Tất cả' },
      [pscustomobject]@{ id = 'core'; label = 'Lập trình & Trợ lý' },
      [pscustomobject]@{ id = 'installed'; label = 'Đã cài' }
    )
  }

  $combos = @()
  if ($rawObj -and $rawObj.PSObject.Properties['combos'] -and $rawObj.combos) {
    foreach ($cb in @($rawObj.combos)) {
      $cbInstalled = Test-EmTroLyCatalogAppInstalled -App $cb -ModularStatus $ms -InstalledState $st
      $combos += [pscustomobject]@{
        Id           = [string]$cb.id
        Category     = if ($cb.PSObject.Properties['category']) { [string]$cb.category } else { 'all' }
        Name         = [string]$cb.name
        Badge        = if ($cb.PSObject.Properties['badge']) { [string]$cb.badge } else { '' }
        Description  = [string]$cb.description
        ButtonLabel  = if ($cb.PSObject.Properties['button_label']) { [string]$cb.button_label } else { 'Cài cả gói' }
        ActionType   = if ($cb.PSObject.Properties['action_type']) { [string]$cb.action_type } else { 'modular' }
        SkillPackId  = if ($cb.PSObject.Properties['skill_pack_id']) { [string]$cb.skill_pack_id } else { '' }
        Components   = if ($cb.PSObject.Properties['components']) { @($cb.components | ForEach-Object { [string]$_ }) } else { @() }
        Installed    = [bool]$cbInstalled
      }
    }
  }

  $apps = @()
  if ($rawObj -and $rawObj.PSObject.Properties['apps'] -and $rawObj.apps) {
    foreach ($ap in @($rawObj.apps)) {
      $isInst = Test-EmTroLyCatalogAppInstalled -App $ap -ModularStatus $ms -InstalledState $st
      $actType = if ($ap.PSObject.Properties['action_type']) { ([string]$ap.action_type).Trim().ToLowerInvariant() } else { 'coming_soon' }
      $apiSpecs = @(Resolve-EmTroLyAppApiKeySpecs -App $ap)
      $urlSpecs = @(Resolve-EmTroLyAppBaseUrlSpecs -App $ap)
      $envState = Get-EmTroLyAppEnvState -AppOrId $ap
      $apps += [pscustomobject]@{
        Id             = [string]$ap.id
        Name           = [string]$ap.name
        Category       = if ($ap.PSObject.Properties['category']) { [string]$ap.category } else { 'core' }
        Badge          = if ($ap.PSObject.Properties['badge']) { [string]$ap.badge } else { '' }
        Description    = [string]$ap.description
        Version        = if ($ap.PSObject.Properties['version']) { [string]$ap.version } else { '' }
        IconBg         = if ($ap.PSObject.Properties['icon_bg']) { [string]$ap.icon_bg } else { '#EFF6FF' }
        IconFg         = if ($ap.PSObject.Properties['icon_fg']) { [string]$ap.icon_fg } else { '#2563EB' }
        IconPath       = if ($ap.PSObject.Properties['icon_path']) { [string]$ap.icon_path } else { 'M 4,8 L 20,8 L 20,19 L 4,19 Z' }
        ActionType     = $actType
        SkillPackId    = if ($ap.PSObject.Properties['skill_pack_id']) { [string]$ap.skill_pack_id } else { '' }
        Components     = if ($ap.PSObject.Properties['components']) { @($ap.components | ForEach-Object { [string]$_ }) } else { @() }
        InstallScript  = if ($ap.PSObject.Properties['install_script']) { [string]$ap.install_script } else { '' }
        LaunchUrl      = if ($ap.PSObject.Properties['launch_url']) { [string]$ap.launch_url } else { '' }
        LaunchShortcut = if ($ap.PSObject.Properties['launch_shortcut']) { [string]$ap.launch_shortcut } else { '' }
        OpenView       = if ($ap.PSObject.Properties['open_view']) { [string]$ap.open_view } else { '' }
        UpdateSourceRepo = if ($ap.PSObject.Properties['update_source_repo']) { [string]$ap.update_source_repo } else { '' }
        Note           = if ($ap.PSObject.Properties['note']) { [string]$ap.note } else { '' }
        ApiKeys        = $apiSpecs
        BaseUrls       = $urlSpecs
        EnvPath        = [string]$envState.EnvPath
        ConfiguredKeyCount = [int]$envState.ConfiguredCount
        ConfiguredUrlCount = [int]$envState.ConfiguredUrlCount
        Installed      = [bool]$isInst
      }
    }
  }

  return [pscustomobject]@{
    CatalogPath = $catalogPath
    Categories  = $categories
    Combos      = $combos
    Apps        = $apps
  }
}

function Resolve-EmTroLySkillPacksCatalogPath([string]$PayloadRoot = '') {
  $candidates = @()
  if ($PayloadRoot) {
    $candidates += (Join-Path $PayloadRoot 'profiles\customer-skill-packs.json')
    $candidates += (Join-Path $PayloadRoot 'customer-skill-packs.json')
  }
  if ($PSScriptRoot) {
    $parent = Split-Path -Parent $PSScriptRoot
    if ($parent) {
      $candidates += (Join-Path $parent 'profiles\customer-skill-packs.json')
    }
  }
  if ($env:USERPROFILE) {
    $candidates += (Join-Path $env:USERPROFILE 'openclaw\module-catalog\profiles\customer-skill-packs.json')
    $candidates += (Join-Path $env:USERPROFILE '.openclaw\module-catalog\profiles\customer-skill-packs.json')
  }
  foreach ($cand in @($candidates | Select-Object -Unique)) {
    if ($cand -and (Test-Path -LiteralPath $cand -PathType Leaf)) { return $cand }
  }
  return ''
}

function Get-EmTroLySkillPackDetails {
  param(
    [Parameter(Mandatory=$true)][string]$PackId,
    [string]$PayloadRoot = ''
  )
  $catFile = Resolve-EmTroLySkillPacksCatalogPath -PayloadRoot $PayloadRoot
  if (-not $catFile) { return $null }
  try {
    $doc = [IO.File]::ReadAllText($catFile, [Text.Encoding]::UTF8) | ConvertFrom-Json
  } catch { return $null }
  $packMap = @{}
  foreach ($p in @($doc.packs)) {
    if ($p -and $p.id) { $packMap[[string]$p.id] = $p }
  }
  if (-not $packMap.ContainsKey($PackId)) { return $null }
  $excluded = @{}
  foreach ($ex in @($doc.internal_exclude)) {
    if ($ex) { $excluded[[string]$ex] = $true }
  }
  $visited = @{}
  $orderedPacks = New-Object System.Collections.Generic.List[string]
  $visit = $null
  $visit = {
    param([string]$TargetPackId)
    if (-not $packMap.ContainsKey($TargetPackId) -or $visited.ContainsKey($TargetPackId)) { return }
    $visited[$TargetPackId] = $true
    $pObj = $packMap[$TargetPackId]
    if ($pObj.PSObject.Properties['includes_packs'] -and $pObj.includes_packs) {
      foreach ($ch in @($pObj.includes_packs)) {
        if ($ch) { & $visit ([string]$ch) }
      }
    }
    [void]$orderedPacks.Add($TargetPackId)
  }
  & $visit $PackId
  $seenSkills = @{}
  $skills = New-Object System.Collections.Generic.List[string]
  foreach ($pidItem in $orderedPacks) {
    $pObj = $packMap[$pidItem]
    foreach ($sk in @($pObj.skills)) {
      $sName = ([string]$sk).Trim()
      if ($sName -and -not $excluded.ContainsKey($sName) -and -not $seenSkills.ContainsKey($sName)) {
        $seenSkills[$sName] = $true
        [void]$skills.Add($sName)
      }
    }
  }
  $rootPack = $packMap[$PackId]
  return [pscustomobject]@{
    Id          = $PackId
    Name        = [string]$rootPack.name
    Description = [string]$rootPack.description
    Packs       = @($orderedPacks.ToArray())
    Skills      = @($skills.ToArray())
    SkillCount  = $skills.Count
    CatalogPath = $catFile
  }
}

function Test-EmTroLySkillPackInstalled {
  param(
    [Parameter(Mandatory=$true)][string]$PackId,
    $InstalledState = $null,
    [string]$PayloadRoot = ''
  )
  $details = Get-EmTroLySkillPackDetails -PackId $PackId -PayloadRoot $PayloadRoot
  if (-not $details -or $details.SkillCount -eq 0) { return $false }
  $st = if ($InstalledState) { $InstalledState } elseif (Get-Command -Name 'Get-EmTroLyInstalledState' -ErrorAction Ignore) { Get-EmTroLyInstalledState } else { $null }
  $ocRoot = if ($st -and $st.Root -and (Test-Path -LiteralPath (Join-Path ([string]$st.Root) 'openclaw.json') -PathType Leaf)) {
    [string]$st.Root
  } elseif ($env:USERPROFILE -and (Test-Path -LiteralPath (Join-Path $env:USERPROFILE 'openclaw\openclaw.json') -PathType Leaf)) {
    Join-Path $env:USERPROFILE 'openclaw'
  } elseif ($env:USERPROFILE -and (Test-Path -LiteralPath (Join-Path $env:USERPROFILE '.openclaw\openclaw.json') -PathType Leaf)) {
    Join-Path $env:USERPROFILE '.openclaw'
  } else {
    ''
  }
  if ($ocRoot) {
    $wsSkills = Join-Path $ocRoot 'workspace\skills'
    foreach ($sk in $details.Skills) {
      if (-not (Test-Path -LiteralPath (Join-Path $wsSkills "$sk\SKILL.md") -PathType Leaf)) {
        return $false
      }
    }
    return $true
  }
  $localBase = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'EmTroLy' } elseif ($env:USERPROFILE) { Join-Path $env:USERPROFILE '.emtroly' } else { '' }
  if (-not $localBase) { return $false }
  $receipt = Join-Path $localBase "skill-packs\$PackId.json"
  if (-not (Test-Path -LiteralPath $receipt -PathType Leaf)) { return $false }
  $userHome = if ($env:USERPROFILE) { $env:USERPROFILE } else { [Environment]::GetFolderPath('UserProfile') }
  $codexSkills = Join-Path $userHome '.codex\skills'
  $agySkills = Join-Path $userHome '.agents\skills'
  foreach ($sk in $details.Skills) {
    if (-not ((Test-Path -LiteralPath (Join-Path $codexSkills "$sk\SKILL.md") -PathType Leaf) -or (Test-Path -LiteralPath (Join-Path $agySkills "$sk\SKILL.md") -PathType Leaf))) {
      return $false
    }
  }
  return $true
}

function Invoke-EmTroLySkillPack {
  param(
    [Parameter(Mandatory=$true)][string]$PackId,
    [string]$PayloadRoot = '',
    [string]$OpenClawRoot = '',
    [string]$HomeOverride = ''
  )
  $details = Get-EmTroLySkillPackDetails -PackId $PackId -PayloadRoot $PayloadRoot
  if (-not $details -or $details.SkillCount -eq 0) {
    throw "Không tìm thấy gói kỹ năng '$PackId' trong danh mục Kho Skill."
  }
  $repoBase = if ($PayloadRoot) { $PayloadRoot } elseif ($PSScriptRoot) { Split-Path -Parent $PSScriptRoot } else { '' }
  $applierPy = ''
  foreach ($cand in @(
    $(if ($repoBase) { Join-Path $repoBase 'native\apply_skill_pack.py' }),
    $(if ($OpenClawRoot) { Join-Path $OpenClawRoot 'apply_skill_pack.py' }),
    $(if ($env:USERPROFILE) { Join-Path $env:USERPROFILE 'openclaw\apply_skill_pack.py' })
  )) {
    if ($cand -and (Test-Path -LiteralPath $cand -PathType Leaf)) { $applierPy = $cand; break }
  }

  $pyExe = ''
  $pyCandidates = New-Object System.Collections.Generic.List[string]
  $depBase = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'MemberInstaller\dependencies' } else { '' }
  if ($depBase) {
    [void]$pyCandidates.Add((Join-Path $depBase 'python313\python.exe'))
    [void]$pyCandidates.Add((Join-Path $depBase 'python312\python.exe'))
  }
  if ($env:LOCALAPPDATA) {
    foreach ($pItem in @(Get-ChildItem (Join-Path $env:LOCALAPPDATA 'Programs\Python\*\python.exe') -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -ExpandProperty FullName)) {
      if ($pItem) { [void]$pyCandidates.Add([string]$pItem) }
    }
  }
  foreach ($cmdItem in @(Get-Command python.exe -All -CommandType Application -ErrorAction SilentlyContinue | Where-Object { $_.Source -and $_.Source -notlike '*\WindowsApps\*' } | Select-Object -ExpandProperty Source)) {
    if ($cmdItem) { [void]$pyCandidates.Add([string]$cmdItem) }
  }
  foreach ($candPy in $pyCandidates) {
    if ($candPy -and (Test-Path -LiteralPath $candPy -PathType Leaf)) { $pyExe = $candPy; break }
  }

  if ($applierPy -and $pyExe) {
    $pyArgs = @('-X', 'utf8', $applierPy, 'apply', '--pack', $PackId, '--catalog-file', $details.CatalogPath, '--json')
    if ($OpenClawRoot) { $pyArgs += @('--openclaw-root', $OpenClawRoot) }
    if ($HomeOverride) { $pyArgs += @('--home', $HomeOverride) }
    $prevSkEap = $ErrorActionPreference
    $prevSkEnc = [Console]::OutputEncoding
    $rawOut = ''
    $skExit = 1
    try {
      $ErrorActionPreference = 'Continue'
      [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
      $rawOut = (& $pyExe @pyArgs 2>&1 | Out-String)
      $skExit = $LASTEXITCODE
    } catch {
      $skExit = 1
    } finally {
      $ErrorActionPreference = $prevSkEap
      try { [Console]::OutputEncoding = $prevSkEnc } catch { }
    }
    if ($skExit -eq 0 -and $rawOut -match '(?s)\{.*\}') {
      $jsonText = $rawOut.Substring($rawOut.IndexOf('{'))
      $parsed = $jsonText | ConvertFrom-Json
      return [pscustomobject]@{
        Ok         = [bool]$parsed.ok
        PackId     = $PackId
        Name       = $details.Name
        SkillCount = [int]$parsed.skill_count
        Skills     = @($parsed.skills | ForEach-Object { [string]$_ })
        Targets    = $parsed.targets
      }
    }
  }

  # Pure PowerShell offline fallback when Python has not been installed yet on a fresh Windows PC
  $srcSkillsDir = ''
  foreach ($candSrc in @(
    $(if ($repoBase) { Join-Path $repoBase 'native\skills' }),
    $(if ($OpenClawRoot) { Join-Path $OpenClawRoot 'module-catalog\skills' }),
    $(if ($env:USERPROFILE) { Join-Path $env:USERPROFILE 'openclaw\module-catalog\skills' })
  )) {
    if ($candSrc -and (Test-Path -LiteralPath $candSrc -PathType Container)) { $srcSkillsDir = $candSrc; break }
  }
  if (-not $srcSkillsDir) { throw 'Không tìm thấy kho kỹ năng đóng gói sẵn (native/skills).' }
  $homeDir = if ($HomeOverride) { $HomeOverride } elseif ($env:USERPROFILE) { $env:USERPROFILE } else { [Environment]::GetFolderPath('UserProfile') }
  $ocDir = if ($OpenClawRoot) { $OpenClawRoot } elseif (Test-Path -LiteralPath (Join-Path $homeDir 'openclaw\openclaw.json') -PathType Leaf) { Join-Path $homeDir 'openclaw' } else { '' }
  $targetMap = [ordered]@{}
  if ($ocDir) { $targetMap['openclaw'] = (Join-Path $ocDir 'workspace\skills') }
  $targetMap['codex'] = (Join-Path $homeDir '.codex\skills')
  $targetMap['antigravity'] = (Join-Path $homeDir '.agents\skills')
  foreach ($k in $targetMap.Keys) {
    $destBase = $targetMap[$k]
    New-Item -ItemType Directory -Force -Path $destBase | Out-Null
    foreach ($sk in $details.Skills) {
      $srcSk = Join-Path $srcSkillsDir $sk
      $dstSk = Join-Path $destBase $sk
      if ((Test-Path -LiteralPath (Join-Path $srcSk 'SKILL.md') -PathType Leaf) -and ($srcSk -ine $dstSk)) {
        if (Test-Path -LiteralPath $dstSk) { Remove-Item -LiteralPath $dstSk -Recurse -Force -ErrorAction SilentlyContinue }
        Copy-Item -LiteralPath $srcSk -Destination $dstSk -Recurse -Force
      }
    }
  }
  $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
  $stateBase = if ($HomeOverride) { Join-Path $HomeOverride '.emtroly' } elseif ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'EmTroLy' } else { Join-Path $homeDir '.emtroly' }
  foreach ($pidRec in $details.Packs) {
    $recJson = (@{ id = $pidRec; status = 'installed'; skill_count = $details.SkillCount; skills = $details.Skills; targets = $targetMap } | ConvertTo-Json -Depth 6)
    $recFile = Join-Path $stateBase "skill-packs\$pidRec.json"
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $recFile) | Out-Null
    [IO.File]::WriteAllText($recFile, "$recJson`n", $utf8NoBom)
    if ($ocDir) {
      $ocRec = Join-Path $ocDir "module-state\$pidRec.json"
      New-Item -ItemType Directory -Force -Path (Split-Path -Parent $ocRec) | Out-Null
      [IO.File]::WriteAllText($ocRec, "$recJson`n", $utf8NoBom)
    }
  }
  return [pscustomobject]@{
    Ok         = $true
    PackId     = $PackId
    Name       = $details.Name
    SkillCount = $details.SkillCount
    Skills     = $details.Skills
    Targets    = $targetMap
  }
}

function Get-EmTroLyLastGitHubSkillSync {
  param([string]$HomeOverride = '')
  $candidates = @()
  if ($HomeOverride) {
    $candidates += (Join-Path $HomeOverride '.emtroly\github-skills-sync.json')
    $candidates += (Join-Path $HomeOverride 'openclaw\module-state\github-skills-sync.json')
  }
  if ($env:LOCALAPPDATA) {
    $candidates += (Join-Path $env:LOCALAPPDATA 'EmTroLy\github-skills-sync.json')
  }
  if ($env:USERPROFILE) {
    $candidates += (Join-Path $env:USERPROFILE 'openclaw\module-state\github-skills-sync.json')
  }
  foreach ($cand in $candidates) {
    if ($cand -and (Test-Path -LiteralPath $cand -PathType Leaf)) {
      try {
        $doc = [IO.File]::ReadAllText($cand, [Text.Encoding]::UTF8) | ConvertFrom-Json
        if ($doc -and $doc.synced_at) {
          $dt = [DateTimeOffset]::Parse([string]$doc.synced_at).ToLocalTime()
          return [pscustomobject]@{
            HasSync              = $true
            FormattedTime        = $dt.ToString('HH:mm dd/MM/yyyy')
            Repo                 = [string]$doc.repo
            FetchedCustomerCount = [int]$doc.fetched_customer_skills
            NewDiscoveredCount   = @($doc.new_discovered_skills).Count
          }
        }
      } catch { }
    }
  }
  return [pscustomobject]@{ HasSync = $false; FormattedTime = ''; Repo = 'nhuanlaptrinh/skills'; FetchedCustomerCount = 0; NewDiscoveredCount = 0 }
}

function Sync-EmTroLySkillsFromGitHub {
  param(
    [string]$PayloadRoot = '',
    [string]$OpenClawRoot = '',
    [string]$HomeOverride = '',
    [string]$ZipFile = ''
  )
  $repoBase = if ($PayloadRoot) { $PayloadRoot } elseif ($PSScriptRoot) { Split-Path -Parent $PSScriptRoot } else { '' }
  $catFile = Resolve-EmTroLySkillPacksCatalogPath -PayloadRoot $PayloadRoot
  $applierPy = ''
  foreach ($cand in @(
    $(if ($repoBase) { Join-Path $repoBase 'native\apply_skill_pack.py' }),
    $(if ($OpenClawRoot) { Join-Path $OpenClawRoot 'apply_skill_pack.py' }),
    $(if ($env:USERPROFILE) { Join-Path $env:USERPROFILE 'openclaw\apply_skill_pack.py' })
  )) {
    if ($cand -and (Test-Path -LiteralPath $cand -PathType Leaf)) { $applierPy = $cand; break }
  }

  $pyExe = ''
  $pyCandidates = New-Object System.Collections.Generic.List[string]
  $depBase = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'MemberInstaller\dependencies' } else { '' }
  if ($depBase) {
    [void]$pyCandidates.Add((Join-Path $depBase 'python313\python.exe'))
    [void]$pyCandidates.Add((Join-Path $depBase 'python312\python.exe'))
  }
  if ($env:LOCALAPPDATA) {
    foreach ($pItem in @(Get-ChildItem (Join-Path $env:LOCALAPPDATA 'Programs\Python\*\python.exe') -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -ExpandProperty FullName)) {
      if ($pItem) { [void]$pyCandidates.Add([string]$pItem) }
    }
  }
  foreach ($cmdItem in @(Get-Command python.exe -All -CommandType Application -ErrorAction SilentlyContinue | Where-Object { $_.Source -and $_.Source -notlike '*\WindowsApps\*' } | Select-Object -ExpandProperty Source)) {
    if ($cmdItem) { [void]$pyCandidates.Add([string]$cmdItem) }
  }
  foreach ($candPy in $pyCandidates) {
    if ($candPy -and (Test-Path -LiteralPath $candPy -PathType Leaf)) { $pyExe = $candPy; break }
  }

  if ($applierPy -and $pyExe) {
    $pyArgs = @('-X', 'utf8', $applierPy, 'sync-github', '--apply-all', '--json')
    if ($catFile) { $pyArgs += @('--catalog-file', $catFile) }
    if ($OpenClawRoot) { $pyArgs += @('--openclaw-root', $OpenClawRoot) }
    if ($HomeOverride) { $pyArgs += @('--home', $HomeOverride) }
    if ($ZipFile) { $pyArgs += @('--zip-file', $ZipFile) }
    $prevGhEap = $ErrorActionPreference
    $prevGhEnc = [Console]::OutputEncoding
    $rawOut = ''
    $ghExit = 1
    try {
      $ErrorActionPreference = 'Continue'
      [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
      $rawOut = (& $pyExe @pyArgs 2>&1 | Out-String)
      $ghExit = $LASTEXITCODE
    } catch {
      $rawOut = [string]$_.Exception.Message
      $ghExit = 1
    } finally {
      $ErrorActionPreference = $prevGhEap
      try { [Console]::OutputEncoding = $prevGhEnc } catch { }
    }
    if ($ghExit -ne 0) {
      throw "Không thể tải hoặc đồng bộ Kho Skill từ GitHub: $($rawOut.Trim())"
    }
    if ($rawOut -match '(?s)\{.*\}') {
      $jsonText = $rawOut.Substring($rawOut.IndexOf('{'))
      $parsed = $jsonText | ConvertFrom-Json
      return [pscustomobject]@{
        Ok                    = [bool]$parsed.ok
        Repo                  = [string]$parsed.repo
        FetchedCustomerSkills = [int]$parsed.fetched_customer_skills
        AppliedSkillCount     = [int]$parsed.skill_count
        NewDiscoveredSkills   = @($parsed.new_discovered_skills | ForEach-Object { [string]$_ })
        Targets               = $parsed.targets
      }
    }
  }

  throw 'Chưa tìm thấy Python runtime để giải nén an toàn gói cập nhật GitHub. Hãy cài đặt Em Trợ Lý hoặc Bộ Công Cụ Lập Trình AI trước.'
}

function Compare-EmTroLyVersion {
  param(
    [string]$Current = '',
    [string]$Target = ''
  )
  $parseParts = {
    param([string]$Raw)
    $clean = ([string]$Raw).Trim().TrimStart('v', 'V')
    $main = ($clean -split '[-+]')[0]
    $nums = @()
    foreach ($seg in @($main -split '\.')) {
      $val = 0
      if ([int]::TryParse($seg, [ref]$val)) { $nums += $val }
      else { $nums += 0 }
    }
    while ($nums.Count -lt 3) { $nums += 0 }
    return ,$nums
  }
  $a = & $parseParts $Current
  $b = & $parseParts $Target
  $maxLen = [Math]::Max($a.Count, $b.Count)
  for ($i = 0; $i -lt $maxLen; $i++) {
    $av = if ($i -lt $a.Count) { [int]$a[$i] } else { 0 }
    $bv = if ($i -lt $b.Count) { [int]$b[$i] } else { 0 }
    if ($av -lt $bv) { return -1 }
    if ($av -gt $bv) { return 1 }
  }
  return 0
}

function Get-EmTroLyOpenClawVersionInfo {
  param(
    [string]$PayloadRoot = '',
    [string]$OpenClawRoot = ''
  )
  $targetVer = '2026.12.12'
  try {
    $appVer = Get-EmTroLyAppVersion -PayloadRoot $PayloadRoot
    if ($appVer -and -not [string]::IsNullOrWhiteSpace([string]$appVer.OpenClawVersion)) {
      $targetVer = ([string]$appVer.OpenClawVersion).Trim()
    }
  } catch { }

  $userHome = if ($env:EMTROLY_TEST_USERPROFILE) { $env:EMTROLY_TEST_USERPROFILE } elseif ($env:USERPROFILE) { $env:USERPROFILE } else { '' }
  $root = if (-not [string]::IsNullOrWhiteSpace($OpenClawRoot)) {
    $OpenClawRoot
  } elseif ($userHome) {
    Join-Path $userHome 'openclaw'
  } else { '' }

  $emInstanceInstalled = ($root -and (Test-Path -LiteralPath (Join-Path $root 'openclaw.json') -PathType Leaf))
  $curVer = ''
  $externalInstalled = $false
  $externalCommand = ''
  if ($emInstanceInstalled) {
    # 1. Check installer-instance.json -> cli_entry -> package.json
    $instJson = Join-Path $root 'installer-instance.json'
    if (Test-Path -LiteralPath $instJson -PathType Leaf) {
      try {
        $instObj = [IO.File]::ReadAllText($instJson, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
        if ($instObj -and $instObj.cli_entry) {
          $pkgPath = Join-Path (Split-Path -Parent ([string]$instObj.cli_entry)) 'package.json'
          if (Test-Path -LiteralPath $pkgPath -PathType Leaf) {
            $pkg = [IO.File]::ReadAllText($pkgPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
            if ($pkg -and $pkg.version) { $curVer = ([string]$pkg.version).Trim() }
          }
        }
      } catch { }
    }
    # 2. Fallback: scan runtime\*\node_modules\openclaw\package.json (newest first)
    if (-not $curVer) {
      $rtBase = Join-Path $root 'runtime'
      if (Test-Path -LiteralPath $rtBase -PathType Container) {
        foreach ($rtDir in @(Get-ChildItem -LiteralPath $rtBase -Directory -ErrorAction SilentlyContinue | Sort-Object LastWriteTimeUtc -Descending)) {
          $pCand = Join-Path $rtDir.FullName 'node_modules\openclaw\package.json'
          if (Test-Path -LiteralPath $pCand -PathType Leaf) {
            try {
              $pObj = [IO.File]::ReadAllText($pCand, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
              if ($pObj -and $pObj.version) { $curVer = ([string]$pObj.version).Trim(); break }
            } catch { }
          }
          $entryCand = Join-Path $rtDir.FullName 'node_modules\openclaw\openclaw.mjs'
          if (($rtDir.Name -match '^\d+\.\d+\.\d+') -and (Test-Path -LiteralPath $entryCand -PathType Leaf)) {
            $curVer = $rtDir.Name
            break
          }
        }
      }
    }
  } else {
    # 3. Check if OpenClaw was installed manually on the PC (e.g. ~/.openclaw or global npm openclaw)
    $dotOpenClawCfg = if ($userHome) { Join-Path $userHome '.openclaw\openclaw.json' } else { '' }
    $hasDotOpenClaw = ($dotOpenClawCfg -and (Test-Path -LiteralPath $dotOpenClawCfg -PathType Leaf))
    $ownShimDir = if ($env:LOCALAPPDATA) { (Join-Path $env:LOCALAPPDATA 'OpenClaw\bin').TrimEnd('\') } else { '' }
    $hostUserProfile = [Environment]::GetFolderPath('UserProfile')
    $defaultHostRoaming = if ($hostUserProfile) { (Join-Path $hostUserProfile 'AppData\Roaming').TrimEnd('\') } else { '' }
    $roamingCand = if ($env:EMTROLY_TEST_APPDATA) {
      $env:EMTROLY_TEST_APPDATA
    } elseif ($env:APPDATA -and (-not $userHome -or $userHome.TrimEnd('\') -ieq $hostUserProfile.TrimEnd('\') -or $env:APPDATA.TrimEnd('\') -ine $defaultHostRoaming)) {
      $env:APPDATA
    } elseif ($userHome) {
      Join-Path $userHome 'AppData\Roaming'
    } else { '' }
    $npmGlobalPkg = if ($roamingCand) { Join-Path $roamingCand 'npm\node_modules\openclaw\package.json' } else { '' }
    if ($npmGlobalPkg -and (Test-Path -LiteralPath $npmGlobalPkg -PathType Leaf)) {
      try {
        $gObj = [IO.File]::ReadAllText($npmGlobalPkg, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
        if ($gObj -and $gObj.version) {
          $curVer = ([string]$gObj.version).Trim()
          $externalInstalled = $true
          $externalCommand = Join-Path (Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $npmGlobalPkg))) 'openclaw.cmd'
        }
      } catch { }
    }
    if (-not $externalInstalled) {
      foreach ($cmdCand in @(Get-Command openclaw.cmd, openclaw.exe, openclaw -CommandType Application -ErrorAction Ignore)) {
        if (-not $cmdCand.Source -or -not (Test-Path -LiteralPath $cmdCand.Source -PathType Leaf)) { continue }
        $cDir = (Split-Path -Parent $cmdCand.Source).TrimEnd('\')
        if ($ownShimDir -and $cDir -ieq $ownShimDir) { continue }
        $siblingPkg = Join-Path $cDir 'node_modules\openclaw\package.json'
        if (Test-Path -LiteralPath $siblingPkg -PathType Leaf) {
          try {
            $sObj = [IO.File]::ReadAllText($siblingPkg, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
            if ($sObj -and $sObj.version) {
              $curVer = ([string]$sObj.version).Trim()
              $externalInstalled = $true
              $externalCommand = $cmdCand.Source
              break
            }
          } catch { }
        }
        if ($hasDotOpenClaw) {
          $externalInstalled = $true
          $externalCommand = $cmdCand.Source
          try {
            $psiOc = New-Object System.Diagnostics.ProcessStartInfo
            $psiOc.FileName = if ($cmdCand.Source -match '\.(cmd|bat)$') { Join-Path $env:SystemRoot 'System32\cmd.exe' } else { $cmdCand.Source }
            $psiOc.Arguments = if ($cmdCand.Source -match '\.(cmd|bat)$') { '/d /s /c ""' + $cmdCand.Source + '" --version"' } else { '--version' }
            $psiOc.UseShellExecute = $false
            $psiOc.CreateNoWindow = $true
            $psiOc.RedirectStandardOutput = $true
            $psiOc.RedirectStandardError = $true
            $pOc = [System.Diagnostics.Process]::Start($psiOc)
            if ($pOc.WaitForExit(5000) -and $pOc.ExitCode -eq 0) {
              $outOc = ($pOc.StandardOutput.ReadToEnd() + ' ' + $pOc.StandardError.ReadToEnd()).Trim()
              $mOc = [regex]::Match($outOc, '(\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?)')
              if ($mOc.Success) { $curVer = $mOc.Groups[1].Value }
            } else {
              try { if (-not $pOc.HasExited) { $pOc.Kill() } } catch { }
            }
            try { $pOc.Dispose() } catch { }
          } catch { }
          break
        }
      }
    }
  }

  $installed = ($emInstanceInstalled -or $externalInstalled)
  $needsUpgrade = $false
  $isUpToDate = $false
  $isHigher = $false
  if ($installed -and $curVer) {
    $cmp = Compare-EmTroLyVersion -Current $curVer -Target $targetVer
    $needsUpgrade = ($cmp -lt 0)
    $isUpToDate = ($cmp -ge 0)
    $isHigher = ($cmp -gt 0)
  }

  return [pscustomobject]@{
    Installed                = [bool]$installed
    EmTroLyInstanceInstalled = [bool]$emInstanceInstalled
    ExternalInstalled        = [bool]$externalInstalled
    ExternalCommand          = $externalCommand
    InstalledVersion         = $curVer
    TargetVersion            = $targetVer
    NeedsUpgrade             = [bool]$needsUpgrade
    IsUpToDate               = [bool]$isUpToDate
    IsHigherVersion          = [bool]$isHigher
    Root                     = $root
  }
}

function Set-EmTroLyTlsSecurityProtocol {
  try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]3072 -bor [Net.SecurityProtocolType]12288
  } catch {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  }
}

function Test-EmTroLyTrustedGitHubUrl {
  param(
    [string]$Url = '',
    [bool]$AllowLoopback = $false
  )
  if ([string]::IsNullOrWhiteSpace($Url)) { return $false }
  $parsed = $null
  if (-not [uri]::TryCreate($Url.Trim(), [System.UriKind]::Absolute, [ref]$parsed)) { return $false }
  if ($AllowLoopback -and $parsed.Scheme -ieq 'http' -and $parsed.Host -ieq '127.0.0.1') {
    return $true
  }
  if ($parsed.Scheme -ine 'https') { return $false }
  $hostLower = ([string]$parsed.Host).ToLowerInvariant()
  if ($hostLower -eq 'github.com' -or
      $hostLower -eq 'api.github.com' -or
      $hostLower.EndsWith('.github.com') -or
      $hostLower.EndsWith('.githubusercontent.com')) {
    return $true
  }
  return $false
}

function Get-EmTroLyAppUpdateInfo {
  param(
    [string]$PayloadRoot = '',
    [string]$CurrentVersion = '',
    [string]$Repo = 'workanhlaptrinh123/installer_emtroly',
    [string]$ApiBaseUrl = ''
  )
  Set-EmTroLyTlsSecurityProtocol
  $curVer = if (-not [string]::IsNullOrWhiteSpace($CurrentVersion)) {
    $CurrentVersion.Trim().TrimStart('v', 'V')
  } else {
    (Get-EmTroLyAppVersion -PayloadRoot $PayloadRoot).InstallerVersion
  }

  $effectiveApiBase = if (-not [string]::IsNullOrWhiteSpace($ApiBaseUrl)) {
    $ApiBaseUrl.Trim().TrimEnd('/')
  } elseif (-not [string]::IsNullOrWhiteSpace($env:EMTROLY_UPDATE_API_BASE)) {
    $env:EMTROLY_UPDATE_API_BASE.Trim().TrimEnd('/')
  } else {
    "https://api.github.com/repos/$Repo/releases"
  }

  $allowLoopback = ((-not [string]::IsNullOrWhiteSpace($ApiBaseUrl)) -or (-not [string]::IsNullOrWhiteSpace($env:EMTROLY_UPDATE_API_BASE))) -and
    ($effectiveApiBase -match '^http://127\.0\.0\.1:\d+')

  if (-not (Test-EmTroLyTrustedGitHubUrl -Url "$effectiveApiBase/latest" -AllowLoopback $allowLoopback)) {
    return [pscustomobject]@{
      Ok             = $false
      HasUpdate      = $false
      BuildingAssets = $false
      CurrentVersion = $curVer
      LatestVersion  = ''
      TagName        = ''
      DownloadUrl    = ''
      Sha256Url      = ''
      ReleasePageUrl = ''
      AssetSizeBytes = 0L
      ReleaseNotes   = ''
      Message        = 'Địa chỉ máy chủ kiểm tra cập nhật không hợp lệ (chỉ chấp nhận GitHub chính thức).'
    }
  }

  $latestVer = ''
  $tagName = ''
  $downloadUrl = ''
  $sha256Url = ''
  $releasePageUrl = "https://github.com/$Repo/releases/latest"
  $assetSize = 0L
  $releaseNotes = ''
  $apiErrMsg = ''

  try {
    $headers = @{
      'User-Agent' = 'AnhLapTrinh-EmTroLy-Updater/1.0'
      'Accept'     = 'application/vnd.github+json'
    }
    $rel = Invoke-RestMethod -UseBasicParsing -Method Get -Uri "$effectiveApiBase/latest" -Headers $headers -TimeoutSec 12 -MaximumRedirection 3
    if ($rel -and $rel.tag_name) {
      $tagName = ([string]$rel.tag_name).Trim()
      $latestVer = $tagName.TrimStart('v', 'V')
      if ($rel.html_url) { $releasePageUrl = ([string]$rel.html_url).Trim() }
      if ($rel.body) {
        $cleanNotes = ([string]$rel.body).Trim()
        if ($cleanNotes.Length -gt 500) { $cleanNotes = $cleanNotes.Substring(0, 500).TrimEnd() + '...' }
        $releaseNotes = $cleanNotes
      }
      $exeAsset = @($rel.assets | Where-Object { $_.name -eq 'emtroly.exe' } | Select-Object -First 1)
      $shaAsset = @($rel.assets | Where-Object { $_.name -eq 'emtroly.exe.sha256' } | Select-Object -First 1)
      if ($exeAsset.Count -gt 0 -and $exeAsset[0].browser_download_url) {
        $downloadUrl = ([string]$exeAsset[0].browser_download_url).Trim()
        if ($exeAsset[0].size) { $assetSize = [long]$exeAsset[0].size }
      }
      if ($shaAsset.Count -gt 0 -and $shaAsset[0].browser_download_url) {
        $sha256Url = ([string]$shaAsset[0].browser_download_url).Trim()
      }
    }
  } catch {
    $apiErrMsg = [string]$_.Exception.Message
  }

  # Automatic CDN fallback if GitHub REST API rate-limits anonymous IPs (HTTP 403 / 429)
  if ([string]::IsNullOrWhiteSpace($latestVer) -and -not $allowLoopback -and $effectiveApiBase -eq "https://api.github.com/repos/$Repo/releases") {
    try {
      $cdnBase = "https://github.com/$Repo/releases/latest/download"
      $manifestResp = Invoke-WebRequest -UseBasicParsing -Method Get -Uri "$cdnBase/MANIFEST.txt" -Headers @{ 'User-Agent' = 'AnhLapTrinh-EmTroLy-Updater/1.0' } -TimeoutSec 12
      $manifestTxt = if ($manifestResp.Content -is [byte[]]) { [System.Text.Encoding]::UTF8.GetString($manifestResp.Content) } else { [string]$manifestResp.Content }
      $verMatch = [regex]::Match($manifestTxt, '(?m)^installer_version=([0-9]+\.[0-9]+\.[0-9]+(?:\.[0-9]+)?)\s*$')
      if ($verMatch.Success) {
        $latestVer = $verMatch.Groups[1].Value.Trim()
        $tagName = "v$latestVer"
        $downloadUrl = "https://github.com/$Repo/releases/download/$tagName/emtroly.exe"
        $sha256Url = "https://github.com/$Repo/releases/download/$tagName/emtroly.exe.sha256"
        $releasePageUrl = "https://github.com/$Repo/releases/tag/$tagName"
      }
    } catch { }
  }

  if ([string]::IsNullOrWhiteSpace($latestVer) -or $latestVer -notmatch '^[0-9]+\.[0-9]+\.[0-9]+(\.[0-9]+)?$') {
    return [pscustomobject]@{
      Ok             = $false
      HasUpdate      = $false
      BuildingAssets = $false
      CurrentVersion = $curVer
      LatestVersion  = ''
      TagName        = ''
      DownloadUrl    = ''
      Sha256Url      = ''
      ReleasePageUrl = $releasePageUrl
      AssetSizeBytes = 0L
      ReleaseNotes   = ''
      Message        = 'Không kiểm tra được phiên bản mới trên GitHub. Vui lòng kiểm tra kết nối mạng rồi thử lại.'
    }
  }

  $cmp = Compare-EmTroLyVersion -Current $curVer -Target $latestVer
  if ($cmp -lt 0) {
    $validUrls = (Test-EmTroLyTrustedGitHubUrl -Url $downloadUrl -AllowLoopback $allowLoopback) -and
                 (Test-EmTroLyTrustedGitHubUrl -Url $sha256Url -AllowLoopback $allowLoopback)
    if (-not $validUrls) {
      return [pscustomobject]@{
        Ok             = $true
        HasUpdate      = $false
        BuildingAssets = $true
        CurrentVersion = $curVer
        LatestVersion  = $latestVer
        TagName        = $(if ($tagName) { $tagName } else { "v$latestVer" })
        DownloadUrl    = ''
        Sha256Url      = ''
        ReleasePageUrl = $releasePageUrl
        AssetSizeBytes = 0L
        ReleaseNotes   = $releaseNotes
        Message        = "Phiên bản mới v$latestVer vừa được tạo trên GitHub và đang hoàn tất đóng gói — vui lòng thử lại sau ít phút."
      }
    }
    return [pscustomobject]@{
      Ok             = $true
      HasUpdate      = $true
      BuildingAssets = $false
      CurrentVersion = $curVer
      LatestVersion  = $latestVer
      TagName        = $(if ($tagName) { $tagName } else { "v$latestVer" })
      DownloadUrl    = $downloadUrl
      Sha256Url      = $sha256Url
      ReleasePageUrl = $releasePageUrl
      AssetSizeBytes = $assetSize
      ReleaseNotes   = $releaseNotes
      Message        = "Đã có phiên bản mới Em Trợ Lý v$latestVer trên GitHub (phiên bản hiện tại: v$curVer)."
    }
  }

  return [pscustomobject]@{
    Ok             = $true
    HasUpdate      = $false
    BuildingAssets = $false
    CurrentVersion = $curVer
    LatestVersion  = $latestVer
    TagName        = $(if ($tagName) { $tagName } else { "v$latestVer" })
    DownloadUrl    = $downloadUrl
    Sha256Url      = $sha256Url
    ReleasePageUrl = $releasePageUrl
    AssetSizeBytes = $assetSize
    ReleaseNotes   = $releaseNotes
    Message        = "Bạn đang sử dụng phiên bản Em Trợ Lý mới nhất (v$curVer)."
  }
}

function Install-EmTroLyAppUpdate {
  param(
    [Parameter(Mandatory=$true)]$UpdateInfo,
    [string]$StatusFile = '',
    [string]$OutDir = '',
    [switch]$AllowLoopback
  )
  Set-EmTroLyTlsSecurityProtocol
  $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
  $writeProgress = {
    param([string]$Txt)
    if (-not [string]::IsNullOrWhiteSpace($StatusFile)) {
      [void](Write-EmTroLySharedStatusFile -Path $StatusFile -Text $Txt)
    }
  }

  $loopbackOk = [bool]$AllowLoopback -or ((-not [string]::IsNullOrWhiteSpace($env:EMTROLY_UPDATE_API_BASE)) -and ($env:EMTROLY_UPDATE_API_BASE -match '^http://127\.0\.0\.1:\d+'))
  $dlUrl = ([string](Get-SafeProp $UpdateInfo 'DownloadUrl')).Trim()
  $shaUrl = ([string](Get-SafeProp $UpdateInfo 'Sha256Url')).Trim()
  $verRaw = ([string](Get-SafeProp $UpdateInfo 'LatestVersion')).Trim().TrimStart('v', 'V')
  if (-not $verRaw -or $verRaw -notmatch '^[0-9]+\.[0-9]+\.[0-9]+(\.[0-9]+)?$') {
    throw 'Thông tin phiên bản cập nhật không hợp lệ.'
  }
  if (-not (Test-EmTroLyTrustedGitHubUrl -Url $dlUrl -AllowLoopback $loopbackOk) -or
      -not (Test-EmTroLyTrustedGitHubUrl -Url $shaUrl -AllowLoopback $loopbackOk)) {
    throw 'Đường dẫn tải bản cập nhật không thuộc máy chủ GitHub chính thức.'
  }

  & $writeProgress "Đang xác minh mã kiểm tra an toàn SHA-256 cho bản v$verRaw..."
  $shaResp = Invoke-WebRequest -UseBasicParsing -Method Get -Uri $shaUrl -Headers @{ 'User-Agent' = 'AnhLapTrinh-EmTroLy-Updater/1.0' } -TimeoutSec 25
  $shaContent = if ($shaResp.Content -is [byte[]]) { [System.Text.Encoding]::UTF8.GetString($shaResp.Content) } else { [string]$shaResp.Content }
  $shaMatch = [regex]::Match($shaContent, '(?i)\b([a-f0-9]{64})\b')
  if (-not $shaMatch.Success) {
    throw 'Không đọc được mã kiểm tra toàn vẹn SHA-256 chính thức từ GitHub Release.'
  }
  $expectedHash = $shaMatch.Groups[1].Value.ToLowerInvariant()

  $isDefaultCache = [string]::IsNullOrWhiteSpace($OutDir)
  $workDir = if (-not $isDefaultCache) {
    [IO.Path]::GetFullPath($OutDir)
  } elseif ($env:LOCALAPPDATA) {
    Join-Path $env:LOCALAPPDATA 'AnhLapTrinh\EmTroLy\bootstrap'
  } else {
    Join-Path ([IO.Path]::GetTempPath()) 'EmTroLy-Updates'
  }
  [void][IO.Directory]::CreateDirectory($workDir)
  $safeVer = [regex]::Replace($verRaw, '[^0-9A-Za-z._-]', '')
  $targetExe = Join-Path $workDir "emtroly-v$safeVer.exe"

  if (Test-Path -LiteralPath $targetExe -PathType Leaf) {
    $existingHash = (Get-FileHash -LiteralPath $targetExe -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($existingHash -eq $expectedHash) {
      & $writeProgress "Đã xác minh bản cập nhật v$verRaw sẵn sàng (100%)!"
      try { Unblock-File -LiteralPath $targetExe -ErrorAction SilentlyContinue } catch { }
      return [pscustomobject]@{
        Ok      = $true
        ExePath = $targetExe
        Sha256  = $expectedHash
        Version = $verRaw
      }
    }
  }

  $tmpExe = "$targetExe.part-" + [guid]::NewGuid().ToString('N').Substring(0, 8)
  try {
    $req = [System.Net.HttpWebRequest]::Create([uri]$dlUrl)
    $req.Method = 'GET'
    $req.AllowAutoRedirect = $true
    $req.UserAgent = 'AnhLapTrinh-EmTroLy-Updater/1.0'
    $req.Timeout = 600000
    $req.ReadWriteTimeout = 120000

    $resp = $req.GetResponse()
    try {
      if (-not (Test-EmTroLyTrustedGitHubUrl -Url ([string]$resp.ResponseUri) -AllowLoopback $loopbackOk)) {
        throw "Máy chủ chuyển hướng tải về không hợp lệ: $($resp.ResponseUri.Host)"
      }
      $totalBytes = [long]$resp.ContentLength
      if ($totalBytes -le 0) {
        $hintSize = [long](Get-SafeProp $UpdateInfo 'AssetSizeBytes')
        if ($hintSize -gt 0) { $totalBytes = $hintSize }
      }
      $inStream = $resp.GetResponseStream()
      try {
        $outStream = New-Object System.IO.FileStream($tmpExe, [System.IO.FileMode]::Create, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None, 262144)
        try {
          $buffer = New-Object byte[] 65536
          $readTotal = 0L
          $lastTick = [Environment]::TickCount - 500
          while (($n = $inStream.Read($buffer, 0, $buffer.Length)) -gt 0) {
            $outStream.Write($buffer, 0, $n)
            $readTotal += $n
            $now = [Environment]::TickCount
            if (($now - $lastTick) -ge 150 -or ($totalBytes -gt 0 -and $readTotal -ge $totalBytes)) {
              $lastTick = $now
              $mbDone = ($readTotal / 1MB).ToString('0.0')
              if ($totalBytes -gt 0) {
                $pct = [int][Math]::Min(96L, [Math]::Max(5L, [long](($readTotal * 96L) / $totalBytes)))
                $mbAll = ($totalBytes / 1MB).ToString('0.0')
                & $writeProgress "Đang tải bản cập nhật v$verRaw... $pct% ($mbDone / $mbAll MB)"
              } else {
                & $writeProgress "Đang tải bản cập nhật v$verRaw... ($mbDone MB)"
              }
            }
          }
        } finally {
          $outStream.Dispose()
        }
      } finally {
        $inStream.Dispose()
      }
    } finally {
      $resp.Close()
    }

    & $writeProgress "Đang kiểm tra mã toàn vẹn SHA-256 của bản v$verRaw... 98%"
    $actualHash = (Get-FileHash -LiteralPath $tmpExe -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actualHash -ne $expectedHash) {
      throw 'Mã kiểm tra SHA-256 của bản cập nhật không khớp. Đã hủy để bảo vệ an toàn máy tính.'
    }

    Move-Item -LiteralPath $tmpExe -Destination $targetExe -Force
    try { Unblock-File -LiteralPath $targetExe -ErrorAction SilentlyContinue } catch { }

    if ($isDefaultCache) {
      $targetLeaf = Split-Path -Leaf $targetExe
      foreach ($oldFile in @(Get-ChildItem -LiteralPath $workDir -Filter 'emtroly-*.exe' -File -ErrorAction SilentlyContinue)) {
        if ($oldFile.Name -ine $targetLeaf) {
          Remove-Item -LiteralPath $oldFile.FullName -Force -ErrorAction SilentlyContinue
        }
      }
    }

    & $writeProgress "Đã tải xong & xác minh an toàn bản v$verRaw (100%)! Đang mở phiên bản mới..."
    return [pscustomobject]@{
      Ok      = $true
      ExePath = $targetExe
      Sha256  = $expectedHash
      Version = $verRaw
    }
  } finally {
    if (Test-Path -LiteralPath $tmpExe -PathType Leaf) {
      Remove-Item -LiteralPath $tmpExe -Force -ErrorAction SilentlyContinue
    }
  }
}

function Start-EmTroLyUpdatedInstallerHandoff {
  param(
    [Parameter(Mandatory=$true)][string]$InstallerExePath,
    [int]$WaitParentPid = 0
  )
  if (-not (Test-Path -LiteralPath $InstallerExePath -PathType Leaf)) {
    throw 'Không tìm thấy tệp bộ cài mới để khởi chạy.'
  }
  $psExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
  $workDir = Split-Path -Parent ([IO.Path]::GetFullPath($InstallerExePath))
  $escapedExe = $InstallerExePath.Replace("'", "''")
  $escapedDir = $workDir.Replace("'", "''")
  $cmdScript = "if ($WaitParentPid -gt 0) { try { Wait-Process -Id $WaitParentPid -Timeout 12 -ErrorAction SilentlyContinue } catch {} }; Start-Sleep -Milliseconds 250; Start-Process -FilePath '$escapedExe' -WorkingDirectory '$escapedDir'"
  $encoded = [Convert]::ToBase64String([System.Text.Encoding]::Unicode.GetBytes($cmdScript))
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = $psExe
  $psi.Arguments = "-NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -EncodedCommand $encoded"
  $psi.WorkingDirectory = $workDir
  $psi.UseShellExecute = $false
  $psi.CreateNoWindow = $true
  $psi.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
  [void][System.Diagnostics.Process]::Start($psi)
}

function Sync-EmTroLyInstalledUiIfNewer {
  param([string]$PayloadRoot = '')
  if (-not $env:LOCALAPPDATA -or [string]::IsNullOrWhiteSpace($PayloadRoot) -or -not (Test-Path -LiteralPath $PayloadRoot -PathType Container)) {
    return $false
  }
  $emUiDir = Join-Path $env:LOCALAPPDATA 'EmTroLyUI'
  $installedWizard = Join-Path $emUiDir 'windows-installer\wizard.ps1'
  if (-not (Test-Path -LiteralPath $installedWizard -PathType Leaf)) {
    return $false
  }
  try {
    if ([IO.Path]::GetFullPath($PayloadRoot).TrimEnd('\') -ieq [IO.Path]::GetFullPath($emUiDir).TrimEnd('\')) {
      return $false
    }
    $curUiVer = (Get-EmTroLyAppVersion -PayloadRoot $emUiDir).InstallerVersion
    $newPayloadVer = (Get-EmTroLyAppVersion -PayloadRoot $PayloadRoot).InstallerVersion
    if ((Compare-EmTroLyVersion -Current $curUiVer -Target $newPayloadVer) -lt 0) {
      [void](Install-EmTroLyAppShortcut -PayloadRoot $PayloadRoot)
      return $true
    }
  } catch { }
  return $false
}

function Sanitize-WizardFailureSummary {
  param(
    [string]$Summary = '',
    [int]$ExitCode = 1,
    [int]$LastStepIndex = 0
  )
  $text = if ($Summary) { $Summary.Trim() } else { '' }
  if (-not $text -or $text -match '^(?i)Đang(\s|\.\.\.|…|$)') {
    $stepLabel = if ($LastStepIndex -gt 0) { "Bước $LastStepIndex" } else { 'quá trình cài đặt' }
    if ($text) {
      return "Quá trình thực hiện ở $stepLabel bị gián đoạn trước khi hoàn tất (mã thoát $ExitCode) trong lúc: $text"
    }
    return "Quá trình thực hiện ở $stepLabel bị gián đoạn bất thường (mã thoát $ExitCode)."
  }
  return $text
}

function New-UnexpectedExitDiagnosticPayload {
  param(
    [string]$Summary = '',
    [int]$ExitCode = 1,
    [int]$LastStepIndex = 0
  )
  $cleanSummary = Sanitize-WizardFailureSummary -Summary $Summary -ExitCode $ExitCode -LastStepIndex $LastStepIndex
  $stageName = switch ($LastStepIndex) {
    1 { 'telegram' }
    2 { 'editor' }
    3 { 'dependencies' }
    4 { 'install' }
    5 { 'zalo-verify' }
    default { 'install' }
  }
  $tailText = ''
  $latestLog = ''
  try {
    if ($env:LOCALAPPDATA) {
      $latestLog = Join-Path (Join-Path (Join-Path $env:LOCALAPPDATA 'EmTroLyUI') 'logs') 'install-latest.log'
      if (Test-Path -LiteralPath $latestLog -PathType Leaf) {
        $tailLines = @(Get-Content -LiteralPath $latestLog -Tail 25 -Encoding UTF8 -ErrorAction SilentlyContinue)
        if ($tailLines.Count -gt 0) {
          $joined = $tailLines -join "`r`n"
          $tailText = if (Get-Command -Name 'Remove-SensitiveStrings' -ErrorAction Ignore) {
            Remove-SensitiveStrings -Text $joined
          } else {
            $joined
          }
        }
      }
    }
  } catch { }
  if (-not $tailText) {
    $tailText = "Background runner exited with code $ExitCode without producing a diagnostic file."
  }
  return [pscustomobject]@{
    timestamp = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
    stage = $stageName
    code = "runner-unexpected-exit-$ExitCode"
    friendlyMessage = $cleanSummary
    summary = $cleanSummary
    autoHealSummary = ''
    nextAction = 'Bấm "Tự sửa lỗi bằng Codex" hoặc "Quay lại kiểm tra cấu hình" rồi cài đặt lại. Nếu máy vừa mất mạng hoặc phần mềm diệt virus chặn tải file, hãy thử lại sau ít giây.'
    technicalDetail = $tailText
    installLogPath = $latestLog
  }
}

function Get-EmTroLyAutoUpgradeStateDir {
  param([string]$OpenClawRoot = '')
  if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
    return (Join-Path $env:LOCALAPPDATA 'EmTroLy')
  }
  if (-not [string]::IsNullOrWhiteSpace($OpenClawRoot)) {
    return $OpenClawRoot
  }
  if (-not [string]::IsNullOrWhiteSpace($env:USERPROFILE)) {
    return (Join-Path $env:USERPROFILE '.emtroly')
  }
  return $env:TEMP
}

function Set-EmTroLyPendingOpenClawAutoUpgrade {
  param(
    [string]$FromVersion = '',
    [string]$ToVersion = '',
    [string]$StateDir = ''
  )
  try {
    $dir = if ($StateDir) { $StateDir } else { Get-EmTroLyAutoUpgradeStateDir }
    if (-not $dir) { return $false }
    [void][IO.Directory]::CreateDirectory($dir)
    $path = Join-Path $dir 'pending-openclaw-auto-upgrade.json'
    $doc = @{
      requestedAt = (Get-Date).ToUniversalTime().ToString('o')
      fromVersion = [string]$FromVersion
      toVersion = [string]$ToVersion
    } | ConvertTo-Json -Compress
    [IO.File]::WriteAllText($path, $doc, [Text.UTF8Encoding]::new($false))
    return $true
  } catch {
    return $false
  }
}

function Consume-EmTroLyPendingOpenClawAutoUpgrade {
  param([string]$StateDir = '')
  try {
    $dir = if ($StateDir) { $StateDir } else { Get-EmTroLyAutoUpgradeStateDir }
    if (-not $dir) { return $null }
    $path = Join-Path $dir 'pending-openclaw-auto-upgrade.json'
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { return $null }
    $parsed = $null
    try {
      $raw = [IO.File]::ReadAllText($path, [System.Text.Encoding]::UTF8)
      if ($raw) { $parsed = $raw | ConvertFrom-Json }
    } catch { }
    try { Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue } catch { }
    if ($null -eq $parsed) { return [pscustomobject]@{ requested = $true } }
    return $parsed
  } catch {
    return $null
  }
}

function Test-EmTroLyOpenClawAutoUpgradeAttempted {
  param(
    [Parameter(Mandatory=$true)][string]$TargetVersion,
    [string]$StateDir = ''
  )
  if ([string]::IsNullOrWhiteSpace($TargetVersion)) { return $false }
  try {
    $dir = if ($StateDir) { $StateDir } else { Get-EmTroLyAutoUpgradeStateDir }
    if (-not $dir) { return $false }
    $path = Join-Path $dir 'openclaw-auto-upgrade-state.json'
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { return $false }
    $obj = [IO.File]::ReadAllText($path, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
    if (-not $obj -or -not $obj.PSObject.Properties['targets'] -or -not $obj.targets) { return $false }
    $prop = $obj.targets.PSObject.Properties[$TargetVersion.Trim()]
    return ($null -ne $prop -and $null -ne $prop.Value)
  } catch {
    return $false
  }
}

function Set-EmTroLyOpenClawAutoUpgradeAttempted {
  param(
    [Parameter(Mandatory=$true)][string]$TargetVersion,
    [string]$Status = 'started',
    [string]$StateDir = ''
  )
  if ([string]::IsNullOrWhiteSpace($TargetVersion)) { return $false }
  try {
    $dir = if ($StateDir) { $StateDir } else { Get-EmTroLyAutoUpgradeStateDir }
    if (-not $dir) { return $false }
    [void][IO.Directory]::CreateDirectory($dir)
    $path = Join-Path $dir 'openclaw-auto-upgrade-state.json'
    $targets = @{}
    if (Test-Path -LiteralPath $path -PathType Leaf) {
      try {
        $prev = [IO.File]::ReadAllText($path, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
        if ($prev -and $prev.PSObject.Properties['targets'] -and $prev.targets) {
          foreach ($p in $prev.targets.PSObject.Properties) {
            $targets[$p.Name] = $p.Value
          }
        }
      } catch { }
    }
    $targets[$TargetVersion.Trim()] = @{
      status = [string]$Status
      updatedAt = (Get-Date).ToUniversalTime().ToString('o')
    }
    $out = @{ targets = $targets } | ConvertTo-Json -Depth 6
    [IO.File]::WriteAllText($path, $out, [Text.UTF8Encoding]::new($false))
    return $true
  } catch {
    return $false
  }
}

function Resolve-EmTroLyTelegramNoticeTargets {
  param(
    [string]$Token = '',
    [string]$OwnerIds = '',
    [string]$AssistantName = '',
    [string]$OpenClawRoot = ''
  )
  $cleanTokenFn = {
    param([string]$Raw)
    if ([string]::IsNullOrWhiteSpace($Raw)) { return '' }
    $norm = if (Get-Command -Name 'Normalize-EmTroLyTelegramToken' -ErrorAction Ignore) {
      Normalize-EmTroLyTelegramToken $Raw
    } else {
      ($Raw.Trim() -replace '^(?i)bot', '')
    }
    if ($norm -match '^[0-9]{5,}:[A-Za-z0-9_-]{20,}$') { return $norm }
    return ''
  }

  $ownerList = New-Object System.Collections.Generic.List[string]
  $addOwnerFn = {
    param([string]$Val, [bool]$RequireTelegramOrBare = $true)
    if ([string]::IsNullOrWhiteSpace($Val)) { return }
    $s = $Val.Trim()
    if ($s -match '^(?i)zalouser:') { return }
    if ($RequireTelegramOrBare) {
      if ($s -match '^(?i)(?:telegram:)?([1-9][0-9]*)$') {
        $id = $Matches[1]
        if (-not $ownerList.Contains($id)) { [void]$ownerList.Add($id) }
      }
    }
  }

  $resolvedRoot = ''
  if (-not [string]::IsNullOrWhiteSpace($OpenClawRoot)) {
    $candRoot = $OpenClawRoot.Trim().TrimEnd('\')
    if (Test-Path -LiteralPath (Join-Path $candRoot 'openclaw.json') -PathType Leaf) {
      $resolvedRoot = $candRoot
    }
  }
  if ([string]::IsNullOrWhiteSpace($resolvedRoot) -and (Get-Command -Name 'Resolve-EmTroLyExistingOpenClawRoot' -ErrorAction Ignore)) {
    $resolvedRoot = [string](Resolve-EmTroLyExistingOpenClawRoot -PreferredCustomRoot $OpenClawRoot)
  }

  $resolvedToken = & $cleanTokenFn $Token
  if (-not [string]::IsNullOrWhiteSpace($OwnerIds)) {
    foreach ($part in ($OwnerIds -split '[,;\s]+')) {
      & $addOwnerFn $part $true
    }
  }

  $resolvedAssistant = if (-not [string]::IsNullOrWhiteSpace($AssistantName)) { $AssistantName.Trim() } else { '' }
  $cfg = $null
  if ($resolvedRoot) {
    if ([string]::IsNullOrWhiteSpace($resolvedToken)) {
      $tokFile = Join-Path $resolvedRoot 'telegram.token'
      if (Test-Path -LiteralPath $tokFile -PathType Leaf) {
        try {
          $rawTokFile = Read-EmTroLySharedUtf8File -Path $tokFile
          $resolvedToken = & $cleanTokenFn $rawTokFile
        } catch { }
      }
    }
    $cfgFile = Join-Path $resolvedRoot 'openclaw.json'
    if (Test-Path -LiteralPath $cfgFile -PathType Leaf) {
      try {
        $cfg = (Read-EmTroLySharedUtf8File -Path $cfgFile) | ConvertFrom-Json
      } catch { $cfg = $null }
    }
  }

  if ($cfg) {
    if ([string]::IsNullOrWhiteSpace($resolvedAssistant)) {
      try {
        if ($cfg.agents -and $cfg.agents.entries -and $cfg.agents.entries.main -and $cfg.agents.entries.main.name) {
          $resolvedAssistant = ([string]$cfg.agents.entries.main.name).Trim()
        }
      } catch { }
    }

    if ([string]::IsNullOrWhiteSpace($resolvedToken) -and $cfg.channels -and $cfg.channels.telegram) {
      $tgCfg = $cfg.channels.telegram
      $tryReadTokenFile = {
        param([string]$CandidatePath)
        if ([string]::IsNullOrWhiteSpace($CandidatePath)) { return '' }
        $pathsToTry = @($CandidatePath.Trim())
        if ($resolvedRoot) {
          $leafName = Split-Path -Leaf $CandidatePath.Trim()
          if ($leafName) { $pathsToTry += (Join-Path $resolvedRoot $leafName) }
        }
        foreach ($pt in $pathsToTry) {
          if ($pt -and (Test-Path -LiteralPath $pt -PathType Leaf)) {
            try {
              $t = & $cleanTokenFn (Read-EmTroLySharedUtf8File -Path $pt)
              if ($t) { return $t }
            } catch { }
          }
        }
        return ''
      }
      if ($tgCfg.accounts) {
        $acctNames = @()
        if ($tgCfg.defaultAccount) { $acctNames += [string]$tgCfg.defaultAccount }
        foreach ($p in @($tgCfg.accounts.PSObject.Properties)) {
          if ($p.Name -notin $acctNames) { $acctNames += [string]$p.Name }
        }
        foreach ($aName in $acctNames) {
          $accObj = $tgCfg.accounts.$aName
          if (-not $accObj) { continue }
          if ($accObj.botToken) {
            $resolvedToken = & $cleanTokenFn ([string]$accObj.botToken)
            if ($resolvedToken) { break }
          }
          if ($accObj.tokenFile) {
            $resolvedToken = & $tryReadTokenFile ([string]$accObj.tokenFile)
            if ($resolvedToken) { break }
          }
        }
      }
      if ([string]::IsNullOrWhiteSpace($resolvedToken) -and $tgCfg.botToken) {
        $resolvedToken = & $cleanTokenFn ([string]$tgCfg.botToken)
      }
      if ([string]::IsNullOrWhiteSpace($resolvedToken) -and $tgCfg.tokenFile) {
        $resolvedToken = & $tryReadTokenFile ([string]$tgCfg.tokenFile)
      }
    }

    if ($ownerList.Count -eq 0) {
      try {
        if ($cfg.commands -and $cfg.commands.ownerAllowFrom) {
          foreach ($entry in @($cfg.commands.ownerAllowFrom)) {
            $txt = ([string]$entry).Trim()
            if ($txt -match '^(?i)telegram:([1-9][0-9]*)$') {
              & $addOwnerFn $Matches[1] $true
            }
          }
        }
        if ($ownerList.Count -eq 0 -and $cfg.tools -and $cfg.tools.elevated -and $cfg.tools.elevated.allowFrom -and $cfg.tools.elevated.allowFrom.telegram) {
          foreach ($entry in @($cfg.tools.elevated.allowFrom.telegram)) {
            & $addOwnerFn ([string]$entry) $true
          }
        }
        if ($ownerList.Count -eq 0 -and $cfg.channels -and $cfg.channels.telegram) {
          $tgCfg2 = $cfg.channels.telegram
          if ($tgCfg2.accounts) {
            $acctNames2 = @()
            if ($tgCfg2.defaultAccount) { $acctNames2 += [string]$tgCfg2.defaultAccount }
            foreach ($p2 in @($tgCfg2.accounts.PSObject.Properties)) {
              if ($p2.Name -notin $acctNames2) { $acctNames2 += [string]$p2.Name }
            }
            foreach ($aName2 in $acctNames2) {
              $accObj2 = $tgCfg2.accounts.$aName2
              if ($accObj2 -and $accObj2.allowFrom) {
                foreach ($entry in @($accObj2.allowFrom)) {
                  & $addOwnerFn ([string]$entry) $true
                }
              }
            }
          }
          if ($ownerList.Count -eq 0 -and $tgCfg2.allowFrom) {
            foreach ($entry in @($tgCfg2.allowFrom)) {
              & $addOwnerFn ([string]$entry) $true
            }
          }
        }
      } catch { }
    }
  }

  if (([string]::IsNullOrWhiteSpace($resolvedToken) -or $ownerList.Count -eq 0) -and (Get-Command -Name 'Get-EmTroLySavedSetupDraft' -ErrorAction Ignore)) {
    try {
      $draft = Get-EmTroLySavedSetupDraft
      if ($draft) {
        if ([string]::IsNullOrWhiteSpace($resolvedToken) -and $draft.telegram_token) {
          $resolvedToken = & $cleanTokenFn ([string]$draft.telegram_token)
        }
        if ($ownerList.Count -eq 0 -and $draft.owner_ids) {
          foreach ($part in (([string]$draft.owner_ids) -split '[,;\s]+')) {
            & $addOwnerFn $part $true
          }
        }
        if ([string]::IsNullOrWhiteSpace($resolvedAssistant) -and $draft.assistant_name) {
          $resolvedAssistant = ([string]$draft.assistant_name).Trim()
        }
      }
    } catch { }
  }

  if ([string]::IsNullOrWhiteSpace($resolvedAssistant)) {
    $resolvedAssistant = 'Em Trợ Lý'
  }

  return [pscustomobject]@{
    Token         = $resolvedToken
    OwnerIds      = @($ownerList)
    AssistantName = $resolvedAssistant
    Root          = $resolvedRoot
  }
}

function Format-EmTroLyInstallNoticeMessage {
  param(
    [string]$TargetType = 'emtroly',
    [string]$AppId = '',
    [string]$AppName = '',
    [string]$AssistantName = 'Em Trợ Lý',
    [string]$Version = '',
    [switch]$IsUpdate
  )
  $cleanAssistant = if ([string]::IsNullOrWhiteSpace($AssistantName)) { 'Em Trợ Lý' } else { $AssistantName.Trim() }
  $verSuffix = if (-not [string]::IsNullOrWhiteSpace($Version)) {
    $vTrim = $Version.Trim()
    if ($vTrim.StartsWith('v', [System.StringComparison]::OrdinalIgnoreCase)) { " ($vTrim)" } else { " (v$vTrim)" }
  } else { '' }

  if ($TargetType -ieq 'emtroly') {
    $label = if ($cleanAssistant -ieq 'Em Trợ Lý') { "Em Trợ Lý$verSuffix" } else { "Em Trợ Lý ($cleanAssistant)$verSuffix" }
    if ($IsUpdate) {
      return "✅ $label đã cập nhật xong, xin mời sử dụng!`n`n👉 Hệ thống & Gateway đã sẵn sàng hoạt động. Anh/chị có thể nhắn yêu cầu công việc trực tiếp tại đây (hoặc gõ /zaloqr để kiểm tra kết nối Zalo cá nhân)."
    }
    return "✅ $label đã cài xong, xin mời sử dụng!`n`n👉 Bot Telegram & Gateway đã sẵn sàng hoạt động. Anh/chị có thể nhắn yêu cầu công việc trực tiếp tại đây (hoặc gõ /zaloqr nếu muốn kết nối thêm Zalo cá nhân)."
  }

  $cleanAppName = if (-not [string]::IsNullOrWhiteSpace($AppName)) {
    $AppName.Trim()
  } else {
    switch ($AppId.Trim().ToLowerInvariant()) {
      'social-auto-publisher' { 'Đăng Bài Đa Kênh' }
      'fanpage-auto-reply'    { 'Chăm Sóc Fanpage AI' }
      'beatapi-video-mcp'     { 'Muse Video 2 (BeatAPI MCP)' }
      'higgsfield-video-mcp'  { 'Higgsfield Video MCP' }
      'mc-video'              { 'Video Người Dẫn AI' }
      'openmontage-video'     { 'Video Đồ Họa Studio' }
      'video-factory-ai'      { 'Video Ngắn AI' }
      'zalo-personal'         { 'Kết Nối Zalo Cá Nhân' }
      'codex-cli'             { 'Codex CLI' }
      'antigravity-suite'     { 'Antigravity IDE' }
      'combo-dev-3'           { 'Bộ Công Cụ Lập Trình AI (3 trong 1)' }
      default                 { 'Ứng dụng mở rộng' }
    }
  }

  $verb = if ($IsUpdate) { 'cập nhật xong' } else { 'cài xong' }
  $guide = switch ($AppId.Trim().ToLowerInvariant()) {
    'social-auto-publisher' { '👉 Lệnh tắt: dangbai (hoặc /dangbai, dbdk) — Anh/chị điền khóa kết nối (.env) trong Kho ứng dụng rồi nhắn dangbai để lên lịch đăng Fanpage, YouTube, TikTok.' }
    'fanpage-auto-reply'    { '👉 Lệnh tắt: fanpage (hoặc /fanpage) — Anh/chị dán META_ACCESS_TOKEN trong Kho ứng dụng (.env) rồi nhắn ngay tại đây (hoặc gõ /fanpage) để bật trả lời bình luận, inbox, nạp tri thức & nhận báo cáo.' }
    'beatapi-video-mcp'     { '👉 Lệnh tắt: musevideo (hoặc /musevideo, beatapi) — Dán BEATAPI_API_KEY và nhắn yêu cầu tạo video 720p có âm thanh ngay trong Bot Telegram riêng.' }
    'higgsfield-video-mcp'  { '👉 Lệnh tắt: higgsfield (hoặc /higgsfield, hfvideo) — Kết nối OAuth Higgsfield rồi nhắn yêu cầu tạo video trong Bot Telegram riêng.' }
    'mc-video'              { '👉 Lệnh tắt: mcvideo (hoặc /mcvideo, vdmc) — Anh/chị gửi video tự quay hoặc nhắn "mcvideo 20s [chủ đề]" để dựng MC AI & hậu kỳ Karaoke ngay tại đây.' }
    'openmontage-video'     { '👉 Lệnh tắt: videodohoa (hoặc /videodohoa, vdh) — Anh/chị nhắn "vdh 24s [chủ đề]" để dựng video đồ họa đa cảnh hoặc ghép clip ngay tại đây.' }
    'video-factory-ai'      { '👉 Lệnh tắt: videongan (hoặc /videongan, vdn) — Anh/chị nhắn "vdn 20s [chủ đề]" ngay tại đây để sản xuất video ngắn Reels/TikTok.' }
    'zalo-personal'         { '👉 Lệnh tắt: /zaloqr (hoặc zaloqr, zalostatus) — Anh/chị gõ ngay tại đây để quét mã QR đăng nhập Zalo cá nhân.' }
    'codex-cli'             { '👉 Lệnh tắt: codex — Công cụ lập trình & tự sửa lỗi Codex CLI đã sẵn sàng trên máy.' }
    'antigravity-suite'     { '👉 Môi trường lập trình AI Antigravity IDE tích hợp Codex đã sẵn sàng trên máy.' }
    'combo-dev-3'           { '👉 Trọn gói Codex CLI, Antigravity IDE & Codex Extension đã sẵn sàng trên máy.' }
    default                 { '👉 Ứng dụng đã tích hợp sẵn sàng cùng Em Trợ Lý (gõ /ungdung để xem bảng tên viết tắt).' }
  }

  return "✅ Ứng dụng `"$cleanAppName`"$verSuffix trong Kho ứng dụng đã $verb, xin mời sử dụng!`n`n$guide"
}

function Send-EmTroLyTelegramOwnerNotice {
  param(
    [string]$TargetType = 'emtroly',
    [string]$AppId = '',
    [string]$AppName = '',
    [string]$AssistantName = '',
    [string]$Version = '',
    [switch]$IsUpdate,
    [string]$Token = '',
    [string]$OwnerIds = '',
    [string]$OpenClawRoot = '',
    [string]$CustomMessage = ''
  )
  if ($env:EMTROLY_DISABLE_TELEGRAM_NOTICE -eq '1') {
    return [pscustomobject]@{ Sent = $false; SentCount = 0; OwnerCount = 0; MessageIds = @(); Error = 'disabled' }
  }
  $targets = Resolve-EmTroLyTelegramNoticeTargets -Token $Token -OwnerIds $OwnerIds -AssistantName $AssistantName -OpenClawRoot $OpenClawRoot
  $botToken = [string]$targets.Token
  $owners = @($targets.OwnerIds | Where-Object { $_ })
  if ([string]::IsNullOrWhiteSpace($botToken) -or $owners.Count -eq 0) {
    return [pscustomobject]@{ Sent = $false; SentCount = 0; OwnerCount = $owners.Count; MessageIds = @(); Error = 'missing-telegram-credentials' }
  }

  $textToSend = if (-not [string]::IsNullOrWhiteSpace($CustomMessage)) {
    $CustomMessage.Trim()
  } else {
    Format-EmTroLyInstallNoticeMessage -TargetType $TargetType -AppId $AppId -AppName $AppName -AssistantName ([string]$targets.AssistantName) -Version $Version -IsUpdate:$IsUpdate
  }

  if (Get-Command -Name 'Set-EmTroLyTlsSecurityProtocol' -ErrorAction Ignore) {
    Set-EmTroLyTlsSecurityProtocol
  } else {
    try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }
  }

  $sentCount = 0
  $msgIds = New-Object System.Collections.Generic.List[string]
  $lastErr = ''
  $uri = 'https://api.telegram.org/bot' + $botToken + '/sendMessage'

  foreach ($ownerId in $owners) {
    try {
      $payloadJson = (@{
        chat_id                  = [string]$ownerId
        text                     = $textToSend
        disable_web_page_preview = $true
      } | ConvertTo-Json -Depth 4 -Compress)
      $utf8Bytes = [System.Text.Encoding]::UTF8.GetBytes($payloadJson)
      $resp = Invoke-RestMethod -UseBasicParsing -Method Post -Uri $uri -ContentType 'application/json; charset=utf-8' -Body $utf8Bytes -TimeoutSec 15 -MaximumRedirection 0
      if ($resp -and $resp.ok) {
        $sentCount++
        if ($resp.result -and $resp.result.message_id) {
          [void]$msgIds.Add([string]$resp.result.message_id)
        }
      } else {
        $lastErr = 'telegram-rejected'
      }
    } catch {
      $rawErr = [string]$_.Exception.Message
      if ($botToken) { $rawErr = $rawErr.Replace($botToken, '[REDACTED_TELEGRAM_TOKEN]') }
      $lastErr = $rawErr
    }
  }

  return [pscustomobject]@{
    Sent       = ($sentCount -gt 0)
    SentCount  = $sentCount
    OwnerCount = $owners.Count
    MessageIds = @($msgIds)
    Error      = $lastErr
  }
}
