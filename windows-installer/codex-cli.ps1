[CmdletBinding()]
param(
  [switch]$RunWorker,
  [string]$RequestFile = '',
  [string]$OutputFile = ''
)

function Remove-AnsiEscapeCodes([string]$Text) {
  if ([string]::IsNullOrEmpty($Text)) { return '' }
  $clean = [regex]::Replace($Text, "\x1B\[[0-?]*[ -/]*[@-~]", '')
  $clean = [regex]::Replace($clean, "\x1B\][^\x07]*(\x07|\x1B\\)", '')
  return $clean
}

function Protect-CodexOutputText([string]$Text, [string]$SecretKey = '') {
  $clean = Remove-AnsiEscapeCodes $Text
  if (-not [string]::IsNullOrWhiteSpace($SecretKey) -and $SecretKey.Length -ge 6) {
    $clean = $clean.Replace($SecretKey, '[ĐÃ ẨN KHÓA BÍ MẬT]')
  }
  return $clean
}

function Test-ShouldSkipCodexNoiseLine([string]$Line) {
  if ($null -eq $Line) { return $true }
  $t = $Line.Trim()
  if ($t -match 'ERROR\s+codex_core::session::session:\s+failed to load skill\s+.*SKILL\.md:\s+missing YAML frontmatter') { return $true }
  if ($t -match '^warning:\s+Codex is ignoring \d+ unrecognized configuration setting') { return $true }
  if ($t -match '^user\s+\(.*config\.toml\):\s+`?preferred_auth_method`?\s+is ignored') { return $true }
  if ($t -match '^warning:\s+Model metadata for\s+.*\s+not found\.\s+Defaulting to fallback metadata') { return $true }
  return $false
}

function Repair-EmTroLyCodexConfigFile([string]$CodexHome, [string]$PreferredModel = '') {
  if ([string]::IsNullOrWhiteSpace($CodexHome)) { return }
  $cfgPath = Join-Path $CodexHome 'config.toml'
  if (-not (Test-Path -LiteralPath $cfgPath -PathType Leaf)) { return }
  try {
    $item = Get-Item -LiteralPath $cfgPath -Force -ErrorAction SilentlyContinue
    if (-not $item -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { return }
    $raw = [IO.File]::ReadAllText($cfgPath, [System.Text.Encoding]::UTF8)
    $clean = $raw.TrimStart([char]0xFEFF)
    $updated = [regex]::Replace($clean, '(?m)^\s*preferred_auth_method\s*=.*\r?\n?', '')
    if (-not [string]::IsNullOrWhiteSpace($PreferredModel) -and $PreferredModel -match '^[A-Za-z0-9._-]+$') {
      if ($updated -match '(?m)^model\s*=\s*"GPT-6\.1-sol"\s*$' -or $updated -match '(?m)^model\s*=\s*"gpt-6\.1-sol"\s*$') {
        $updated = [regex]::Replace($updated, '(?m)^model\s*=\s*"[^"]+"\s*$', ('model = "' + $PreferredModel + '"'))
      }
    }

    $nl = if ($updated.Contains("`r`n") -or [string]::IsNullOrEmpty($updated)) { "`r`n" } else { "`n" }
    $rawLines = @($updated -split "\r?\n")
    if ($rawLines.Count -gt 0 -and $rawLines[$rawLines.Count - 1] -eq '' -and $updated.EndsWith("`n")) {
      $rawLines = if ($rawLines.Count -gt 1) { $rawLines[0..($rawLines.Count - 2)] } else { @() }
    }
    $secIdx = $rawLines.Count
    for ($i = 0; $i -lt $rawLines.Count; $i++) {
      if ($rawLines[$i] -match '^\s*\[') { $secIdx = $i; break }
    }
    $desired = [ordered]@{
      model_context_window           = 272000
      model_auto_compact_token_limit = 180000
      tool_output_token_limit        = 10000
      project_doc_max_bytes          = 65536
    }
    $seenKeys = @{}
    $newHeader = New-Object System.Collections.Generic.List[string]
    for ($i = 0; $i -lt $secIdx; $i++) {
      $ln = $rawLines[$i]
      if ($ln -match '^([ \t]*)([A-Za-z0-9_-]+)[ \t]*=[ \t]*([+-]?[0-9_]+)([ \t]*(?:#.*)?)$') {
        $kName = $Matches[2]
        if ($desired.Contains($kName)) {
          if (-not $seenKeys.ContainsKey($kName)) {
            $seenKeys[$kName] = $true
            [void]$newHeader.Add("$($Matches[1])$kName = $($desired[$kName])$($Matches[4])")
          }
          continue
        }
      }
      [void]$newHeader.Add($ln)
    }
    $missingLines = New-Object System.Collections.Generic.List[string]
    foreach ($kName in $desired.Keys) {
      if (-not $seenKeys.ContainsKey($kName)) {
        [void]$missingLines.Add("$kName = $($desired[$kName])")
      }
    }
    if ($missingLines.Count -gt 0) {
      $insertPos = $newHeader.Count
      while ($insertPos -gt 0 -and [string]::IsNullOrWhiteSpace($newHeader[$insertPos - 1])) {
        $insertPos--
      }
      for ($m = 0; $m -lt $missingLines.Count; $m++) {
        $newHeader.Insert($insertPos + $m, $missingLines[$m])
      }
    }
    $finalLines = New-Object System.Collections.Generic.List[string]
    foreach ($h in $newHeader) { [void]$finalLines.Add($h) }
    if ($secIdx -lt $rawLines.Count) {
      if ($finalLines.Count -gt 0 -and -not [string]::IsNullOrWhiteSpace($finalLines[$finalLines.Count - 1])) {
        [void]$finalLines.Add('')
      }
      for ($i = $secIdx; $i -lt $rawLines.Count; $i++) {
        [void]$finalLines.Add($rawLines[$i])
      }
    }
    $repaired = ($finalLines -join $nl) + $nl
    if ($repaired -cne $clean) {
      [IO.File]::WriteAllText($cfgPath, $repaired, (New-Object System.Text.UTF8Encoding($false)))
    }
  } catch { }
}

function Install-EmTroLyAltCodexSkillAndGuard {
  param(
    [string]$PayloadRoot = '',
    [string]$UserHome = ''
  )
  $homeRoot = if (-not [string]::IsNullOrWhiteSpace($UserHome)) { $UserHome } elseif ($env:EMTROLY_TEST_USERPROFILE) { $env:EMTROLY_TEST_USERPROFILE } elseif ($env:USERPROFILE) { $env:USERPROFILE } else { '' }
  $repoFallback = if ($PSScriptRoot) { Split-Path -Parent $PSScriptRoot } else { '' }
  $skillCandidates = @(
    $(if ($PayloadRoot) { Join-Path $PayloadRoot 'native\skills\cau-hinh-alt-codex' }),
    $(if ($repoFallback) { Join-Path $repoFallback 'native\skills\cau-hinh-alt-codex' }),
    $(if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'EmTroLyUI\native\skills\cau-hinh-alt-codex' }),
    $(if ($homeRoot) { Join-Path $homeRoot 'openclaw\module-catalog\skills\cau-hinh-alt-codex' })
  )
  $resolvedSkill = ''
  foreach ($cand in $skillCandidates) {
    if ($cand -and (Test-Path -LiteralPath (Join-Path $cand 'SKILL.md') -PathType Leaf)) {
      $resolvedSkill = $cand
      break
    }
  }

  $copySanitized = {
    param([string]$SrcDir, [string]$DstDir)
    if (-not $SrcDir -or -not $DstDir -or -not (Test-Path -LiteralPath (Join-Path $SrcDir 'SKILL.md') -PathType Leaf)) { return }
    $srcFull = [IO.Path]::GetFullPath($SrcDir).TrimEnd('\', '/')
    $dstFull = [IO.Path]::GetFullPath($DstDir).TrimEnd('\', '/')
    if ($srcFull -ieq $dstFull) { return }
    $skipDirs = @('.git', '.hg', '.svn', '__pycache__', 'node_modules', 'venv', '.venv', '.tox', '.mypy_cache')
    $skipFiles = @('auth.json', '.env', '.env.local')
    $skipExts = @('.pyc', '.pyo', '.token', '.secret', '.sqlite', '.sqlite3', '.db', '.pem', '.key', '.p12', '.pfx')
    [void][IO.Directory]::CreateDirectory($dstFull)
    $prefix = $srcFull + [IO.Path]::DirectorySeparatorChar
    foreach ($f in @(Get-ChildItem -LiteralPath $srcFull -Recurse -File -Force -ErrorAction SilentlyContinue)) {
      if ($f.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
      $rel = $f.FullName.Substring($prefix.Length)
      $parts = @($rel -split '[\\/]')
      $badDir = $false
      for ($i = 0; $i -lt ($parts.Count - 1); $i++) {
        if ($skipDirs -icontains $parts[$i]) { $badDir = $true; break }
      }
      if ($badDir) { continue }
      $low = $f.Name.ToLowerInvariant()
      if ($skipFiles -contains $low -or $low.StartsWith('.env.') -or $low.StartsWith('auth.json.') -or $low.Contains('.bak-') -or ($skipExts -contains $f.Extension.ToLowerInvariant())) { continue }
      $outF = Join-Path $dstFull $rel
      $outP = Split-Path -Parent $outF
      if ($outP) { [void][IO.Directory]::CreateDirectory($outP) }
      Copy-Item -LiteralPath $f.FullName -Destination $outF -Force
    }
  }

  $codexHomes = New-Object System.Collections.Generic.List[string]
  if ($homeRoot) {
    $uDotCodex = Join-Path $homeRoot '.codex'
    if (Test-Path -LiteralPath $uDotCodex -PathType Container) { [void]$codexHomes.Add($uDotCodex) }
    if ($resolvedSkill -and $env:EMTROLY_SKIP_DEFAULT_CODEX_SYNC -ne '1') {
      try { & $copySanitized $resolvedSkill (Join-Path $homeRoot '.codex\skills\cau-hinh-alt-codex') } catch { }
      try { & $copySanitized $resolvedSkill (Join-Path $homeRoot '.agents\skills\cau-hinh-alt-codex') } catch { }
    }
  }
  if ($env:LOCALAPPDATA) {
    $emCodex = Join-Path $env:LOCALAPPDATA 'EmTroLy\Codex'
    if (Test-Path -LiteralPath $emCodex -PathType Container) {
      [void]$codexHomes.Add($emCodex)
      if ($resolvedSkill) {
        try { & $copySanitized $resolvedSkill (Join-Path $emCodex 'skills\cau-hinh-alt-codex') } catch { }
      }
    }
    if (Test-Path -LiteralPath $env:LOCALAPPDATA -PathType Container) {
      foreach ($pDir in @(Get-ChildItem -LiteralPath $env:LOCALAPPDATA -Directory -ErrorAction SilentlyContinue)) {
        $profRoot = Join-Path $pDir.FullName 'codex-profiles'
        if (Test-Path -LiteralPath $profRoot -PathType Container) {
          foreach ($prof in @(Get-ChildItem -LiteralPath $profRoot -Directory -ErrorAction SilentlyContinue)) {
            $isoHome = Join-Path $prof.FullName '.codex'
            if (Test-Path -LiteralPath $isoHome -PathType Container) { [void]$codexHomes.Add($isoHome) }
          }
        }
      }
    }
  }

  foreach ($ch in $codexHomes) {
    Repair-EmTroLyCodexConfigFile -CodexHome $ch
  }

  $iwrC = Get-Command Invoke-WebRequest -ErrorAction SilentlyContinue
  $irmC = Get-Command Invoke-RestMethod -ErrorAction SilentlyContinue
  $isMock = ($iwrC -and $iwrC.CommandType -eq 'Function') -or ($irmC -and $irmC.CommandType -eq 'Function')
  $guardPy = if ($resolvedSkill) { Join-Path $resolvedSkill 'scripts\apply_codex_context_guard.py' } else { '' }
  if (-not $isMock -and $guardPy -and (Test-Path -LiteralPath $guardPy -PathType Leaf)) {
    $pyBin = ''
    foreach ($depRel in @('python313\python.exe', 'python312\python.exe')) {
      $depP = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA ("MemberInstaller\dependencies\" + $depRel) } else { '' }
      if ($depP -and (Test-Path -LiteralPath $depP -PathType Leaf)) { $pyBin = $depP; break }
    }
    if (-not $pyBin) {
      $sysP = @(Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue | Where-Object { $_.Source -and $_.Source -notlike '*\WindowsApps\*' } | Select-Object -First 1)
      if ($sysP.Count -gt 0) { $pyBin = $sysP[0].Source }
    }
    if ($pyBin) {
      foreach ($ch in $codexHomes) {
        $cfgFile = Join-Path $ch 'config.toml'
        if (Test-Path -LiteralPath $cfgFile -PathType Leaf) {
          try { & $pyBin -X utf8 $guardPy --preset universal --config $cfgFile --apply *> $null } catch { }
        }
      }
    }
  }
}

function Get-CodexDefaultWorkspace {
  if ($env:USERPROFILE) {
    $openclawRoot = Join-Path $env:USERPROFILE 'openclaw'
    if (Test-Path -LiteralPath $openclawRoot -PathType Container) {
      return $openclawRoot
    }
    foreach ($mDir in @(Get-ChildItem -Path $env:USERPROFILE -Directory -Filter '.openclaw-member-*' -Force -ErrorAction SilentlyContinue | Sort-Object LastWriteTimeUtc -Descending)) {
      if (Test-Path -LiteralPath (Join-Path $mDir.FullName 'openclaw.json') -PathType Leaf) {
        return $mDir.FullName
      }
    }
    $dotOpenClaw = Join-Path $env:USERPROFILE '.openclaw'
    if (Test-Path -LiteralPath (Join-Path $dotOpenClaw 'openclaw.json') -PathType Leaf) {
      return $dotOpenClaw
    }
  }
  if ($env:USERPROFILE -and (Test-Path -LiteralPath $env:USERPROFILE -PathType Container)) {
    return $env:USERPROFILE
  }
  return (Get-Location).Path
}

function Compare-EmTroLySemVer {
  param(
    [string]$Current = '',
    [string]$Target = ''
  )
  $splitVer = {
    param([string]$Raw)
    $clean = ([string]$Raw).Trim().TrimStart('v', 'V')
    $noBuild = ($clean -split '\+')[0]
    $dashIdx = $noBuild.IndexOf('-')
    $mainStr = if ($dashIdx -ge 0) { $noBuild.Substring(0, $dashIdx) } else { $noBuild }
    $preStr = if ($dashIdx -ge 0) { $noBuild.Substring($dashIdx + 1) } else { '' }
    $nums = @()
    foreach ($seg in @($mainStr -split '\.')) {
      $v = 0
      if ([int]::TryParse($seg, [ref]$v)) { $nums += $v } else { $nums += 0 }
    }
    while ($nums.Count -lt 3) { $nums += 0 }
    return [pscustomobject]@{ Nums = $nums; Pre = $preStr }
  }
  $a = & $splitVer $Current
  $b = & $splitVer $Target
  $maxLen = [Math]::Max($a.Nums.Count, $b.Nums.Count)
  for ($i = 0; $i -lt $maxLen; $i++) {
    $av = if ($i -lt $a.Nums.Count) { [int]$a.Nums[$i] } else { 0 }
    $bv = if ($i -lt $b.Nums.Count) { [int]$b.Nums[$i] } else { 0 }
    if ($av -lt $bv) { return -1 }
    if ($av -gt $bv) { return 1 }
  }
  if ([string]::IsNullOrWhiteSpace($a.Pre) -and -not [string]::IsNullOrWhiteSpace($b.Pre)) { return 1 }
  if (-not [string]::IsNullOrWhiteSpace($a.Pre) -and [string]::IsNullOrWhiteSpace($b.Pre)) { return -1 }
  if ($a.Pre -ceq $b.Pre) { return 0 }
  $aPre = @($a.Pre -split '\.')
  $bPre = @($b.Pre -split '\.')
  $preMax = [Math]::Max($aPre.Count, $bPre.Count)
  for ($i = 0; $i -lt $preMax; $i++) {
    if ($i -ge $aPre.Count) { return -1 }
    if ($i -ge $bPre.Count) { return 1 }
    $ai = 0; $bi = 0
    $aIsNum = [int]::TryParse($aPre[$i], [ref]$ai)
    $bIsNum = [int]::TryParse($bPre[$i], [ref]$bi)
    if ($aIsNum -and $bIsNum) {
      if ($ai -lt $bi) { return -1 }
      if ($ai -gt $bi) { return 1 }
    } else {
      $cmpS = [string]::CompareOrdinal($aPre[$i], $bPre[$i])
      if ($cmpS -lt 0) { return -1 }
      if ($cmpS -gt 0) { return 1 }
    }
  }
  return 0
}

function Normalize-EmTroLyCodexExtensionVersion([string]$Raw) {
  $clean = ([string]$Raw).Trim().TrimStart('v', 'V')
  $parts = @($clean -split '\.')
  if ($parts.Count -ge 2) {
    $minorInt = 0
    if ([int]::TryParse($parts[1], [ref]$minorInt) -and $minorInt -ge 50101 -and $minorInt -le 51231) {
      $parts[1] = [string]($minorInt - 50000)
      return ($parts -join '.')
    }
  }
  return $clean
}

function Compare-EmTroLyCodexExtensionVersion {
  param(
    [string]$Current = '',
    [string]$Target = ''
  )
  return (Compare-EmTroLySemVer -Current (Normalize-EmTroLyCodexExtensionVersion $Current) -Target (Normalize-EmTroLyCodexExtensionVersion $Target))
}

function Repair-EmTroLyCodexExtensionCompatibility {
  param([string]$UserHome = '')
  $homeRoot = if (-not [string]::IsNullOrWhiteSpace($UserHome)) { $UserHome } elseif ($env:EMTROLY_TEST_USERPROFILE) { $env:EMTROLY_TEST_USERPROFILE } elseif ($env:USERPROFILE) { $env:USERPROFILE } else { '' }
  if ([string]::IsNullOrWhiteSpace($homeRoot)) { return }
  $polyfillBanner = '/*__emtroly_disposable_polyfill__*/'
  $polyfillCode = $polyfillBanner + ';(function(g){if(!Symbol.dispose)Symbol.dispose=Symbol.for("nodejs.dispose");if(!Symbol.asyncDispose)Symbol.asyncDispose=Symbol.for("nodejs.asyncDispose");if(typeof g.SuppressedError==="undefined"){g.SuppressedError=class SuppressedError extends Error{constructor(e,s,m){super(m);this.name="SuppressedError";this.error=e;this.suppressed=s}}}if(typeof g.DisposableStack==="undefined"){g.DisposableStack=class DisposableStack{constructor(){this._s=[];this._d=false}get disposed(){return this._d}use(v){if(this._d)throw new ReferenceError("DisposableStack is disposed");if(v!=null){const f=v[Symbol.dispose];if(typeof f!=="function")throw new TypeError("Object is not disposable");this._s.push(()=>f.call(v))}return v}adopt(v,f){if(this._d)throw new ReferenceError("DisposableStack is disposed");if(typeof f!=="function")throw new TypeError("onDispose is not a function");this._s.push(()=>f(v));return v}defer(f){if(this._d)throw new ReferenceError("DisposableStack is disposed");if(typeof f!=="function")throw new TypeError("onDispose is not a function");this._s.push(()=>f())}move(){if(this._d)throw new ReferenceError("DisposableStack is disposed");const n=new g.DisposableStack();n._s=this._s;this._s=[];this._d=true;return n}dispose(){if(this._d)return;this._d=true;let e,h=false;while(this._s.length){const fn=this._s.pop();try{fn()}catch(err){e=h?new g.SuppressedError(err,e,"An error was suppressed during disposal"):err;h=true}}if(h)throw e}[Symbol.dispose](){this.dispose()}}}if(typeof g.AsyncDisposableStack==="undefined"){g.AsyncDisposableStack=class AsyncDisposableStack{constructor(){this._s=[];this._d=false}get disposed(){return this._d}use(v){if(this._d)throw new ReferenceError("AsyncDisposableStack is disposed");if(v!=null){const a=v[Symbol.asyncDispose],s=v[Symbol.dispose];if(typeof a==="function")this._s.push(()=>a.call(v));else if(typeof s==="function")this._s.push(()=>s.call(v));else throw new TypeError("Object is not async disposable")}return v}adopt(v,f){if(this._d)throw new ReferenceError("AsyncDisposableStack is disposed");if(typeof f!=="function")throw new TypeError("onDispose is not a function");this._s.push(()=>f(v));return v}defer(f){if(this._d)throw new ReferenceError("AsyncDisposableStack is disposed");if(typeof f!=="function")throw new TypeError("onDispose is not a function");this._s.push(()=>f())}move(){if(this._d)throw new ReferenceError("AsyncDisposableStack is disposed");const n=new g.AsyncDisposableStack();n._s=this._s;this._s=[];this._d=true;return n}async disposeAsync(){if(this._d)return;this._d=true;let e,h=false;while(this._s.length){const fn=this._s.pop();try{await fn()}catch(err){e=h?new g.SuppressedError(err,e,"An error was suppressed during disposal"):err;h=true}}if(h)throw e}[Symbol.asyncDispose](){return this.disposeAsync()}}}})(globalThis);'
  $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
  foreach ($relDir in @('.antigravity-ide\extensions', '.antigravity\extensions')) {
    $extRoot = Join-Path $homeRoot $relDir
    if (-not (Test-Path -LiteralPath $extRoot -PathType Container)) { continue }
    foreach ($ed in @(Get-ChildItem -LiteralPath $extRoot -Directory -Filter 'openai.chatgpt-*' -ErrorAction SilentlyContinue)) {
      $extJs = Join-Path $ed.FullName 'out\extension.js'
      if (-not (Test-Path -LiteralPath $extJs -PathType Leaf)) { continue }
      try {
        $raw = [IO.File]::ReadAllText($extJs, [System.Text.Encoding]::UTF8)
        $patched = $raw
        if ($patched.Contains('if(i&&l===o){using p=n(u)}}')) {
          $patched = $patched.Replace('if(i&&l===o){using p=n(u)}}', 'if(i&&l===o){let p=n(u);p?.[Symbol.dispose]?.()}}')
        }
        if (-not $patched.StartsWith($polyfillBanner) -and ($patched.Contains('DisposableStack') -or $patched.Contains('Symbol.dispose'))) {
          $patched = $polyfillCode + $patched
        }
        if ($patched -cne $raw) {
          [IO.File]::WriteAllText($extJs, $patched, $utf8NoBom)
        }
      } catch { }
    }
  }
}

function Test-EmTroLyTrustedOpenVsxUrl {
  param(
    [string]$Url = '',
    [bool]$AllowLoopback = $false
  )
  if ([string]::IsNullOrWhiteSpace($Url)) { return $false }
  $parsed = $null
  if (-not [uri]::TryCreate($Url.Trim(), [System.UriKind]::Absolute, [ref]$parsed)) { return $false }
  if ($AllowLoopback -and $parsed.Scheme -ieq 'http' -and $parsed.Host -in @('127.0.0.1', 'localhost')) { return $true }
  if ($parsed.Scheme -ine 'https') { return $false }
  $h = ([string]$parsed.Host).ToLowerInvariant()
  return ($h -eq 'open-vsx.org' -or $h.EndsWith('.open-vsx.org') -or $h -eq 'openvsx.eclipsecontent.org')
}

function Test-EmTroLyTrustedGoogleAntigravityUrl {
  param(
    [string]$Url = '',
    [bool]$AllowLoopback = $false
  )
  if ([string]::IsNullOrWhiteSpace($Url)) { return $false }
  $parsed = $null
  if (-not [uri]::TryCreate($Url.Trim(), [System.UriKind]::Absolute, [ref]$parsed)) { return $false }
  if ($AllowLoopback -and $parsed.Scheme -ieq 'http' -and $parsed.Host -in @('127.0.0.1', 'localhost')) { return $true }
  if ($parsed.Scheme -ine 'https') { return $false }
  $h = ([string]$parsed.Host).ToLowerInvariant()
  return ($h -in @('edgedl.me.gvt1.com', 'dl.google.com', 'storage.googleapis.com') -or $h.EndsWith('.gvt1.com') -or $h.EndsWith('.run.app'))
}

function Resolve-EmTroLyAntigravityIdeTarget {
  param([switch]$SkipRemote)
  $pinnedVersion = '2.10.0'
  $pinnedUrl = 'https://edgedl.me.gvt1.com/edgedl/release2/j0qc3/antigravity/stable/2.10.0-5643617398816768/windows-x64/Antigravity%20IDE.exe'
  $pinnedHash = '9e15b8febad544327855a006c91245f95355a3187028a7e3d7982489e5a41e3d'
  $pinnedMinProd = '1.107.0'

  $iwrCmd = Get-Command Invoke-WebRequest -ErrorAction SilentlyContinue
  $irmCmd = Get-Command Invoke-RestMethod -ErrorAction SilentlyContinue
  $isMocked = ($iwrCmd -and $iwrCmd.CommandType -eq 'Function') -or ($irmCmd -and $irmCmd.CommandType -eq 'Function')
  $customUpdateUrl = if ($env:EMTROLY_ANTIGRAVITY_IDE_UPDATE_URL) { $env:EMTROLY_ANTIGRAVITY_IDE_UPDATE_URL.Trim() } else { '' }
  $isTestModeOffline = (-not [string]::IsNullOrEmpty($env:TEST_MODE)) -and [string]::IsNullOrWhiteSpace($customUpdateUrl)
  if ($SkipRemote -or $env:EMTROLY_SKIP_REMOTE_VERSION_CHECK -eq '1' -or ($isMocked -and [string]::IsNullOrWhiteSpace($customUpdateUrl)) -or $isTestModeOffline) {
    return [pscustomobject]@{
      Version           = $pinnedVersion
      Url               = $pinnedUrl
      Hash              = $pinnedHash
      MinProductVersion = $pinnedMinProd
      RemoteResolved    = $false
      PinnedVersion     = $pinnedVersion
    }
  }

  $updateUrl = if ($customUpdateUrl) {
    $customUpdateUrl
  } else {
    'https://antigravity-ide-auto-updater-974169037036.us-central1.run.app/api/update/win32-x64-user/stable/0000000000000000000000000000000000000000'
  }
  $allowLoopback = ($customUpdateUrl -match '^http://(?:127\.0\.0\.1|localhost):\d+')
  if (Test-EmTroLyTrustedGoogleAntigravityUrl -Url $updateUrl -AllowLoopback $allowLoopback) {
    try {
      try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]3072 -bor [Net.SecurityProtocolType]12288 } catch { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 }
      $meta = Invoke-RestMethod -UseBasicParsing -Method Get -Uri $updateUrl -TimeoutSec 8 -MaximumRedirection 3
      $rawUrl = if ($meta -and $meta.url) { (([string]$meta.url).Trim() -replace ' ', '%20') } else { '' }
      $rawHash = if ($meta -and $meta.sha256hash) { ([string]$meta.sha256hash).Trim().ToLowerInvariant() } else { '' }
      $remoteVer = ''
      if ($rawUrl -match '/stable/(\d+\.\d+\.\d+)-\d+/') {
        $remoteVer = $Matches[1]
      } elseif ($meta -and $meta.ideVersion -and ([string]$meta.ideVersion).Trim() -match '^\d+\.\d+\.\d+$') {
        $remoteVer = ([string]$meta.ideVersion).Trim()
      }
      $remoteProd = if ($meta -and $meta.productVersion -and ([string]$meta.productVersion).Trim() -match '^\d+\.\d+\.\d+$') {
        ([string]$meta.productVersion).Trim()
      } else {
        $pinnedMinProd
      }
      if ($remoteVer -match '^\d+\.\d+\.\d+$' -and
          $rawHash -match '^[a-f0-9]{64}$' -and
          (Compare-EmTroLySemVer -Current $remoteVer -Target $pinnedVersion) -ge 0 -and
          (Test-EmTroLyTrustedGoogleAntigravityUrl -Url $rawUrl -AllowLoopback $allowLoopback)) {
        return [pscustomobject]@{
          Version           = $remoteVer
          Url               = $rawUrl
          Hash              = $rawHash
          MinProductVersion = $remoteProd
          RemoteResolved    = $true
          PinnedVersion     = $pinnedVersion
        }
      }
    } catch { }
  }

  return [pscustomobject]@{
    Version           = $pinnedVersion
    Url               = $pinnedUrl
    Hash              = $pinnedHash
    MinProductVersion = $pinnedMinProd
    RemoteResolved    = $false
    PinnedVersion     = $pinnedVersion
  }
}

function Resolve-EmTroLyCodexVsixTarget {
  param([switch]$SkipRemote)
  $pinnedVersion = '26.51215.41732'
  $pinnedUrl = 'https://open-vsx.org/api/openai/chatgpt/win32-x64/26.51215.41732/file/openai.chatgpt-26.51215.41732@win32-x64.vsix'
  $pinnedHash = 'f1f0e623f92a3af7486959d50e6f9e93b753209fc78f8e9dfcb022f3dc770473'
  $prebuiltUrl = if ($env:EMTROLY_CODEX_PREBUILT_VSIX_URL) { $env:EMTROLY_CODEX_PREBUILT_VSIX_URL.Trim() } else { "https://github.com/workanhlaptrinh123/installer_emtroly/releases/latest/download/codex-extension-$pinnedVersion-win32-x64.vsix" }

  $iwrCmd = Get-Command Invoke-WebRequest -ErrorAction SilentlyContinue
  $irmCmd = Get-Command Invoke-RestMethod -ErrorAction SilentlyContinue
  $isMocked = ($iwrCmd -and $iwrCmd.CommandType -eq 'Function') -or ($irmCmd -and $irmCmd.CommandType -eq 'Function')
  $customMetaUrl = if ($env:EMTROLY_CODEX_OPENVSX_URL) { $env:EMTROLY_CODEX_OPENVSX_URL.Trim() } else { '' }
  $isTestModeOffline = (-not [string]::IsNullOrEmpty($env:TEST_MODE)) -and [string]::IsNullOrWhiteSpace($customMetaUrl)
  if ($SkipRemote -or $env:EMTROLY_SKIP_REMOTE_VERSION_CHECK -eq '1' -or ($isMocked -and [string]::IsNullOrWhiteSpace($customMetaUrl)) -or $isTestModeOffline) {
    return [pscustomobject]@{
      Version        = $pinnedVersion
      Url            = $pinnedUrl
      Hash           = $pinnedHash
      RemoteResolved = $false
      PinnedVersion  = $pinnedVersion
    }
  }

  $openVsxCand = $null
  $metaUrl = if ($customMetaUrl) { $customMetaUrl } else { 'https://open-vsx.org/api/openai/chatgpt/win32-x64/latest' }
  $allowLoopback = ($customMetaUrl -match '^http://(?:127\.0\.0\.1|localhost):\d+')
  if (Test-EmTroLyTrustedOpenVsxUrl -Url $metaUrl -AllowLoopback $allowLoopback) {
    try {
      try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]3072 -bor [Net.SecurityProtocolType]12288 } catch { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 }
      $meta = Invoke-RestMethod -UseBasicParsing -Method Get -Uri $metaUrl -TimeoutSec 8 -MaximumRedirection 3
      $remoteVer = if ($meta -and $meta.version) { ([string]$meta.version).Trim() } else { '' }
      $dlUrl = if ($meta -and $meta.files -and $meta.files.download) { ([string]$meta.files.download).Trim() } else { '' }
      $shaUrl = if ($meta -and $meta.files -and $meta.files.sha256) { ([string]$meta.files.sha256).Trim() } else { '' }
      $verCmp = if ($remoteVer -match '^\d+\.\d+\.\d+$') { Compare-EmTroLyCodexExtensionVersion -Current $remoteVer -Target $pinnedVersion } else { -1 }
      if ($verCmp -ge 0 -and
          (Test-EmTroLyTrustedOpenVsxUrl -Url $dlUrl -AllowLoopback $allowLoopback) -and
          (Test-EmTroLyTrustedOpenVsxUrl -Url $shaUrl -AllowLoopback $allowLoopback)) {
        $shaResp = Invoke-WebRequest -UseBasicParsing -Method Get -Uri $shaUrl -TimeoutSec 8 -MaximumRedirection 3
        $shaTxt = if ($shaResp.Content -is [byte[]]) { [System.Text.Encoding]::UTF8.GetString($shaResp.Content) } else { [string]$shaResp.Content }
        $mSha = [regex]::Match($shaTxt, '(?i)\b([a-f0-9]{64})\b')
        if ($mSha.Success) {
          $openVsxCand = [pscustomobject]@{
            Version        = $remoteVer
            Url            = $dlUrl
            Hash           = $mSha.Groups[1].Value.ToLowerInvariant()
            RemoteResolved = $true
            PinnedVersion  = $pinnedVersion
          }
          if ($customMetaUrl -or $verCmp -gt 0) {
            return $openVsxCand
          }
        }
      }
    } catch { }
  }

  $prebuiltShaUrl = if ($env:EMTROLY_CODEX_PREBUILT_VSIX_SHA256_URL) { $env:EMTROLY_CODEX_PREBUILT_VSIX_SHA256_URL.Trim() } else { $prebuiltUrl + '.sha256' }
  $prebuiltParsed = $null
  $prebuiltTrusted = [uri]::TryCreate($prebuiltUrl, [UriKind]::Absolute, [ref]$prebuiltParsed) -and
    (($prebuiltParsed.Scheme -ieq 'https' -and ([string]$prebuiltParsed.Host).ToLowerInvariant() -match '(^|\.)github(\.com|usercontent\.com)$') -or
     ($prebuiltParsed.Scheme -ieq 'http' -and $prebuiltParsed.Host -in @('127.0.0.1', 'localhost')))
  $shaParsed = $null
  $shaTrusted = [uri]::TryCreate($prebuiltShaUrl, [UriKind]::Absolute, [ref]$shaParsed) -and
    (($shaParsed.Scheme -ieq 'https' -and ([string]$shaParsed.Host).ToLowerInvariant() -match '(^|\.)github(\.com|usercontent\.com)$') -or
     ($shaParsed.Scheme -ieq 'http' -and $shaParsed.Host -in @('127.0.0.1', 'localhost')))
  if ($prebuiltTrusted -and $shaTrusted) {
    try {
      $shaResp = Invoke-WebRequest -UseBasicParsing -Method Get -Uri $prebuiltShaUrl -TimeoutSec 8 -MaximumRedirection 5
      $shaTxt = if ($shaResp.Content -is [byte[]]) { [System.Text.Encoding]::UTF8.GetString($shaResp.Content) } else { [string]$shaResp.Content }
      $mSha = [regex]::Match($shaTxt, '(?i)\b([a-f0-9]{64})\b')
      if ($mSha.Success) {
        return [pscustomobject]@{ Version = $pinnedVersion; Url = $prebuiltUrl; Hash = $mSha.Groups[1].Value.ToLowerInvariant(); RemoteResolved = $true; PinnedVersion = $pinnedVersion }
      }
    } catch { }
  }

  if ($null -ne $openVsxCand) {
    return $openVsxCand
  }

  return [pscustomobject]@{
    Version        = $pinnedVersion
    Url            = $pinnedUrl
    Hash           = $pinnedHash
    RemoteResolved = $false
    PinnedVersion  = $pinnedVersion
  }
}

function Get-EmTroLyCodexExecutableVersionInfo {
  param([string]$ExecutablePath = '')
  if ([string]::IsNullOrWhiteSpace($ExecutablePath)) {
    return [pscustomobject]@{ PackageVersion = ''; CliVersion = ''; Kind = 'unknown' }
  }
  try {
    $norm = [IO.Path]::GetFullPath($ExecutablePath)
    if ($norm -match '[\\/](?:Antigravity[\\/]Extensions|\.(?:antigravity-ide|antigravity|vscode)[\\/]extensions)[\\/]openai\.chatgpt-[^\\/]+[\\/]bin[\\/]windows-x86_64[\\/]codex\.exe$') {
      $extDir = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $norm))
      $pkgFile = Join-Path $extDir 'package.json'
      if (Test-Path -LiteralPath $pkgFile -PathType Leaf) {
        $pkg = [IO.File]::ReadAllText($pkgFile, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
        if ($pkg -and $pkg.publisher -eq 'openai' -and $pkg.name -eq 'chatgpt' -and $pkg.version) {
          return [pscustomobject]@{ PackageVersion = ([string]$pkg.version).Trim(); CliVersion = ''; Kind = 'vsix' }
        }
      }
    }
    if ($norm -match '[\\/]Codex[\\/]bin[\\/]codex\.exe$') {
      $sidecar = Join-Path (Split-Path -Parent $norm) 'codex-cli.version.json'
      if (Test-Path -LiteralPath $sidecar -PathType Leaf) {
        $sc = [IO.File]::ReadAllText($sidecar, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
        if ($sc) {
          $vVer = if ($sc.PSObject.Properties['vsix_version'] -and $sc.vsix_version) { ([string]$sc.vsix_version).Trim() } else { '' }
          $cVer = if ($sc.PSObject.Properties['cli_version'] -and $sc.cli_version) { ([string]$sc.cli_version).Trim() } else { '' }
          if ($vVer) {
            return [pscustomobject]@{ PackageVersion = $vVer; CliVersion = $cVer; Kind = 'vsix' }
          }
        }
      }
    }
    if ($norm -match '[\\/]AutoHealCli[\\/]node_modules[\\/]\.bin[\\/]codex\.cmd$') {
      $ahRoot = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $norm))
      $ahPkg = Join-Path $ahRoot 'node_modules\@openai\codex\package.json'
      if (Test-Path -LiteralPath $ahPkg -PathType Leaf) {
        $pObj = [IO.File]::ReadAllText($ahPkg, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
        if ($pObj -and $pObj.version) {
          return [pscustomobject]@{ PackageVersion = ([string]$pObj.version).Trim(); CliVersion = ([string]$pObj.version).Trim(); Kind = 'npm' }
        }
      }
    }
  } catch { }
  return [pscustomobject]@{ PackageVersion = ''; CliVersion = ''; Kind = 'unknown' }
}

function Find-EmTroLyCodexExtensionBinDir {
  $userHomeRoot = if ($env:EMTROLY_TEST_USERPROFILE) { $env:EMTROLY_TEST_USERPROFILE } elseif ($env:USERPROFILE) { $env:USERPROFILE } else { '' }
  $emTroLyBase = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'EmTroLy' } else { '' }
  $extSearchRoots = @()
  if ($userHomeRoot) {
    $extSearchRoots += (Join-Path $userHomeRoot '.antigravity-ide\extensions')
    $extSearchRoots += (Join-Path $userHomeRoot '.antigravity\extensions')
    $extSearchRoots += (Join-Path $userHomeRoot '.vscode\extensions')
  }
  if ($emTroLyBase) {
    $extSearchRoots += (Join-Path $emTroLyBase 'Antigravity\Extensions')
  }
  $bestDir = ''
  $bestVer = ''
  foreach ($extRoot in $extSearchRoots) {
    if (-not $extRoot -or -not (Test-Path -LiteralPath $extRoot -PathType Container)) { continue }
    foreach ($dir in @(Get-ChildItem -LiteralPath $extRoot -Directory -Filter 'openai.chatgpt-*' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending)) {
      $binDir = Join-Path $dir.FullName 'bin\windows-x86_64'
      $exe = Join-Path $binDir 'codex.exe'
      if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { continue }
      $candVer = [string](Get-EmTroLyCodexExecutableVersionInfo -ExecutablePath $exe).PackageVersion
      if (-not $bestDir -or ($candVer -and (-not $bestVer -or (Compare-EmTroLyCodexExtensionVersion -Current $candVer -Target $bestVer) -gt 0))) {
        $bestDir = $binDir
        $bestVer = $candVer
      }
    }
  }
  return $bestDir
}

function Copy-EmTroLyCodexCompanionFiles {
  param(
    [string]$DestinationDir = '',
    [string]$VsixPath = '',
    [string]$SourceBinDir = ''
  )
  if ([string]::IsNullOrWhiteSpace($DestinationDir) -and $env:LOCALAPPDATA) {
    $DestinationDir = Join-Path $env:LOCALAPPDATA 'EmTroLy\Codex\bin'
  }
  if ([string]::IsNullOrWhiteSpace($DestinationDir)) { return $false }
  [void][IO.Directory]::CreateDirectory($DestinationDir)

  $copyRelativeFile = {
    param([string]$RelativePath, [string]$FromFile)
    if ([string]::IsNullOrWhiteSpace($RelativePath) -or $RelativePath -match '\.\.') { return }
    $target = Join-Path $DestinationDir ($RelativePath -replace '/','\')
    $parent = Split-Path -Parent $target
    if ($parent) { [void][IO.Directory]::CreateDirectory($parent) }
    if ($FromFile -and (Test-Path -LiteralPath $FromFile -PathType Leaf)) {
      Copy-Item -LiteralPath $FromFile -Destination $target -Force
    }
  }

  if ([string]::IsNullOrWhiteSpace($VsixPath) -and $env:LOCALAPPDATA) {
    $cached = @(Get-ChildItem -LiteralPath (Join-Path $env:LOCALAPPDATA 'EmTroLy') -Filter 'codex-*.vsix' -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1)
    if ($cached.Count -gt 0) { $VsixPath = $cached[0].FullName }
  }

  if ($VsixPath -and (Test-Path -LiteralPath $VsixPath -PathType Leaf)) {
    try {
      Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction Stop
      $zip = [System.IO.Compression.ZipFile]::OpenRead($VsixPath)
      try {
        $prefix = 'extension/bin/windows-x86_64/'
        foreach ($entry in $zip.Entries) {
          $name = ($entry.FullName -replace '\\','/')
          if (-not $name.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) { continue }
          if ([string]::IsNullOrEmpty($entry.Name)) { continue }
          $rel = $name.Substring($prefix.Length)
          if ([string]::IsNullOrWhiteSpace($rel) -or $rel -match '\.\.') { continue }
          $target = Join-Path $DestinationDir ($rel -replace '/','\')
          $parent = Split-Path -Parent $target
          if ($parent) { [void][IO.Directory]::CreateDirectory($parent) }
          [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $target, $true)
        }
      } finally {
        $zip.Dispose()
      }
    } catch { }
  }

  if ([string]::IsNullOrWhiteSpace($SourceBinDir)) {
    $SourceBinDir = Find-EmTroLyCodexExtensionBinDir
  }
  if ($SourceBinDir -and (Test-Path -LiteralPath $SourceBinDir -PathType Container)) {
    $sourceFull = [IO.Path]::GetFullPath($SourceBinDir).TrimEnd('\')
    foreach ($file in @(Get-ChildItem -LiteralPath $sourceFull -Recurse -File -ErrorAction SilentlyContinue)) {
      $rel = $file.FullName.Substring($sourceFull.Length).TrimStart('\')
      & $copyRelativeFile $rel $file.FullName
    }
  }

  $hostExe = Join-Path $DestinationDir 'codex-code-mode-host.exe'
  $cliExe = Join-Path $DestinationDir 'codex.exe'
  return ((Test-Path -LiteralPath $cliExe -PathType Leaf) -and (Test-Path -LiteralPath $hostExe -PathType Leaf))
}

function Find-EmTroLyCodexCli {
  $userHomeRoot = if ($env:EMTROLY_TEST_USERPROFILE) { $env:EMTROLY_TEST_USERPROFILE } elseif ($env:USERPROFILE) { $env:USERPROFILE } else { '' }
  $emTroLyBase = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'EmTroLy' } else { '' }
  $emTroLyCodexHome = if ($emTroLyBase) { Join-Path $emTroLyBase 'Codex' } else { '' }
  $userDotCodex = if ($userHomeRoot) { Join-Path $userHomeRoot '.codex' } else { '' }
  $hasPrivateCodexHome = $emTroLyCodexHome -and
    (Test-Path -LiteralPath (Join-Path $emTroLyCodexHome 'config.toml') -PathType Leaf) -and
    (Test-Path -LiteralPath (Join-Path $emTroLyCodexHome 'auth.json') -PathType Leaf)
  $hasUserDotCodex = $userDotCodex -and
    (Test-Path -LiteralPath (Join-Path $userDotCodex 'config.toml') -PathType Leaf) -and
    (Test-Path -LiteralPath (Join-Path $userDotCodex 'auth.json') -PathType Leaf)
  $resolvedCodexHome = if ($hasPrivateCodexHome) { $emTroLyCodexHome } elseif ($hasUserDotCodex) { $userDotCodex } else { '' }

  $bestExtExe = ''
  $bestExtVer = ''
  $extSearchRoots = @()
  if ($userHomeRoot) {
    $extSearchRoots += (Join-Path $userHomeRoot '.antigravity-ide\extensions')
    $extSearchRoots += (Join-Path $userHomeRoot '.antigravity\extensions')
  }
  if ($emTroLyBase) {
    $extSearchRoots += (Join-Path $emTroLyBase 'Antigravity\Extensions')
  }
  foreach ($extRoot in $extSearchRoots) {
    if (-not $extRoot -or -not (Test-Path -LiteralPath $extRoot -PathType Container)) { continue }
    $candidates = @(Get-ChildItem -LiteralPath $extRoot -Directory -Filter 'openai.chatgpt-*' -ErrorAction SilentlyContinue |
      Sort-Object LastWriteTime -Descending)
    foreach ($dir in $candidates) {
      $exe = Join-Path $dir.FullName 'bin\windows-x86_64\codex.exe'
      if (Test-Path -LiteralPath $exe -PathType Leaf) {
        $extInfo = Get-EmTroLyCodexExecutableVersionInfo -ExecutablePath $exe
        $candVer = [string]$extInfo.PackageVersion
        if (-not $bestExtExe -or ($candVer -and (-not $bestExtVer -or (Compare-EmTroLyCodexExtensionVersion -Current $candVer -Target $bestExtVer) -gt 0))) {
          $bestExtExe = $exe
          $bestExtVer = $candVer
        }
      }
    }
  }

  $standaloneExe = if ($emTroLyBase) { Join-Path $emTroLyBase 'Codex\bin\codex.exe' } else { '' }
  $hasStandalone = ($standaloneExe -and (Test-Path -LiteralPath $standaloneExe -PathType Leaf))
  $standaloneVer = if ($hasStandalone) { [string](Get-EmTroLyCodexExecutableVersionInfo -ExecutablePath $standaloneExe).PackageVersion } else { '' }

  if ($hasStandalone -and $standaloneVer -and (-not $bestExtExe -or -not $bestExtVer -or (Compare-EmTroLyCodexExtensionVersion -Current $standaloneVer -Target $bestExtVer) -ge 0)) {
    return [pscustomobject]@{
      Available = $true
      Executable = $standaloneExe
      CodexHome = $resolvedCodexHome
      Source = 'emtroly'
      Version = $standaloneVer
      Label = 'Sẵn sàng · Codex CLI chuẩn hệ điều hành'
    }
  }

  if ($bestExtExe) {
    return [pscustomobject]@{
      Available = $true
      Executable = $bestExtExe
      CodexHome = $resolvedCodexHome
      Source = $(if ($resolvedCodexHome) { 'emtroly' } else { 'extension' })
      Version = $bestExtVer
      Label = 'Sẵn sàng · Codex CLI trong Antigravity IDE'
    }
  }

  if ($hasStandalone) {
    return [pscustomobject]@{
      Available = $true
      Executable = $standaloneExe
      CodexHome = $resolvedCodexHome
      Source = 'emtroly'
      Version = $standaloneVer
      Label = 'Sẵn sàng · Codex CLI chuẩn hệ điều hành'
    }
  }

  $editorRoots = @()
  if ($userHomeRoot) {
    $editorRoots += (Join-Path $userHomeRoot '.vscode\extensions')
  }
  foreach ($root in $editorRoots) {
    if (-not (Test-Path -LiteralPath $root -PathType Container)) { continue }
    $candidates = @(Get-ChildItem -LiteralPath $root -Directory -Filter 'openai.chatgpt-*' -ErrorAction SilentlyContinue |
      Sort-Object LastWriteTime -Descending)
    foreach ($dir in $candidates) {
      $exe = Join-Path $dir.FullName 'bin\windows-x86_64\codex.exe'
      if (Test-Path -LiteralPath $exe -PathType Leaf) {
        $vInfo = Get-EmTroLyCodexExecutableVersionInfo -ExecutablePath $exe
        return [pscustomobject]@{
          Available = $true
          Executable = $exe
          CodexHome = $resolvedCodexHome
          Source = 'extension'
          Version = [string]$vInfo.PackageVersion
          Label = 'Sẵn sàng · Codex CLI trong tiện ích mở rộng'
        }
      }
    }
  }

  # Prefer the first private npm shim on PATH before a foreign global codex.exe.
  # This keeps installer runs deterministic when an IDE extension is installed system-wide.
  foreach ($cmdName in @('codex.cmd', 'codex.exe')) {
    $found = @(Get-Command $cmdName -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($found.Count -gt 0 -and $found[0].Source -and (Test-Path -LiteralPath $found[0].Source -PathType Leaf)) {
      $defaultHome = if ($hasPrivateCodexHome) {
        $emTroLyCodexHome
      } elseif ($env:USERPROFILE -and (Test-Path -LiteralPath (Join-Path $env:USERPROFILE '.codex') -PathType Container)) {
        Join-Path $env:USERPROFILE '.codex'
      } else { '' }
      return [pscustomobject]@{
        Available = $true
        Executable = $found[0].Source
        CodexHome = $defaultHome
        Source = 'path'
        Label = 'Sẵn sàng · Codex CLI trên máy'
      }
    }
  }

  if ($emTroLyBase) {
    $autoHealCmd = Join-Path $emTroLyBase 'AutoHealCli\node_modules\.bin\codex.cmd'
    if (Test-Path -LiteralPath $autoHealCmd -PathType Leaf) {
      $autoHealJs = Join-Path $emTroLyBase 'AutoHealCli\node_modules\@openai\codex\bin\codex.js'
      $autoHealWinPkg = Join-Path $emTroLyBase 'AutoHealCli\node_modules\@openai\codex-win32-x64'
      if (-not (Test-Path -LiteralPath $autoHealJs -PathType Leaf) -or (Test-Path -LiteralPath $autoHealWinPkg -PathType Container)) {
        return [pscustomobject]@{
          Available = $true
          Executable = $autoHealCmd
          CodexHome = if ($hasPrivateCodexHome) { $emTroLyCodexHome } else { '' }
          Source = 'emtroly'
          Label = 'Sẵn sàng · Codex CLI tự sửa lỗi của Em Trợ Lý'
        }
      }
    }
  }

  return [pscustomobject]@{
    Available = $false
    Executable = ''
    CodexHome = if ($hasPrivateCodexHome) { $emTroLyCodexHome } else { '' }
    Source = 'none'
    Label = 'Chưa tìm thấy Codex CLI (hãy cài ở mục Cài đặt trước)'
  }
}

function Sync-EmTroLyUserCodexHome {
  param(
    [Parameter(Mandatory=$true)][string]$ApiKey,
    [string]$Model = 'gpt-6.2-sol',
    [string]$BaseUrl = 'https://codex.anhlaptrinh.vn/v1',
    [string]$UserHome = ''
  )
  if ($env:EMTROLY_SKIP_DEFAULT_CODEX_SYNC -eq '1') { return $false }
  $homeRoot = if (-not [string]::IsNullOrWhiteSpace($UserHome)) { $UserHome } elseif ($env:USERPROFILE) { $env:USERPROFILE } else { '' }
  if ([string]::IsNullOrWhiteSpace($homeRoot)) { return $false }
  $cleanKey = ([string]$ApiKey).Trim()
  $cleanUrl = ([string]$BaseUrl).Trim().TrimEnd('/')
  if ([string]::IsNullOrWhiteSpace($cleanKey) -or $cleanUrl -cne 'https://codex.anhlaptrinh.vn/v1') { return $false }
  $cleanModel = if ($Model -match '^[A-Za-z0-9._-]+$') { $Model.Trim() } else { 'gpt-6.2-sol' }
  try {
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    $dotCodex = Join-Path $homeRoot '.codex'
    if (-not (Test-Path -LiteralPath $dotCodex -PathType Container)) {
      New-CodexPrivateDirectory $dotCodex
    }
    $cfgPath = Join-Path $dotCodex 'config.toml'
    $existingRaw = if (Test-Path -LiteralPath $cfgPath -PathType Leaf) { [IO.File]::ReadAllText($cfgPath, [System.Text.Encoding]::UTF8) } else { '' }
    $lines = @($existingRaw -split "\r?\n")
    $topLines = New-Object System.Collections.Generic.List[string]
    $sectionLines = New-Object System.Collections.Generic.List[string]
    $inSection = $false
    $skipRouterSection = $false
    foreach ($line in $lines) {
      if ($line -match '^\s*\[([^\]]+)\]\s*(?:#.*)?$') {
        $inSection = $true
        $secName = $Matches[1].Trim()
        if ($secName -ieq 'model_providers.router') {
          $skipRouterSection = $true
          continue
        }
        $skipRouterSection = $false
        [void]$sectionLines.Add($line)
        continue
      }
      if (-not $inSection) {
        if ($line -match '^\s*(model_provider|model|model_context_window|model_auto_compact_token_limit|tool_output_token_limit|project_doc_max_bytes|cli_auth_credentials_store|preferred_auth_method)\s*=') { continue }
        [void]$topLines.Add($line)
      } elseif (-not $skipRouterSection) {
        [void]$sectionLines.Add($line)
      }
    }
    $headerBlock = @(
      'model_provider = "router"'
      "model = `"$cleanModel`""
      'model_context_window = 272000'
      'model_auto_compact_token_limit = 180000'
      'tool_output_token_limit = 10000'
      'project_doc_max_bytes = 65536'
      'cli_auth_credentials_store = "file"'
    )
    $outLines = New-Object System.Collections.Generic.List[string]
    foreach ($hLine in $headerBlock) { [void]$outLines.Add($hLine) }
    foreach ($tLine in $topLines) {
      if (-not [string]::IsNullOrWhiteSpace($tLine)) { [void]$outLines.Add($tLine) }
    }
    while ($sectionLines.Count -gt 0 -and [string]::IsNullOrWhiteSpace($sectionLines[$sectionLines.Count - 1])) {
      $sectionLines.RemoveAt($sectionLines.Count - 1)
    }
    if ($sectionLines.Count -gt 0) { [void]$outLines.Add('') }
    foreach ($sLine in $sectionLines) { [void]$outLines.Add($sLine) }
    [void]$outLines.Add('')
    [void]$outLines.Add('[model_providers.router]')
    [void]$outLines.Add('name = "router"')
    [void]$outLines.Add("base_url = `"$cleanUrl`"")
    [void]$outLines.Add('wire_api = "responses"')
    [void]$outLines.Add('requires_openai_auth = true')
    $finalToml = ($outLines -join "`r`n") + "`r`n"
    [IO.File]::WriteAllText($cfgPath, $finalToml, $utf8NoBom)

    $authPath = Join-Path $dotCodex 'auth.json'
    $authObj = [ordered]@{}
    if (Test-Path -LiteralPath $authPath -PathType Leaf) {
      try {
        $prevAuth = [IO.File]::ReadAllText($authPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
        if ($prevAuth) {
          foreach ($prop in $prevAuth.PSObject.Properties) {
            if ($prop.Name -notin @('OPENAI_API_KEY', 'auth_mode', 'tokens', 'last_refresh')) {
              $authObj[$prop.Name] = $prop.Value
            }
          }
        }
      } catch { }
    }
    $authObj['OPENAI_API_KEY'] = $cleanKey
    [IO.File]::WriteAllText($authPath, ($authObj | ConvertTo-Json -Compress), $utf8NoBom)

    if ($env:APPDATA) {
      foreach ($appDirName in @('Antigravity IDE', 'Antigravity')) {
        $appCfgDir = Join-Path $env:APPDATA $appDirName
        $userSettDir = Join-Path $appCfgDir 'User'
        $userSettFile = Join-Path $userSettDir 'settings.json'
        if ((Test-Path -LiteralPath $appCfgDir -PathType Container) -or (Test-Path -LiteralPath $userSettFile -PathType Leaf)) {
          [void][IO.Directory]::CreateDirectory($userSettDir)
          $sMap = [ordered]@{}
          if (Test-Path -LiteralPath $userSettFile -PathType Leaf) {
            try {
              $oldSett = [IO.File]::ReadAllText($userSettFile, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
              if ($oldSett) {
                foreach ($sp in $oldSett.PSObject.Properties) { $sMap[$sp.Name] = $sp.Value }
              }
            } catch { }
          }
          $sMap['chatgpt.runCodexInWindowsSubsystemForLinux'] = $false
          [IO.File]::WriteAllText($userSettFile, ($sMap | ConvertTo-Json -Depth 10), $utf8NoBom)
        }
      }
    }
    Install-EmTroLyAltCodexSkillAndGuard -UserHome $homeRoot
    return $true
  } catch {
    return $false
  }
}

function Sync-EmTroLyAntigravityDefaultExtension {
  param([string]$UserHome = '')
  if ($env:EMTROLY_SKIP_DEFAULT_CODEX_SYNC -eq '1') { return $false }
  $homeRoot = if (-not [string]::IsNullOrWhiteSpace($UserHome)) { $UserHome } elseif ($env:EMTROLY_TEST_USERPROFILE) { $env:EMTROLY_TEST_USERPROFILE } elseif ($env:USERPROFILE) { $env:USERPROFILE } else { '' }
  if ([string]::IsNullOrWhiteSpace($homeRoot)) { return $false }
  Repair-EmTroLyCodexExtensionCompatibility -UserHome $homeRoot
  $defaultExtRoot = Join-Path $homeRoot '.antigravity-ide\extensions'
  $existingDefault = @(Get-ChildItem -LiteralPath $defaultExtRoot -Directory -Filter 'openai.chatgpt-*' -ErrorAction SilentlyContinue | Sort-Object LastWriteTimeUtc -Descending)
  $targetExtDir = ''
  $targetFolderName = ''
  $srcVer = ''

  if ($existingDefault.Count -gt 0) {
    $targetExtDir = $existingDefault[0].FullName
    $targetFolderName = $existingDefault[0].Name
    $pkgExisting = Join-Path $targetExtDir 'package.json'
    if (Test-Path -LiteralPath $pkgExisting -PathType Leaf) {
      try { $srcVer = [string](([IO.File]::ReadAllText($pkgExisting, [System.Text.Encoding]::UTF8) | ConvertFrom-Json).version) } catch { }
    }
  } elseif ($env:LOCALAPPDATA) {
    $emExtRoot = Join-Path $env:LOCALAPPDATA 'EmTroLy\Antigravity\Extensions'
    if (Test-Path -LiteralPath $emExtRoot -PathType Container) {
      $srcExt = @(Get-ChildItem -LiteralPath $emExtRoot -Directory -Filter 'openai.chatgpt-*' -ErrorAction SilentlyContinue | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1)
      if ($srcExt.Count -gt 0) {
        $srcPkgPath = Join-Path $srcExt[0].FullName 'package.json'
        if (Test-Path -LiteralPath $srcPkgPath -PathType Leaf) {
          try {
            $srcPkg = [IO.File]::ReadAllText($srcPkgPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
            $srcVer = [string]$srcPkg.version
            if ($srcVer) {
              $targetFolderName = "openai.chatgpt-$srcVer-win32-x64"
              $targetExtDir = Join-Path $defaultExtRoot $targetFolderName
              [void][IO.Directory]::CreateDirectory($defaultExtRoot)
              Copy-Item -LiteralPath $srcExt[0].FullName -Destination $targetExtDir -Recurse -Force
              Repair-EmTroLyCodexExtensionCompatibility -UserHome $homeRoot
            }
          } catch { }
        }
      }
    }
  }

  if (-not $targetExtDir -or -not $srcVer) { return $true }
  try {
    $extJsonPath = Join-Path $defaultExtRoot 'extensions.json'
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    $entries = New-Object System.Collections.ArrayList
    $alreadyRegistered = $false
    if (Test-Path -LiteralPath $extJsonPath -PathType Leaf) {
      try {
        $parsedArr = [IO.File]::ReadAllText($extJsonPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
        foreach ($it in @($parsedArr)) {
          if ($it -and $it.identifier) {
            if ($it.identifier.id -eq 'openai.chatgpt' -and $it.version -eq $srcVer) {
              $alreadyRegistered = $true
              [void]$entries.Add($it)
            } elseif ($it.identifier.id -ne 'openai.chatgpt') {
              [void]$entries.Add($it)
            }
          }
        }
      } catch { }
    }
    if (-not $alreadyRegistered) {
      $unixPath = '/' + ($targetExtDir -replace '\\', '/').TrimStart('/')
      $newEntry = [ordered]@{
        identifier = [ordered]@{ id = 'openai.chatgpt' }
        version = $srcVer
        location = [ordered]@{ '$mid' = 1; path = $unixPath; scheme = 'file' }
        relativeLocation = $targetFolderName
        metadata = [ordered]@{
          installedTimestamp = [long]([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds())
          targetPlatform = 'win32-x64'
        }
      }
      [void]$entries.Add($newEntry)
      [IO.File]::WriteAllText($extJsonPath, (ConvertTo-Json -InputObject @($entries.ToArray()) -Depth 8 -Compress), $utf8NoBom)
    }
    Install-EmTroLyAltCodexSkillAndGuard -UserHome $homeRoot
    return $true
  } catch {
    return $false
  }
}

function Install-EmTroLyCodexCliFirst {
  param(
    [Parameter(Mandatory=$true)][psobject]$Settings,
    [string]$PayloadRoot = '',
    [string]$StatusFile = '',
    [string]$EditorJobId = '',
    [switch]$ForceConfigUpdate,
    [switch]$CheckLatestVersion,
    [switch]$ForceUpdate
  )
  if (-not $env:LOCALAPPDATA) {
    return [pscustomobject]@{ Installed = $false; Skipped = $false; UpToDate = $false; Version = ''; TargetVersion = ''; Executable = ''; CodexHome = '' }
  }
  $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
  $writeMsg = {
    param([string]$Msg)
    if ($StatusFile) {
      $bytes = [System.Text.Encoding]::UTF8.GetBytes([string]$Msg)
      for ($attempt = 1; $attempt -le 8; $attempt++) {
        $fs = $null
        try {
          $share = [System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete
          $fs = New-Object System.IO.FileStream($StatusFile, [System.IO.FileMode]::OpenOrCreate, [System.IO.FileAccess]::Write, $share)
          $fs.SetLength(0)
          if ($bytes.Length -gt 0) { $fs.Write($bytes, 0, $bytes.Length) }
          $fs.Flush()
          break
        } catch {
          if ($attempt -lt 8) { Start-Sleep -Milliseconds 20 }
        } finally {
          if ($null -ne $fs) { try { $fs.Dispose() } catch { } }
        }
      }
    }
  }

  & $writeMsg 'Đang cài đặt và cấu hình Codex CLI trước tiên...'

  $emBase = Join-Path $env:LOCALAPPDATA 'EmTroLy'
  $codexHome = Join-Path $emBase 'Codex'
  $codexBinDir = Join-Path $codexHome 'bin'
  $standaloneExe = Join-Path $codexBinDir 'codex.exe'
  $receiptPath = Join-Path $emBase 'installer-job.txt'

  $emBaseExistedBefore = Test-Path -LiteralPath $emBase -PathType Container
  if (-not $emBaseExistedBefore -and -not (Test-Path -LiteralPath $emBase)) {
    New-CodexPrivateDirectory $emBase
    if ($EditorJobId -match '^[a-f0-9]{32}$') {
      [IO.File]::WriteAllText($receiptPath, $EditorJobId, $utf8NoBom)
    }
  }
  if (-not (Test-Path -LiteralPath $codexHome -PathType Container)) {
    New-CodexPrivateDirectory $codexHome
  }

  $apiKey = if ($Settings -and $Settings.PSObject.Properties['ai_api_key']) { ([string]$Settings.ai_api_key).Trim() } else { '' }
  $model = if ($Settings -and $Settings.PSObject.Properties['model'] -and [string]$Settings.model -match '^[A-Za-z0-9._-]+$') { ([string]$Settings.model).Trim() } else { 'gpt-6.2-sol' }
  $baseUrl = if ($Settings -and $Settings.PSObject.Properties['base_url'] -and [string]$Settings.base_url -match '^https://') { ([string]$Settings.base_url).Trim().TrimEnd('/') } else { 'https://codex.anhlaptrinh.vn/v1' }
  $skipEditor = ($Settings -and $Settings.PSObject.Properties['skip_editor'] -and [bool]$Settings.skip_editor)

  # Only seed/update Codex config & auth if not colliding with a foreign completed EmTroLy folder
  $canWriteCodexConfig = $ForceConfigUpdate -or (-not $emBaseExistedBefore) -or
    (-not (Test-Path -LiteralPath $receiptPath -PathType Leaf)) -or
    ($EditorJobId -and ([IO.File]::ReadAllText($receiptPath).Trim() -ceq $EditorJobId)) -or
    $skipEditor

  if ($canWriteCodexConfig -and -not [string]::IsNullOrWhiteSpace($apiKey)) {
    $cfgToml = @"
model_provider = "router"
model = "$model"
model_context_window = 272000
model_auto_compact_token_limit = 180000
tool_output_token_limit = 10000
project_doc_max_bytes = 65536
cli_auth_credentials_store = "file"

[model_providers.router]
name = "router"
base_url = "$baseUrl"
wire_api = "responses"
requires_openai_auth = true
"@
    [IO.File]::WriteAllText((Join-Path $codexHome 'config.toml'), $cfgToml, $utf8NoBom)
    [IO.File]::WriteAllText((Join-Path $codexHome 'auth.json'), (@{ OPENAI_API_KEY = $apiKey } | ConvertTo-Json -Compress), $utf8NoBom)
    [void](Sync-EmTroLyUserCodexHome -ApiKey $apiKey -Model $model -BaseUrl $baseUrl)
  }
  Install-EmTroLyAltCodexSkillAndGuard -PayloadRoot $PayloadRoot

  $existingInfo = Find-EmTroLyCodexCli
  $autoCheckLatest = ($env:EMTROLY_SKIP_REMOTE_VERSION_CHECK -ne '1') -and (-not ((-not [string]::IsNullOrEmpty($env:TEST_MODE)) -and [string]::IsNullOrWhiteSpace($env:EMTROLY_CODEX_OPENVSX_URL)))
  $wantVersionCheck = [bool]($CheckLatestVersion -or $ForceUpdate -or $autoCheckLatest)
  if (-not $wantVersionCheck) {
    if ($existingInfo.Available -and ($existingInfo.Source -eq 'emtroly' -or $baseUrl -cne 'https://codex.anhlaptrinh.vn/v1') -and $existingInfo.Executable -and (Test-Path -LiteralPath $existingInfo.Executable -PathType Leaf)) {
      try { [void](Register-EmTroLyCodexCli -PayloadRoot $PayloadRoot) } catch { }
      $openclawBin = Join-Path $env:LOCALAPPDATA 'OpenClaw\bin'
      if ((Test-Path -LiteralPath $openclawBin -PathType Container) -and ($env:Path -notlike "*$openclawBin*")) {
        $env:Path = "$openclawBin;$env:Path"
      }
      $fastVer = if ($existingInfo.PSObject.Properties['Version']) { [string]$existingInfo.Version } else { '' }
      return [pscustomobject]@{
        Installed     = $true
        Skipped       = $false
        UpToDate      = $false
        Version       = $fastVer
        TargetVersion = $fastVer
        Executable    = $existingInfo.Executable
        CodexHome     = if ($existingInfo.CodexHome) { $existingInfo.CodexHome } else { $codexHome }
      }
    }
  } elseif ($existingInfo.Available -and $baseUrl -cne 'https://codex.anhlaptrinh.vn/v1' -and $existingInfo.Executable -and (Test-Path -LiteralPath $existingInfo.Executable -PathType Leaf)) {
    try { [void](Register-EmTroLyCodexCli -PayloadRoot $PayloadRoot) } catch { }
    $extFastVer = if ($existingInfo.PSObject.Properties['Version']) { [string]$existingInfo.Version } else { '' }
    return [pscustomobject]@{
      Installed     = $true
      Skipped       = $true
      UpToDate      = $true
      Version       = $extFastVer
      TargetVersion = $extFastVer
      Executable    = $existingInfo.Executable
      CodexHome     = if ($existingInfo.CodexHome) { $existingInfo.CodexHome } else { $codexHome }
    }
  }

  & $writeMsg 'Đang kiểm tra phiên bản Codex CLI trên máy...'
  $vsixTarget = Resolve-EmTroLyCodexVsixTarget
  $extensionVersion = $vsixTarget.Version
  $extensionUrl = $vsixTarget.Url
  $extensionHash = $vsixTarget.Hash

  if (-not $ForceUpdate -and $existingInfo.Available -and $existingInfo.Executable -and (Test-Path -LiteralPath $existingInfo.Executable -PathType Leaf)) {
    $verDetail = Get-EmTroLyCodexExecutableVersionInfo -ExecutablePath $existingInfo.Executable
    $curPkgVer = if ($verDetail.PackageVersion) { [string]$verDetail.PackageVersion } elseif ($existingInfo.PSObject.Properties['Version']) { [string]$existingInfo.Version } else { '' }
    if ($curPkgVer -and (Compare-EmTroLyCodexExtensionVersion -Current $curPkgVer -Target $extensionVersion) -ge 0) {
      Repair-EmTroLyCodexExtensionCompatibility
      try { [void](Copy-EmTroLyCodexCompanionFiles -VsixPath (Join-Path $emBase ('codex-' + $extensionVersion + '.vsix'))) } catch { }
      try { [void](Register-EmTroLyCodexCli -PayloadRoot $PayloadRoot) } catch { }
      $openclawBin = Join-Path $env:LOCALAPPDATA 'OpenClaw\bin'
      if ((Test-Path -LiteralPath $openclawBin -PathType Container) -and ($env:Path -notlike "*$openclawBin*")) {
        $env:Path = "$openclawBin;$env:Path"
      }
      if ((Compare-EmTroLyCodexExtensionVersion -Current $curPkgVer -Target $extensionVersion) -gt 0) {
        & $writeMsg "✓ Codex CLI trên máy (v$curPkgVer) cao hơn bản trong Em Trợ Lý (v$extensionVersion) — đã ở phiên bản mới nhất, giữ nguyên không cần nâng cấp."
      } else {
        & $writeMsg "✓ Codex CLI đã ở phiên bản mới nhất (v$curPkgVer) — giữ nguyên không cần tải lại."
      }
      return [pscustomobject]@{
        Installed     = $true
        Skipped       = $true
        UpToDate      = $true
        Version       = $curPkgVer
        TargetVersion = $extensionVersion
        Executable    = $existingInfo.Executable
        CodexHome     = if ($existingInfo.CodexHome) { $existingInfo.CodexHome } else { $codexHome }
      }
    }
  }

  if ($env:OS -eq 'Windows_NT' -and $baseUrl -ceq 'https://codex.anhlaptrinh.vn/v1') {
    $cachedVsix = Join-Path $emBase ('codex-' + $extensionVersion + '.vsix')
    $vsixReady = (Test-Path -LiteralPath $cachedVsix -PathType Leaf) -and ((Get-FileHash -LiteralPath $cachedVsix -Algorithm SHA256).Hash -ieq $extensionHash)

    if (-not $vsixReady) {
      $tmpDlDir = Join-Path $env:TEMP ('emtroly-editor-' + [guid]::NewGuid().ToString('N'))
      [void][IO.Directory]::CreateDirectory($tmpDlDir)
      $tmpVsix = Join-Path $tmpDlDir 'codex.vsix'
      try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Add-Type -AssemblyName System.Net.Http -ErrorAction SilentlyContinue
        $knownTotalLen = 474000000L
        $dlUrlCandidates = @($extensionUrl)
        if ($extensionUrl -match '^https://open-vsx\.org/api/(.+)/file/(.+)$') {
          $dlUrlCandidates = @("https://openvsx.eclipsecontent.org/$($Matches[1])/$($Matches[2])", $extensionUrl)
        }
        for ($dlTry = 1; $dlTry -le 3; $dlTry++) {
          $activeExtUrl = $dlUrlCandidates[($dlTry - 1) % $dlUrlCandidates.Count]
          $handler = $null
          $client = $null
          $inStream = $null
          $outStream = $null
          try {
            $resumeAt = if (Test-Path -LiteralPath $tmpVsix -PathType Leaf) { (Get-Item -LiteralPath $tmpVsix).Length } else { 0L }
            if ($resumeAt -gt 0 -and ((Get-FileHash -LiteralPath $tmpVsix -Algorithm SHA256).Hash -ieq $extensionHash)) {
              Move-Item -LiteralPath $tmpVsix -Destination $cachedVsix -Force
              $vsixReady = $true
              break
            }
            if ($resumeAt -eq 0) {
              & $writeMsg "Đang tải gói Codex CLI & Extension v$extensionVersion mới nhất (khoảng 450 MB)..."
              $handler = New-Object System.Net.Http.HttpClientHandler
              $handler.AutomaticDecompression = [System.Net.DecompressionMethods]::GZip -bor [System.Net.DecompressionMethods]::Deflate
              $client = New-Object System.Net.Http.HttpClient($handler)
              $client.Timeout = [TimeSpan]::FromMinutes(20)
              $resp = $client.GetAsync($activeExtUrl, [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead).GetAwaiter().GetResult()
              [void]$resp.EnsureSuccessStatusCode()
              $totalLen = if ($resp.Content.Headers.ContentLength) { [long]$resp.Content.Headers.ContentLength } else { $knownTotalLen }
              $knownTotalLen = $totalLen
              $inStream = $resp.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
              $outStream = New-Object System.IO.FileStream($tmpVsix, [System.IO.FileMode]::Create, [System.IO.FileAccess]::Write, [System.IO.FileShare]::Read, 262144)
              $buf = New-Object byte[] 262144
              $readTotal = 0L
              $sw = [Diagnostics.Stopwatch]::StartNew()
              $lastTick = -2000L
              while (($n = $inStream.Read($buf, 0, $buf.Length)) -gt 0) {
                $outStream.Write($buf, 0, $n)
                $readTotal += $n
                if (($sw.ElapsedMilliseconds - $lastTick) -ge 450) {
                  $lastTick = $sw.ElapsedMilliseconds
                  $pct = [Math]::Min(99, [int][Math]::Floor(($readTotal * 100.0) / [Math]::Max(1L, $totalLen)))
                  $mbCur = [Math]::Round($readTotal / 1MB, 1)
                  $mbMax = [Math]::Round($totalLen / 1MB, 0)
                  $spd = [Math]::Round(($readTotal / 1MB) / [Math]::Max(0.1, $sw.Elapsed.TotalSeconds), 1)
                  & $writeMsg "Đang tải gói Codex CLI & Extension... $pct% ($mbCur / $mbMax MB · $spd MB/s)"
                }
              }
              $outStream.Flush()
              $outStream.Dispose(); $outStream = $null
              $inStream.Dispose(); $inStream = $null
              $client.Dispose(); $client = $null
              $handler.Dispose(); $handler = $null
              if ((Get-FileHash -LiteralPath $tmpVsix -Algorithm SHA256).Hash -ieq $extensionHash) {
                Move-Item -LiteralPath $tmpVsix -Destination $cachedVsix -Force
                $vsixReady = $true
                break
              }
              Remove-Item -LiteralPath $tmpVsix -Force -ErrorAction SilentlyContinue
            } else {
              throw 'resume-via-curl'
            }
          } catch {
            if ($outStream) { try { $outStream.Flush() } catch { }; try { $outStream.Dispose() } catch { } }
            if ($inStream) { try { $inStream.Dispose() } catch { } }
            if ($client) { try { $client.Dispose() } catch { } }
            if ($handler) { try { $handler.Dispose() } catch { } }
            $curlFallback = Join-Path $env:SystemRoot 'System32\curl.exe'
            if ((Test-Path -LiteralPath $curlFallback -PathType Leaf) -and $extensionUrl -match '^https://') {
              $prevEaCurl = $ErrorActionPreference
              try {
                $ErrorActionPreference = 'Continue'
                $stagnant = 0
                for ($hop = 1; $hop -le 120 -and $stagnant -lt 8; $hop++) {
                  $curVBytes = if (Test-Path -LiteralPath $tmpVsix -PathType Leaf) { (Get-Item -LiteralPath $tmpVsix).Length } else { 0L }
                  $mbVHop = [Math]::Round($curVBytes / 1MB, 1)
                  $mbVMax = [Math]::Round($knownTotalLen / 1MB, 0)
                  $pctVHop = [Math]::Min(99, [int][Math]::Floor(($curVBytes * 100.0) / [Math]::Max(1L, $knownTotalLen)))
                  & $writeMsg "Đang tải nối tiếp Codex VSIX... $pctVHop% ($mbVHop / $mbVMax MB · chặng $hop)"
                  & $curlFallback -sS --fail --location --http1.1 --tlsv1.2 --connect-timeout 25 --max-time 180 --speed-limit 10240 --speed-time 15 -A 'AnhLapTrinh-EmTroLy-Installer/1.0' -C - -o $tmpVsix $activeExtUrl 2>$null
                  $curlRc = $LASTEXITCODE
                  if (Test-Path -LiteralPath $tmpVsix -PathType Leaf) {
                    $newVBytes = (Get-Item -LiteralPath $tmpVsix).Length
                    if ($curlRc -eq 0 -or $newVBytes -ge $knownTotalLen) {
                      if ((Get-FileHash -LiteralPath $tmpVsix -Algorithm SHA256).Hash -ieq $extensionHash) {
                        Move-Item -LiteralPath $tmpVsix -Destination $cachedVsix -Force
                        $vsixReady = $true
                        break
                      }
                      if ($curlRc -eq 0) {
                        Remove-Item -LiteralPath $tmpVsix -Force -ErrorAction SilentlyContinue
                        $stagnant++
                        continue
                      }
                    }
                    if ($curlRc -eq 33 -or $newVBytes -lt $curVBytes) {
                      Remove-Item -LiteralPath $tmpVsix -Force -ErrorAction SilentlyContinue
                      $stagnant++
                    } elseif ($newVBytes -gt $curVBytes) {
                      $stagnant = 0
                    } else {
                      $stagnant++
                    }
                  } else {
                    $stagnant++
                  }
                  if ($hop -lt 120) { Start-Sleep -Milliseconds 150 }
                }
                if ($vsixReady) { break }
              } catch {
              } finally {
                $ErrorActionPreference = $prevEaCurl
              }
            }
            if ($dlTry -lt 3) { Start-Sleep -Seconds (2 * $dlTry) }
          }
        }
      } finally {
        if (Test-Path -LiteralPath $tmpDlDir) { Remove-Item -LiteralPath $tmpDlDir -Recurse -Force -ErrorAction SilentlyContinue }
      }
    }

    if ($vsixReady -and $canWriteCodexConfig) {
      & $writeMsg "Đang giải nén và kích hoạt Codex CLI v$extensionVersion..."
      try {
        Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction Stop
        [void][IO.Directory]::CreateDirectory($codexBinDir)
        $zip = [System.IO.Compression.ZipFile]::OpenRead($cachedVsix)
        try {
          $entry = $zip.Entries | Where-Object { $_.FullName -replace '\\','/' -ieq 'extension/bin/windows-x86_64/codex.exe' } | Select-Object -First 1
          if ($entry) {
            [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $standaloneExe, $true)
          }
        } finally {
          $zip.Dispose()
        }
        try { [void](Copy-EmTroLyCodexCompanionFiles -DestinationDir $codexBinDir -VsixPath $cachedVsix) } catch { }
        if (Test-Path -LiteralPath $standaloneExe -PathType Leaf) {
          $cliVerStr = ''
          try {
            $vPsi = New-Object System.Diagnostics.ProcessStartInfo
            $vPsi.FileName = $standaloneExe
            $vPsi.Arguments = '--version'
            $vPsi.UseShellExecute = $false
            $vPsi.CreateNoWindow = $true
            $vPsi.RedirectStandardOutput = $true
            $vPsi.RedirectStandardError = $true
            $vProc = [System.Diagnostics.Process]::Start($vPsi)
            if ($vProc.WaitForExit(5000) -and $vProc.ExitCode -eq 0) {
              $vTxt = ($vProc.StandardOutput.ReadToEnd() + ' ' + $vProc.StandardError.ReadToEnd()).Trim()
              $mCli = [regex]::Match($vTxt, '([0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.]+)?)')
              if ($mCli.Success) { $cliVerStr = $mCli.Groups[1].Value }
            } else {
              try { if (-not $vProc.HasExited) { $vProc.Kill() } } catch { }
            }
            try { $vProc.Dispose() } catch { }
          } catch { }
          $exeSha256 = try { (Get-FileHash -LiteralPath $standaloneExe -Algorithm SHA256).Hash.ToLowerInvariant() } catch { '' }
          $scPayload = [ordered]@{
            vsix_version = $extensionVersion
            cli_version  = $cliVerStr
            sha256       = $exeSha256
            updated_at   = [DateTimeOffset]::UtcNow.ToString('o')
          } | ConvertTo-Json -Compress
          [IO.File]::WriteAllText((Join-Path $codexBinDir 'codex-cli.version.json'), $scPayload, $utf8NoBom)
        }
      } catch { }
      if ($skipEditor -and (Test-Path -LiteralPath $standaloneExe -PathType Leaf)) {
        Remove-Item -LiteralPath $cachedVsix -Force -ErrorAction SilentlyContinue
      }
    }
  }

  # Fallback to npm @openai/codex if standalone VSIX extraction wasn't available
  if (-not (Test-Path -LiteralPath $standaloneExe -PathType Leaf) -and (Get-Command Ensure-AutoHealCodexBinary -ErrorAction SilentlyContinue)) {
    if ($env:OS -eq 'Windows_NT' -and $baseUrl -ceq 'https://codex.anhlaptrinh.vn/v1') {
      try { [void](Ensure-AutoHealCodexBinary -PayloadRoot $PayloadRoot) } catch { }
    }
  }

  $finalInfo = Find-EmTroLyCodexCli
  if ($finalInfo.Available) {
    try { [void](Register-EmTroLyCodexCli -PayloadRoot $PayloadRoot) } catch { }
    $openclawBin = Join-Path $env:LOCALAPPDATA 'OpenClaw\bin'
    if ((Test-Path -LiteralPath $openclawBin -PathType Container) -and ($env:Path -notlike "*$openclawBin*")) {
      $env:Path = "$openclawBin;$env:Path"
    }
  }

  $finalVer = if ($finalInfo.PSObject.Properties['Version'] -and $finalInfo.Version) { [string]$finalInfo.Version } else { $extensionVersion }
  return [pscustomobject]@{
    Installed     = [bool]$finalInfo.Available
    Skipped       = $false
    UpToDate      = [bool]$finalInfo.Available
    Version       = $finalVer
    TargetVersion = $extensionVersion
    Executable    = [string]$finalInfo.Executable
    CodexHome     = if ($finalInfo.CodexHome) { [string]$finalInfo.CodexHome } else { $codexHome }
  }
}

function Format-CodexProcessArgument([string]$Value) {
  if ($Value -match '[\r\n]') { throw 'codex-invalid-argument' }
  if ($Value.Length -gt 0 -and $Value -notmatch '[\s"]') { return $Value }
  $escaped = [regex]::Replace($Value, '(\\*)"', '$1$1\"')
  $escaped = [regex]::Replace($escaped, '(\\+)$', '$1$1')
  return '"' + $escaped + '"'
}

function New-CodexExecArgumentString {
  param(
    [Parameter(Mandatory=$true)][string]$WorkspaceDir,
    [bool]$AllowEdit = $true,
    [string]$LastMessageFile = '',
    [string]$Model = ''
  )
  $sandboxMode = if ($AllowEdit) { 'danger-full-access' } else { 'read-only' }
  $parts = @(
    'exec',
    '--skip-git-repo-check',
    '--color', 'never',
    '--sandbox', $sandboxMode,
    '-C', (Format-CodexProcessArgument $WorkspaceDir)
  )
  if (-not [string]::IsNullOrWhiteSpace($Model) -and $Model -match '^[A-Za-z0-9._/-]+$') {
    $parts += @('-m', (Format-CodexProcessArgument $Model))
  }
  if (-not [string]::IsNullOrWhiteSpace($LastMessageFile)) {
    $parts += @('-o', (Format-CodexProcessArgument $LastMessageFile))
  }
  $parts += '-'
  return ($parts -join ' ')
}

function New-CodexPrivateDirectory([string]$Path) {
  $acl = New-Object System.Security.AccessControl.DirectorySecurity
  $acl.SetAccessRuleProtection($true, $false)
  $inherit = [System.Security.AccessControl.InheritanceFlags]::ContainerInherit -bor [System.Security.AccessControl.InheritanceFlags]::ObjectInherit
  $user = [Security.Principal.WindowsIdentity]::GetCurrent().User
  $system = New-Object System.Security.Principal.SecurityIdentifier('S-1-5-18')
  foreach ($identity in @($user, $system)) {
    $rule = New-Object System.Security.AccessControl.FileSystemAccessRule(
      $identity,
      [System.Security.AccessControl.FileSystemRights]::FullControl,
      $inherit,
      [System.Security.AccessControl.PropagationFlags]::None,
      [System.Security.AccessControl.AccessControlType]::Allow
    )
    $acl.AddAccessRule($rule)
  }
  [void][IO.Directory]::CreateDirectory($Path, $acl)
}

function Escape-BatchLiteralValue([string]$Value) {
  if ($null -eq $Value) { return '' }
  if ($Value -match '[\r\n"\x00]') { throw 'codex-invalid-executable' }
  return $Value.Replace('%', '%%')
}

function Start-CodexInteractiveWindow {
  param(
    [Parameter(Mandatory=$true)][string]$WorkspaceDir,
    [string]$Model = ''
  )
  $info = Find-EmTroLyCodexCli
  if (-not $info.Available) { throw 'codex-cli-missing' }
  if (-not (Test-Path -LiteralPath $WorkspaceDir -PathType Container)) { throw 'codex-workspace-missing' }
  if ($info.Executable -match '[\r\n"\x00]') { throw 'codex-invalid-executable' }

  $cmdExe = Join-Path $env:SystemRoot 'System32\cmd.exe'
  $cliArgs = @('--no-alt-screen')
  if (-not [string]::IsNullOrWhiteSpace($Model) -and $Model -match '^[A-Za-z0-9._/-]+$') {
    $cliArgs += @('-m', (Format-CodexProcessArgument $Model))
  }
  $innerCmd = '"' + $info.Executable + '" ' + ($cliArgs -join ' ')
  $startInfo = New-Object System.Diagnostics.ProcessStartInfo
  $startInfo.FileName = $cmdExe
  $startInfo.Arguments = '/d /s /k ""' + $innerCmd + '""'
  $startInfo.WorkingDirectory = $WorkspaceDir
  $startInfo.UseShellExecute = $false
  $startInfo.CreateNoWindow = $false
  if (-not [string]::IsNullOrWhiteSpace($info.CodexHome)) {
    $startInfo.EnvironmentVariables['CODEX_HOME'] = $info.CodexHome
    if (Test-Path -LiteralPath (Join-Path $info.CodexHome 'auth.json') -PathType Leaf) {
      [void]$startInfo.EnvironmentVariables.Remove('OPENAI_API_KEY')
    }
  }
  foreach ($varName in @('ELECTRON_RUN_AS_NODE', 'VSCODE_IPC_HOOK_CLI', 'NODE_OPTIONS', 'VSCODE_DEV')) {
    [void]$startInfo.EnvironmentVariables.Remove($varName)
  }
  [void][Diagnostics.Process]::Start($startInfo)
}

function Get-EmTroLyFileSha256Shared {
  param([string]$FilePath = '')
  if ([string]::IsNullOrWhiteSpace($FilePath) -or -not (Test-Path -LiteralPath $FilePath -PathType Leaf)) { return '' }
  $sha = $null
  $fs = $null
  try {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $share = [System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete
    $fs = [System.IO.File]::Open($FilePath, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, $share)
    $hashBytes = $sha.ComputeHash($fs)
    return ([BitConverter]::ToString($hashBytes).Replace('-', '').ToLowerInvariant())
  } catch {
    return ''
  } finally {
    if ($fs) { try { $fs.Dispose() } catch { } }
    if ($sha) { try { $sha.Dispose() } catch { } }
  }
}

function Copy-EmTroLyFileIfChanged {
  param(
    [Parameter(Mandatory=$true)][string]$SourcePath,
    [Parameter(Mandatory=$true)][string]$DestinationPath
  )
  $srcInfo = New-Object System.IO.FileInfo($SourcePath)
  if (-not $srcInfo.Exists) { return }
  $destParent = Split-Path -Parent $DestinationPath
  if ($destParent) { [void][IO.Directory]::CreateDirectory($destParent) }

  $dstInfo = New-Object System.IO.FileInfo($DestinationPath)
  if ($dstInfo.Exists) {
    try {
      if ($srcInfo.Length -eq $dstInfo.Length) {
        if ($srcInfo.LastWriteTimeUtc.Ticks -eq $dstInfo.LastWriteTimeUtc.Ticks) { return }
        $srcHash = Get-EmTroLyFileSha256Shared -FilePath $SourcePath
        $dstHash = Get-EmTroLyFileSha256Shared -FilePath $DestinationPath
        if ($srcHash -and $srcHash -ceq $dstHash) { return }
      }
    } catch { }
  }

  for ($attempt = 1; $attempt -le 5; $attempt++) {
    try {
      [System.IO.File]::Copy($SourcePath, $DestinationPath, $true)
      return
    } catch {
      if ($attempt -ge 5) { throw }
      Start-Sleep -Milliseconds (120 * $attempt)
    }
  }
}

function Write-EmTroLyUtf8BomIfChanged {
  param(
    [Parameter(Mandatory=$true)][string]$SourcePath,
    [Parameter(Mandatory=$true)][string]$DestinationPath
  )
  if (-not (Test-Path -LiteralPath $SourcePath -PathType Leaf)) { return }
  $destParent = Split-Path -Parent $DestinationPath
  if ($destParent) { [void][IO.Directory]::CreateDirectory($destParent) }

  $utf8WithBom = New-Object System.Text.UTF8Encoding($true)
  $txt = [IO.File]::ReadAllText($SourcePath, [System.Text.Encoding]::UTF8)
  $preamble = $utf8WithBom.GetPreamble()
  $bodyBytes = $utf8WithBom.GetBytes($txt)
  $allBytes = New-Object byte[] ($preamble.Length + $bodyBytes.Length)
  [Array]::Copy($preamble, 0, $allBytes, 0, $preamble.Length)
  [Array]::Copy($bodyBytes, 0, $allBytes, $preamble.Length, $bodyBytes.Length)

  if (Test-Path -LiteralPath $DestinationPath -PathType Leaf) {
    try {
      if (([IO.FileInfo]$DestinationPath).Length -eq $allBytes.Length) {
        $sha = [System.Security.Cryptography.SHA256]::Create()
        try {
          $srcHash = [BitConverter]::ToString($sha.ComputeHash($allBytes)).Replace('-', '').ToLowerInvariant()
        } finally {
          $sha.Dispose()
        }
        $dstHash = Get-EmTroLyFileSha256Shared -FilePath $DestinationPath
        if ($srcHash -and $srcHash -ceq $dstHash) { return }
      }
    } catch { }
  }

  for ($attempt = 1; $attempt -le 5; $attempt++) {
    try {
      [IO.File]::WriteAllBytes($DestinationPath, $allBytes)
      return
    } catch {
      if ($attempt -ge 5) { throw }
      Start-Sleep -Milliseconds (120 * $attempt)
    }
  }
}

function Copy-EmTroLyDirectoryTreeIfChanged {
  param(
    [Parameter(Mandatory=$true)][string]$SourceDir,
    [Parameter(Mandatory=$true)][string]$DestinationDir
  )
  if (-not (Test-Path -LiteralPath $SourceDir -PathType Container)) { return }
  $destExisted = (Test-Path -LiteralPath $DestinationDir -PathType Container) -and (@(Get-ChildItem -LiteralPath $DestinationDir -Force -ErrorAction SilentlyContinue | Select-Object -First 1).Count -gt 0)
  [void][IO.Directory]::CreateDirectory($DestinationDir)
  $srcFull = [IO.Path]::GetFullPath($SourceDir).TrimEnd('\')
  $dstFull = [IO.Path]::GetFullPath($DestinationDir).TrimEnd('\')
  if (-not $destExisted) {
    $robocopyExe = if ($env:SystemRoot) { Join-Path $env:SystemRoot 'System32\robocopy.exe' } else { '' }
    if ($robocopyExe -and (Test-Path -LiteralPath $robocopyExe -PathType Leaf)) {
      $prevEa = $ErrorActionPreference
      $rc = 99
      try {
        $ErrorActionPreference = 'Continue'
        & $robocopyExe $srcFull $dstFull /E /XD __pycache__ .pytest_cache /XF *.pyc *.pyo /NFL /NDL /NJH /NJS /NP /R:2 /W:1 *> $null
        $rc = $LASTEXITCODE
        $global:LASTEXITCODE = 0
      } catch {
        $rc = 99
      } finally {
        $ErrorActionPreference = $prevEa
      }
      if ($rc -ge 0 -and $rc -lt 8) { return }
    }
    Copy-Item -Path (Join-Path $SourceDir '*') -Destination $DestinationDir -Recurse -Force -ErrorAction Stop
    return
  }
  foreach ($dirItem in @(Get-ChildItem -LiteralPath $srcFull -Directory -Recurse -Force -ErrorAction SilentlyContinue)) {
    $relDir = $dirItem.FullName.Substring($srcFull.Length).TrimStart('\')
    if ($relDir -and ($relDir -notmatch '(^|\\)(__pycache__|\.pytest_cache)(\\|$)')) {
      [void][IO.Directory]::CreateDirectory((Join-Path $DestinationDir $relDir))
    }
  }
  foreach ($fileItem in @(Get-ChildItem -LiteralPath $srcFull -File -Recurse -Force -ErrorAction SilentlyContinue)) {
    if ($fileItem.Extension -in @('.pyc', '.pyo')) { continue }
    $relFile = $fileItem.FullName.Substring($srcFull.Length).TrimStart('\')
    if ($relFile -and ($relFile -notmatch '(^|\\)(__pycache__|\.pytest_cache)\\')) {
      Copy-EmTroLyFileIfChanged -SourcePath $fileItem.FullName -DestinationPath (Join-Path $DestinationDir $relFile)
    }
  }
}

function Sync-EmTroLyUiPayload {
  param(
    [Parameter(Mandatory=$true)][string]$PayloadRoot,
    [string]$UiDir = '',
    [switch]$Force
  )
  if ([string]::IsNullOrWhiteSpace($PayloadRoot) -or -not (Test-Path -LiteralPath $PayloadRoot -PathType Container)) { return }
  $emUiDir = if (-not [string]::IsNullOrWhiteSpace($UiDir)) { $UiDir } elseif ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'EmTroLyUI' } else { '' }
  if ([string]::IsNullOrWhiteSpace($emUiDir)) { return }
  $emWinDir = Join-Path $emUiDir 'windows-installer'

  $srcNorm = try { [IO.Path]::GetFullPath($PayloadRoot).TrimEnd('\') } catch { $PayloadRoot.TrimEnd('\') }
  $dstNorm = try { [IO.Path]::GetFullPath($emUiDir).TrimEnd('\') } catch { $emUiDir.TrimEnd('\') }
  if ($srcNorm -ieq $dstNorm) { return }

  if (-not $script:emTroLySyncedUiPayloads) {
    $script:emTroLySyncedUiPayloads = @{}
  }
  $syncCacheKey = ($srcNorm.ToLowerInvariant() + '=>' + $dstNorm.ToLowerInvariant())
  if (-not $Force -and $script:emTroLySyncedUiPayloads.ContainsKey($syncCacheKey) -and (Test-Path -LiteralPath (Join-Path $emWinDir 'wizard.ps1') -PathType Leaf)) {
    return
  }

  [void][IO.Directory]::CreateDirectory($emWinDir)

  foreach ($name in @(
    'wizard.ps1', 'wizard-helpers.ps1', 'codex-cli.ps1', 'auto-heal-codex.ps1',
    'manage-instance.ps1', 'validation.ps1', 'repair-antigravity-shortcut.ps1',
    'install-antigravity-codex.ps1', 'run-native-install.ps1', 'verify-openclaw-command.ps1'
  )) {
    Write-EmTroLyUtf8BomIfChanged -SourcePath (Join-Path $PayloadRoot ('windows-installer\' + $name)) -DestinationPath (Join-Path $emWinDir $name)
  }
  foreach ($assetName in @('zalo-qr-session.mjs', 'alt.ico', 'launch-wizard.vbs')) {
    Copy-EmTroLyFileIfChanged -SourcePath (Join-Path $PayloadRoot ('windows-installer\' + $assetName)) -DestinationPath (Join-Path $emWinDir $assetName)
  }
  Copy-EmTroLyDirectoryTreeIfChanged -SourceDir (Join-Path $PayloadRoot 'windows-installer\activation-probe') -DestinationDir (Join-Path $emWinDir 'activation-probe')
  foreach ($rf in @('alt.png', 'MANIFEST.txt', 'configure.py', 'EmTroLyHost.exe')) {
    Copy-EmTroLyFileIfChanged -SourcePath (Join-Path $PayloadRoot $rf) -DestinationPath (Join-Path $emUiDir $rf)
  }
  Write-EmTroLyUtf8BomIfChanged -SourcePath (Join-Path $PayloadRoot 'install-native-windows.ps1') -DestinationPath (Join-Path $emUiDir 'install-native-windows.ps1')
  foreach ($subDir in @('native', 'modules', 'profiles', 'zalo')) {
    Copy-EmTroLyDirectoryTreeIfChanged -SourceDir (Join-Path $PayloadRoot $subDir) -DestinationDir (Join-Path $emUiDir $subDir)
  }
  $script:emTroLySyncedUiPayloads[$syncCacheKey] = $true
}

function Register-EmTroLyCodexCli {
  param([string]$PayloadRoot = '')
  $info = Find-EmTroLyCodexCli
  if (-not $info.Available -or $info.Source -notin @('emtroly', 'extension') -or [string]::IsNullOrWhiteSpace($info.Executable)) {
    return [pscustomobject]@{ Registered = $false; Command = ''; Path = '' }
  }
  if (-not $env:LOCALAPPDATA) {
    return [pscustomobject]@{ Registered = $false; Command = ''; Path = '' }
  }
  $escapedExe = Escape-BatchLiteralValue $info.Executable
  $escapedHome = if ($info.CodexHome) { Escape-BatchLiteralValue $info.CodexHome } else { '' }

  $binDir = Join-Path $env:LOCALAPPDATA 'OpenClaw\bin'
  [void][IO.Directory]::CreateDirectory($binDir)

  $shimLines = @(
    '@echo off',
    '"%SystemRoot%\System32\chcp.com" 65001 >nul',
    'setlocal DisableDelayedExpansion',
    'set "OPENAI_API_KEY="',
    'set "ELECTRON_RUN_AS_NODE="',
    'set "VSCODE_IPC_HOOK_CLI="',
    'set "NODE_OPTIONS="',
    'set "VSCODE_DEV="'
  )
  if (-not [string]::IsNullOrWhiteSpace($escapedHome)) {
    $shimLines += ('set "CODEX_HOME=' + $escapedHome + '"')
  }
  $shimLines += ('"' + $escapedExe + '" %*')
  $shimLines += 'exit /b %errorlevel%'
  $shimBody = ($shimLines -join "`r`n") + "`r`n"
  $asciiEnc = [System.Text.Encoding]::ASCII
  $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
  $shimEnc = if ($shimBody -match '[^\u0000-\u007F]') { $utf8NoBom } else { $asciiEnc }

  $aliasPath = Join-Path $binDir 'codex-emtroly.cmd'
  [IO.File]::WriteAllText($aliasPath, $shimBody, $shimEnc)

  $defaultShim = Join-Path $binDir 'codex.cmd'
  $hasExternalConflict = $false
  $existingCmds = @(Get-Command codex, codex.exe, codex.cmd -CommandType Application -ErrorAction SilentlyContinue)
  foreach ($cmd in $existingCmds) {
    if ($cmd.Source -and ($cmd.Source.TrimEnd('\') -ine $defaultShim.TrimEnd('\'))) {
      $cmdDir = Split-Path -Parent $cmd.Source
      if ($cmdDir.TrimEnd('\') -ine $binDir.TrimEnd('\')) {
        $hasExternalConflict = $true
        break
      }
    }
  }
  $selectedCommand = 'codex-emtroly'
  $selectedPath = $aliasPath
  if (-not $hasExternalConflict) {
    [IO.File]::WriteAllText($defaultShim, $shimBody, $shimEnc)
    $selectedCommand = 'codex'
    $selectedPath = $defaultShim
  }

  if (-not [string]::IsNullOrWhiteSpace($PayloadRoot)) {
    try {
      $emUiDir = Join-Path $env:LOCALAPPDATA 'EmTroLyUI'
      $emWinDir = Join-Path $emUiDir 'windows-installer'
      Sync-EmTroLyUiPayload -PayloadRoot $PayloadRoot -UiDir $emUiDir
      $nativeHost = Join-Path $emUiDir 'EmTroLyHost.exe'
      $uiLauncher = Join-Path $binDir 'emtroly-ui.cmd'
      $uiWizard = Join-Path $emWinDir 'wizard.ps1'
      $uiVbs = Join-Path $emUiDir 'launch-emtroly-codex-ui.vbs'
      if ((Test-Path -LiteralPath $uiWizard -PathType Leaf) -and $uiWizard -notmatch '[\r\n"\x00]' -and $uiVbs -notmatch '[\r\n"\x00]') {
        $psExePath = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $codexVbsBody = @"
Option Explicit
Dim shell, command
Set shell = CreateObject("WScript.Shell")
shell.CurrentDirectory = "$($emUiDir.Replace('"','""'))"
command = Chr(34) & "$($psExePath.Replace('"','""'))" & Chr(34) & " -STA -NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File " & Chr(34) & "$($uiWizard.Replace('"','""'))" & Chr(34) & " -PayloadRoot " & Chr(34) & "$($emUiDir.Replace('"','""'))" & Chr(34) & " -CodexMode"
shell.Run command, 0, False
Set shell = Nothing
"@
        [IO.File]::WriteAllText($uiVbs, $codexVbsBody, [System.Text.Encoding]::Unicode)
        $escapedUiVbs = Escape-BatchLiteralValue $uiVbs
        if ($nativeHost -and (Test-Path -LiteralPath $nativeHost -PathType Leaf)) {
          $escapedHost = Escape-BatchLiteralValue $nativeHost
          $uiBody = "@echo off`r`n`"%SystemRoot%\System32\chcp.com`" 65001 >nul`r`nsetlocal DisableDelayedExpansion`r`nstart `"`" `"$escapedHost`" -CodexMode`r`n"
        } else {
          $uiBody = "@echo off`r`n`"%SystemRoot%\System32\chcp.com`" 65001 >nul`r`nsetlocal DisableDelayedExpansion`r`n`"%SystemRoot%\System32\wscript.exe`" //B //Nologo `"$escapedUiVbs`"`r`n"
        }
        $uiEnc = if ($uiBody -match '[^\u0000-\u007F]') { $utf8NoBom } else { $asciiEnc }
        [IO.File]::WriteAllText($uiLauncher, $uiBody, $uiEnc)
      }
    } catch { }
  }

  $codexCliMeta = @{
    command = $selectedCommand
    alias = 'codex-emtroly'
    path = $selectedPath
    default = (-not $hasExternalConflict)
  } | ConvertTo-Json
  [IO.File]::WriteAllText((Join-Path (Join-Path $env:LOCALAPPDATA 'EmTroLy') 'codex-cli.json'), $codexCliMeta, $utf8NoBom)

  return [pscustomobject]@{
    Registered = $true
    Command = $selectedCommand
    Path = $selectedPath
  }
}

function Invoke-CodexWorker {
  param(
    [Parameter(Mandatory=$true)][string]$RequestPath,
    [Parameter(Mandatory=$true)][string]$LogPath
  )
  $ErrorActionPreference = 'Stop'
  $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
  $tempCodexHome = $null
  $lastMessageFile = "$LogPath.last"
  $pidFile = "$LogPath.pid"
  $secretKey = ''

  function Append-WorkerLine([string]$Line) {
    $safe = Protect-CodexOutputText -Text $Line -SecretKey $secretKey
    [IO.File]::AppendAllText($LogPath, ($safe + [Environment]::NewLine), $utf8NoBom)
  }

  try {
    $request = $null
    try {
      $request = [IO.File]::ReadAllText($RequestPath, [Text.Encoding]::UTF8) | ConvertFrom-Json
    } finally {
      Remove-Item -LiteralPath $RequestPath -Force -ErrorAction SilentlyContinue
    }

    $executable = [string]$request.executable
    $workspace = [string]$request.workspace
    $prompt = [string]$request.prompt
    $allowEdit = [bool]$request.allow_edit
    $codexHome = [string]$request.codex_home
    $model = [string]$request.model
    $baseUrl = ([string]$request.base_url).Trim().TrimEnd('/')
    $secretKey = [string]$request.api_key

    if ([string]::IsNullOrWhiteSpace($executable) -or -not (Test-Path -LiteralPath $executable -PathType Leaf)) {
      Append-WorkerLine 'Không tìm thấy tệp thực thi Codex CLI trên máy.'
      exit 2
    }
    if ([string]::IsNullOrWhiteSpace($workspace) -or -not (Test-Path -LiteralPath $workspace -PathType Container)) {
      Append-WorkerLine 'Thư mục cần chỉnh sửa không tồn tại. Vui lòng chọn lại thư mục hợp lệ.'
      exit 2
    }
    if ([string]::IsNullOrWhiteSpace($prompt)) {
      Append-WorkerLine 'Chưa có nội dung yêu cầu cho Codex CLI.'
      exit 2
    }

    if (-not [string]::IsNullOrWhiteSpace($codexHome)) {
      Repair-EmTroLyCodexConfigFile -CodexHome $codexHome -PreferredModel $model
    }

    if ([string]::IsNullOrWhiteSpace($codexHome) -and -not [string]::IsNullOrWhiteSpace($secretKey)) {
      $tempCodexHome = Join-Path (Split-Path -Parent $LogPath) ('codex-home-' + [guid]::NewGuid().ToString('N'))
      New-CodexPrivateDirectory $tempCodexHome
      $selectedModel = if (-not [string]::IsNullOrWhiteSpace($model) -and $model -match '^[A-Za-z0-9._-]+$') { $model } else { 'gpt-6.2-sol' }
      $selectedUrl = if ($baseUrl -match '^https://') { $baseUrl } else { 'https://codex.anhlaptrinh.vn/v1' }
      $cfg = @"
model_provider = "router"
model = "$selectedModel"
model_context_window = 272000
model_auto_compact_token_limit = 180000
tool_output_token_limit = 10000
project_doc_max_bytes = 65536
cli_auth_credentials_store = "file"

[model_providers.router]
name = "router"
base_url = "$selectedUrl"
wire_api = "responses"
requires_openai_auth = true
"@
      [IO.File]::WriteAllText((Join-Path $tempCodexHome 'config.toml'), $cfg, $utf8NoBom)
      $authJson = @{ OPENAI_API_KEY = $secretKey } | ConvertTo-Json -Compress
      [IO.File]::WriteAllText((Join-Path $tempCodexHome 'auth.json'), $authJson, $utf8NoBom)
      $codexHome = $tempCodexHome
    }

    $modeLabel = if ($allowEdit) { 'Cho phép tự động đọc & chỉnh sửa tệp' } else { 'Chỉ kiểm tra & trả lời (read-only)' }
    Append-WorkerLine "Đang gửi yêu cầu tới Codex CLI..."
    Append-WorkerLine "Thư mục: $workspace"
    Append-WorkerLine "Chế độ : $modeLabel"
    Append-WorkerLine "------------------------------------------------------------"

    $argString = New-CodexExecArgumentString -WorkspaceDir $workspace -AllowEdit $allowEdit -LastMessageFile $lastMessageFile -Model $model
    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    if ($executable -match '\.(cmd|bat)$') {
      $cmdExe = Join-Path $env:SystemRoot 'System32\cmd.exe'
      $startInfo.FileName = $cmdExe
      $startInfo.Arguments = '/d /s /c ""' + $executable + '" ' + $argString + '"'
    } else {
      $startInfo.FileName = $executable
      $startInfo.Arguments = $argString
    }
    $startInfo.WorkingDirectory = $workspace
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardInput = $true
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true
    $startInfo.StandardOutputEncoding = [Text.Encoding]::UTF8
    $startInfo.StandardErrorEncoding = [Text.Encoding]::UTF8

    $startInfo.EnvironmentVariables['NO_COLOR'] = '1'
    $startInfo.EnvironmentVariables['PYTHONUTF8'] = '1'
    foreach ($varName in @('ELECTRON_RUN_AS_NODE', 'VSCODE_IPC_HOOK_CLI', 'NODE_OPTIONS', 'VSCODE_DEV')) {
      [void]$startInfo.EnvironmentVariables.Remove($varName)
    }
    if (-not [string]::IsNullOrWhiteSpace($codexHome)) {
      $startInfo.EnvironmentVariables['CODEX_HOME'] = $codexHome
      if (Test-Path -LiteralPath (Join-Path $codexHome 'auth.json') -PathType Leaf) {
        [void]$startInfo.EnvironmentVariables.Remove('OPENAI_API_KEY')
      }
    }

    [Console]::InputEncoding = $utf8NoBom
    [Console]::OutputEncoding = $utf8NoBom
    $proc = New-Object System.Diagnostics.Process
    $proc.StartInfo = $startInfo
    [void]$proc.Start()
    [IO.File]::WriteAllText($pidFile, [string]$proc.Id, [Text.Encoding]::ASCII)

    $stderrSeenLines = New-Object 'System.Collections.Generic.HashSet[string]'
    $outTask = $proc.StandardOutput.ReadLineAsync()
    $errTask = $proc.StandardError.ReadLineAsync()
    try {
      $proc.StandardInput.WriteLine($prompt)
      $proc.StandardInput.Flush()
    } catch { } finally {
      try { $proc.StandardInput.Close() } catch { }
    }
    while ($null -ne $outTask -or $null -ne $errTask) {
      $activeTasks = @()
      if ($null -ne $outTask) { $activeTasks += $outTask }
      if ($null -ne $errTask) { $activeTasks += $errTask }
      $completedIndex = [System.Threading.Tasks.Task]::WaitAny($activeTasks, 250)
      if ($completedIndex -lt 0) { continue }
      $finished = $activeTasks[$completedIndex]
      if ($finished -eq $outTask) {
        $line = $outTask.GetAwaiter().GetResult()
        if ($null -eq $line) {
          $outTask = $null
        } else {
          $cleanOut = Remove-AnsiEscapeCodes $line
          if (-not (Test-ShouldSkipCodexNoiseLine $cleanOut)) {
            $trimmedOut = $cleanOut.Trim()
            if ([string]::IsNullOrEmpty($trimmedOut) -or -not $stderrSeenLines.Contains($trimmedOut)) {
              Append-WorkerLine $line
            }
          }
          $outTask = $proc.StandardOutput.ReadLineAsync()
        }
      } elseif ($finished -eq $errTask) {
        $line = $errTask.GetAwaiter().GetResult()
        if ($null -eq $line) {
          $errTask = $null
        } else {
          $cleanErr = Remove-AnsiEscapeCodes $line
          if (-not (Test-ShouldSkipCodexNoiseLine $cleanErr)) {
            $trimmedErr = $cleanErr.Trim()
            if (-not [string]::IsNullOrEmpty($trimmedErr)) {
              [void]$stderrSeenLines.Add($trimmedErr)
            }
            Append-WorkerLine $line
          }
          $errTask = $proc.StandardError.ReadLineAsync()
        }
      }
    }

    $proc.WaitForExit()
    $exitCode = $proc.ExitCode
    $proc.Dispose()

    if (Test-Path -LiteralPath $lastMessageFile -PathType Leaf) {
      $finalText = ([IO.File]::ReadAllText($lastMessageFile, [Text.Encoding]::UTF8)).Trim()
      if (-not [string]::IsNullOrWhiteSpace($finalText)) {
        $existingLog = if (Test-Path -LiteralPath $LogPath -PathType Leaf) { [IO.File]::ReadAllText($LogPath, [Text.Encoding]::UTF8) } else { '' }
        if (-not $existingLog.Contains($finalText)) {
          Append-WorkerLine ''
          Append-WorkerLine '--- Kết quả từ Codex ---'
          Append-WorkerLine $finalText
        }
      }
    }

    Append-WorkerLine '------------------------------------------------------------'
    if ($exitCode -eq 0) {
      Append-WorkerLine 'Hoàn tất yêu cầu Codex CLI thành công.'
    } else {
      Append-WorkerLine "Codex CLI kết thúc với mã trạng thái $exitCode. Hãy kiểm tra khóa API, kết nối mạng hoặc nội dung yêu cầu."
    }
    exit $exitCode
  } catch {
    Append-WorkerLine ('Không thể chạy Codex CLI: ' + $_.Exception.Message)
    exit 1
  } finally {
    Remove-Item -LiteralPath $RequestPath -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $lastMessageFile -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
    if ($tempCodexHome -and (Test-Path -LiteralPath $tempCodexHome)) {
      Remove-Item -LiteralPath $tempCodexHome -Recurse -Force -ErrorAction SilentlyContinue
    }
    $secretKey = ''
  }
}

if ($RunWorker) {
  Invoke-CodexWorker -RequestPath $RequestFile -LogPath $OutputFile
}
