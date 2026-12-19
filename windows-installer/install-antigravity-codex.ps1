[CmdletBinding()]
param(
  [Parameter(Mandatory=$true)][psobject]$Settings,
  [Parameter(Mandatory=$true)][string]$StatusFile,
  [switch]$CheckOnly,
  [ValidateSet('all', 'ide-only', 'extension-only', 'cli-runtime-only')][string]$ComponentMode = 'all',
  [switch]$AllowUpdateExisting
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$ideVersion = '2.10.0'
$ideUrl = 'https://edgedl.me.gvt1.com/edgedl/release2/j0qc3/antigravity/stable/2.10.0-5643617398816768/windows-x64/Antigravity%20IDE.exe'
$ideHash = '9e15b8febad544327855a006c91245f95355a3187028a7e3d7982489e5a41e3d'
$extensionVersion = '26.51215.41732'
$extensionUrl = 'https://open-vsx.org/api/openai/chatgpt/win32-x64/26.51215.41732/file/openai.chatgpt-26.51215.41732@win32-x64.vsix'
$extensionHash = 'f1f0e623f92a3af7486959d50e6f9e93b753209fc78f8e9dfcb022f3dc770473'
$prebuiltExtensionUrl = "https://github.com/workanhlaptrinh123/installer_emtroly/releases/latest/download/codex-extension-$extensionVersion-win32-x64.vsix"
$minIdeProductVersion = '1.107.0'

$userProfileRoot = if ($env:EMTROLY_TEST_USERPROFILE) { $env:EMTROLY_TEST_USERPROFILE } elseif ($env:USERPROFILE) { $env:USERPROFILE } else { [Environment]::GetFolderPath('UserProfile') }
$appDataRoaming = if ($env:EMTROLY_TEST_APPDATA) { $env:EMTROLY_TEST_APPDATA } elseif ($env:APPDATA) { $env:APPDATA } else { Join-Path $userProfileRoot 'AppData\Roaming' }
$base = Join-Path $env:LOCALAPPDATA 'EmTroLy'
$codexHome = Join-Path $base 'Codex'
$userCodexHome = Join-Path $userProfileRoot '.codex'
$jobId = [string]$Settings.job_id
if ($jobId -cnotmatch '^[a-f0-9]{32}$') { throw 'invalid-editor-job' }
$receipt = Join-Path $base 'installer-job.txt'

# Standard OS installation path (identical to manual user installation — NOT isolated inside EmTroLy)
$appDir = Join-Path $env:LOCALAPPDATA 'Programs\Antigravity IDE'
$editor = Join-Path $appDir 'Antigravity IDE.exe'
$editorCli = Join-Path $appDir 'bin\antigravity-ide.cmd'
$extensions = Join-Path $userProfileRoot '.antigravity-ide\extensions'

$desktopDir = ([Environment]::GetFolderPath('Desktop'))
$shortcutPath = Join-Path $desktopDir 'Antigravity IDE.lnk'
$legacyIsolatedShortcutPath = Join-Path $desktopDir 'EmTroLy - Antigravity.lnk'
$programsFolder = if ($env:EMTROLY_TEST_PROGRAMS_DIR) { $env:EMTROLY_TEST_PROGRAMS_DIR } else { [Environment]::GetFolderPath('Programs') }
$startMenuShortcutPath = if ($programsFolder) { Join-Path $programsFolder 'Antigravity IDE.lnk' } else { '' }
$legacyStartMenuShortcutPath = if ($programsFolder) { Join-Path $programsFolder 'EmTroLy - Antigravity.lnk' } else { '' }
$downloadDir = Join-Path $env:TEMP ('emtroly-editor-' + [guid]::NewGuid().ToString('N'))
$activationProbe = Join-Path $PSScriptRoot 'activation-probe'
$activationTest = Join-Path $activationProbe 'test.js'

function Write-EditorStatus([string]$Text) {
  if ([string]::IsNullOrWhiteSpace($StatusFile)) { return }
  $bytes = [System.Text.Encoding]::UTF8.GetBytes([string]$Text)
  for ($attempt = 1; $attempt -le 12; $attempt++) {
    $fs = $null
    try {
      $share = [System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete
      $fs = New-Object System.IO.FileStream($StatusFile, [System.IO.FileMode]::OpenOrCreate, [System.IO.FileAccess]::Write, $share)
      $fs.SetLength(0)
      if ($bytes.Length -gt 0) { $fs.Write($bytes, 0, $bytes.Length) }
      $fs.Flush()
      return
    } catch {
      if ($attempt -lt 12) { Start-Sleep -Milliseconds 25 }
    } finally {
      if ($null -ne $fs) { try { $fs.Dispose() } catch { } }
    }
  }
}

function Set-PrivateDirectoryAcl([string]$Path) {
  $acl = New-Object Security.AccessControl.DirectorySecurity
  $acl.SetAccessRuleProtection($true, $false)
  $inherit = [Security.AccessControl.InheritanceFlags]::ContainerInherit -bor [Security.AccessControl.InheritanceFlags]::ObjectInherit
  $user = [Security.Principal.WindowsIdentity]::GetCurrent().User
  $system = New-Object Security.Principal.SecurityIdentifier('S-1-5-18')
  foreach ($identity in @($user, $system)) {
    $rule = New-Object Security.AccessControl.FileSystemAccessRule($identity, [Security.AccessControl.FileSystemRights]::FullControl, $inherit, [Security.AccessControl.PropagationFlags]::None, [Security.AccessControl.AccessControlType]::Allow)
    $acl.AddAccessRule($rule)
  }
  if (Test-Path -LiteralPath $Path -PathType Container) {
    [IO.Directory]::SetAccessControl($Path, $acl)
  } else {
    [void][IO.Directory]::CreateDirectory($Path, $acl)
  }
}

function New-PrivateDirectory([string]$Path) {
  if (Test-Path -LiteralPath $Path) { throw 'editor-data-exists' }
  Set-PrivateDirectoryAcl $Path
}

function Get-VerifiedDownload([string]$Url, [string]$Path, [string]$Hash, [string]$Algorithm = 'SHA256') {
  $hashAlgo = if ($Algorithm -ieq 'SHA512') { 'SHA512' } else { 'SHA256' }
  $maxAttempts = if ($env:EMTROLY_DOWNLOAD_RETRIES -match '^[1-5]$') { [int]$env:EMTROLY_DOWNLOAD_RETRIES } else { 3 }
  $legacyTransport = { Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $Path -TimeoutSec 900 }
  $iwrCmd = Get-Command Invoke-WebRequest -ErrorAction SilentlyContinue
  $useLegacy = ($legacyTransport.ToString() -notmatch 'Invoke-WebRequest') -or
    ($iwrCmd -and $iwrCmd.CommandType -eq 'Function') -or
    ($Url -notmatch '^https?://')
  if (-not $useLegacy) {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    [Net.ServicePointManager]::DefaultConnectionLimit = 16
    [Net.ServicePointManager]::Expect100Continue = $false
  }
  $label = if ($Url -match 'cli_windows_x64') { 'Antigravity runtime CLI' } elseif ($Url -match '\.vsix($|\?)') { 'Codex Extension' } else { 'Antigravity IDE' }
  $knownTotalBytes = if ($Url -match 'cli_windows_x64') { 246000000L } elseif ($Url -match '\.vsix($|\?)') { 474000000L } else { 199795056L }
  $partPath = "$Path.part"
  if (Test-Path -LiteralPath $Path -PathType Leaf) { Remove-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue }
  if (Test-Path -LiteralPath $partPath -PathType Leaf) { Remove-Item -LiteralPath $partPath -Force -ErrorAction SilentlyContinue }

  $downloaded = $false
  for ($attempt = 1; $attempt -le $maxAttempts; $attempt++) {
    $resp = $null
    $inStream = $null
    $outStream = $null
    try {
      if ($useLegacy) {
        if (Test-Path -LiteralPath $Path -PathType Leaf) { Remove-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue }
        & $legacyTransport
      } else {
        $resumePos = if (Test-Path -LiteralPath $partPath -PathType Leaf) { (Get-Item -LiteralPath $partPath).Length } else { 0L }
        if ($resumePos -gt 0 -and ((Get-FileHash -LiteralPath $partPath -Algorithm $hashAlgo).Hash -ieq $Hash)) {
          Move-Item -LiteralPath $partPath -Destination $Path -Force
          $downloaded = $true
          break
        }
        $req = [System.Net.HttpWebRequest]::Create([uri]$Url)
        $req.UserAgent = 'AnhLapTrinh-EmTroLy-Installer/1.0'
        $req.AllowAutoRedirect = $true
        $req.MaximumAutomaticRedirections = 10
        $req.Timeout = 30000
        $req.ReadWriteTimeout = 60000
        if ($resumePos -gt 0) { $req.AddRange([long]$resumePos) }
        $resp = $req.GetResponse()
        $isPartial = ([int]$resp.StatusCode -eq 206)
        $respLen = [long]$resp.ContentLength
        if ($isPartial) {
          if ($respLen -gt 0) { $knownTotalBytes = $resumePos + $respLen }
          $fileMode = [System.IO.FileMode]::Append
          $readTotal = $resumePos
        } else {
          if ($respLen -gt 0) { $knownTotalBytes = $respLen }
          $fileMode = [System.IO.FileMode]::Create
          $readTotal = 0L
        }
        $inStream = $resp.GetResponseStream()
        $outStream = New-Object System.IO.FileStream($partPath, $fileMode, [System.IO.FileAccess]::Write, [System.IO.FileShare]::Read, 262144)
        $buf = New-Object byte[] 262144
        $sessionRead = 0L
        $sw = [Diagnostics.Stopwatch]::StartNew()
        $lastTick = -2000L
        while (($n = $inStream.Read($buf, 0, $buf.Length)) -gt 0) {
          $outStream.Write($buf, 0, $n)
          $readTotal += $n
          $sessionRead += $n
          if (($sw.ElapsedMilliseconds - $lastTick) -ge 450) {
            $lastTick = $sw.ElapsedMilliseconds
            if ((Get-Command Write-EditorStatus -ErrorAction SilentlyContinue) -and $StatusFile) {
              $mbCur = [Math]::Round($readTotal / 1MB, 1)
              $spd = [Math]::Round(($sessionRead / 1MB) / [Math]::Max(0.1, $sw.Elapsed.TotalSeconds), 1)
              if ($knownTotalBytes -gt 0) {
                $pct = [Math]::Min(99, [int][Math]::Floor(($readTotal * 100.0) / $knownTotalBytes))
                $mbMax = [Math]::Round($knownTotalBytes / 1MB, 0)
                try { Write-EditorStatus "Đang tải $label... $pct% ($mbCur / $mbMax MB · $spd MB/s)" } catch { }
              } else {
                try { Write-EditorStatus "Đang tải $label... ($mbCur MB · $spd MB/s)" } catch { }
              }
            }
          }
        }
        $outStream.Flush()
        $outStream.Dispose(); $outStream = $null
        $inStream.Dispose(); $inStream = $null
        $resp.Close(); $resp = $null
        if ((Get-FileHash -LiteralPath $partPath -Algorithm $hashAlgo).Hash -ieq $Hash) {
          Move-Item -LiteralPath $partPath -Destination $Path -Force
        } else {
          Remove-Item -LiteralPath $partPath -Force -ErrorAction SilentlyContinue
          throw 'editor-download-partial-checksum'
        }
      }
      $downloaded = $true
      break
    } catch {
      if ($outStream) { try { $outStream.Flush() } catch { }; try { $outStream.Dispose() } catch { } }
      if ($inStream) { try { $inStream.Dispose() } catch { } }
      if ($resp) { try { $resp.Close() } catch { } }

      if (-not $useLegacy) {
        $nodeHelper = $null
        $cmdN = @(Get-Command node.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1)
        if ($cmdN.Count -gt 0 -and $cmdN[0].Source) { $nodeHelper = $cmdN[0].Source }
        elseif ($env:LOCALAPPDATA) {
          $depNs = @(Get-ChildItem (Join-Path $env:LOCALAPPDATA 'MemberInstaller\dependencies\node-*\node.exe') -ErrorAction SilentlyContinue | Select-Object -First 1)
          if ($depNs.Count -gt 0) { $nodeHelper = $depNs[0].FullName }
        }
        if (-not $nodeHelper -and $env:ProgramFiles) {
          $pfNode = Join-Path $env:ProgramFiles 'nodejs\node.exe'
          if (Test-Path -LiteralPath $pfNode -PathType Leaf) { $nodeHelper = $pfNode }
        }
        if ($nodeHelper) {
          try {
            $nodeDlScript = @'
const fs=require('fs'),https=require('https'),http=require('http'),crypto=require('crypto');
const [,,url0,part,hash,stFile,lbl,totStr,algName]=process.argv;
let knownTotal=Number(totStr)||0;
function wStat(m){if(!stFile)return;try{fs.writeFileSync(stFile,m,'utf8');}catch{}}
function dlChunk(u,pos,hops,stag){
  if(hops>120||stag>=8)return Promise.reject(new Error('node-hops-exhausted'));
  return new Promise((res,rej)=>{
    const lib=u.startsWith('https:')?https:http;
    const opts=u.startsWith('https:')?{headers:{'User-Agent':'AnhLapTrinh-EmTroLy-Installer/1.0',Range:'bytes='+pos+'-'},ciphers:'TLS_CHACHA20_POLY1305_SHA256:ECDHE-RSA-CHACHA20-POLY1305:ECDHE-ECDSA-CHACHA20-POLY1305:DEFAULT',minVersion:'TLSv1.2',maxVersion:'TLSv1.2',timeout:30000}:{headers:{'User-Agent':'AnhLapTrinh-EmTroLy-Installer/1.0',Range:'bytes='+pos+'-'},timeout:30000};
    const req=lib.get(u,opts,(r)=>{
      if([301,302,303,307,308].includes(r.statusCode)&&r.headers.location){
        r.resume();
        const nxt=new URL(r.headers.location,u).toString();
        return dlChunk(nxt,pos,hops,stag).then(res,rej);
      }
      if(r.statusCode!==200&&r.statusCode!==206){r.resume();return rej(new Error('http-'+r.statusCode));}
      const cl=Number(r.headers['content-length']||0);
      if(r.statusCode===206&&cl>0)knownTotal=pos+cl;
      else if(r.statusCode===200&&cl>0){knownTotal=cl;pos=0;}
      const mode=r.statusCode===206?'a':'w';
      const out=fs.createWriteStream(part,{flags:mode});
      let cur=pos,lastT=Date.now(),startedAt=Date.now(),got=0;
      r.on('data',(c)=>{
        out.write(c);cur+=c.length;got+=c.length;
        const now=Date.now();
        if(now-lastT>=450){
          lastT=now;
          const mb=(cur/1048576).toFixed(1),mx=(knownTotal/1048576).toFixed(0);
          const pct=knownTotal>0?Math.min(99,Math.floor(cur*100/knownTotal)):0;
          const spd=((got/1048576)/Math.max(0.1,(now-startedAt)/1000)).toFixed(1);
          wStat('Đang tải '+lbl+'... '+pct+'% ('+mb+' / '+mx+' MB · '+spd+' MB/s)');
        }
      });
      r.on('end',()=>{out.end(()=>res({done:true,got}));});
      r.on('error',()=>{out.end(()=>res({done:false,got}));});
    });
    req.setTimeout(30000,()=>{req.destroy(new Error('timeout'));});
    req.on('error',()=>{let sz=0;try{sz=fs.statSync(part).size;}catch{};res({done:false,got:Math.max(0,sz-pos)});});
  }).then((st)=>{
    const sz=fs.existsSync(part)?fs.statSync(part).size:0;
    if(st.done||(knownTotal>0&&sz>=knownTotal)){
      const hObj=crypto.createHash((algName||'sha256').toLowerCase()),fBuf=Buffer.allocUnsafe(262144),fd=fs.openSync(part,'r');
      let bytesR=0;while((bytesR=fs.readSync(fd,fBuf,0,fBuf.length,null))>0){hObj.update(fBuf.subarray(0,bytesR));}
      fs.closeSync(fd);
      const h=hObj.digest('hex');
      if(h.toLowerCase()===hash.toLowerCase())return 'OK';
      if(st.done){try{fs.unlinkSync(part);}catch{};return dlChunk(url0,0,hops+1,stag+1);}
    }
    const nxtStag=sz>pos?0:stag+1;
    return new Promise((r2)=>setTimeout(r2,150)).then(()=>dlChunk(url0,sz,hops+1,nxtStag));
  });
}
const startPos=fs.existsSync(part)?fs.statSync(part).size:0;
dlChunk(url0,startPos,1,0).then((ok)=>{if(ok==='OK')process.exit(0);process.exit(1);}).catch(()=>process.exit(1));
'@
            $nodeJsFile = $partPath + '.dl.js'
            [IO.File]::WriteAllText($nodeJsFile, $nodeDlScript, (New-Object System.Text.UTF8Encoding($false)))
            $prevIa32 = $env:OPENSSL_ia32cap
            $prevNOpts = $env:NODE_OPTIONS
            $prevEaN = $ErrorActionPreference
            try {
              $env:OPENSSL_ia32cap = '~0x200000200000000'
              $env:NODE_OPTIONS = '--tls-max-v1.2'
              $ErrorActionPreference = 'Continue'
              & $nodeHelper $nodeJsFile $Url $partPath $Hash ([string]$StatusFile) $label ([string]$knownTotalBytes) $hashAlgo.ToLowerInvariant() *> $null
              if ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath $partPath -PathType Leaf) -and ((Get-FileHash -LiteralPath $partPath -Algorithm $hashAlgo).Hash -ieq $Hash)) {
                Move-Item -LiteralPath $partPath -Destination $Path -Force
                $downloaded = $true
              }
            } finally {
              $ErrorActionPreference = $prevEaN
              if ($null -ne $prevIa32) { $env:OPENSSL_ia32cap = $prevIa32 } else { Remove-Item Env:OPENSSL_ia32cap -ErrorAction SilentlyContinue }
              if ($null -ne $prevNOpts) { $env:NODE_OPTIONS = $prevNOpts } else { Remove-Item Env:NODE_OPTIONS -ErrorAction SilentlyContinue }
              Remove-Item -LiteralPath $nodeJsFile -Force -ErrorAction SilentlyContinue
            }
            if ($downloaded) { break }
          } catch { }
        }
      }

      $curlExe = Join-Path $env:SystemRoot 'System32\curl.exe'
      if (-not $useLegacy -and (Test-Path -LiteralPath $curlExe -PathType Leaf)) {
        $prevEaCurl = $ErrorActionPreference
        try {
          $ErrorActionPreference = 'Continue'
          $stagnant = 0
          for ($hop = 1; $hop -le 120 -and $stagnant -lt 8; $hop++) {
            $curBytes = if (Test-Path -LiteralPath $partPath -PathType Leaf) { (Get-Item -LiteralPath $partPath).Length } else { 0L }
            if ((Get-Command Write-EditorStatus -ErrorAction SilentlyContinue) -and $StatusFile) {
              $mbHop = [Math]::Round($curBytes / 1MB, 1)
              $mbMaxH = [Math]::Round($knownTotalBytes / 1MB, 0)
              $pctHop = if ($knownTotalBytes -gt 0) { [Math]::Min(99, [int][Math]::Floor(($curBytes * 100.0) / $knownTotalBytes)) } else { 0 }
              try { Write-EditorStatus "Đang tải nối tiếp $label... $pctHop% ($mbHop / $mbMaxH MB · chặng $hop)" } catch { }
            }
            & $curlExe -sS --fail --location --http1.1 --tlsv1.2 --connect-timeout 25 --max-time 180 --speed-limit 10240 --speed-time 15 -A 'AnhLapTrinh-EmTroLy-Installer/1.0' -C - -o $partPath $Url 2>$null
            $curlRc = $LASTEXITCODE
            if (Test-Path -LiteralPath $partPath -PathType Leaf) {
              $newBytes = (Get-Item -LiteralPath $partPath).Length
              if ($curlRc -eq 0 -or ($knownTotalBytes -gt 0 -and $newBytes -ge $knownTotalBytes)) {
                if ((Get-FileHash -LiteralPath $partPath -Algorithm $hashAlgo).Hash -ieq $Hash) {
                  Move-Item -LiteralPath $partPath -Destination $Path -Force
                  $downloaded = $true
                  break
                }
                if ($curlRc -eq 0) {
                  Remove-Item -LiteralPath $partPath -Force -ErrorAction SilentlyContinue
                  $stagnant++
                  continue
                }
              }
              if ($curlRc -eq 33 -or $newBytes -lt $curBytes) {
                Remove-Item -LiteralPath $partPath -Force -ErrorAction SilentlyContinue
                $stagnant++
              } elseif ($newBytes -gt $curBytes) {
                $stagnant = 0
              } else {
                $stagnant++
              }
            } else {
              $stagnant++
            }
            if ($hop -lt 120) { Start-Sleep -Milliseconds 150 }
          }
          if ($downloaded) { break }
        } catch {
        } finally {
          $ErrorActionPreference = $prevEaCurl
        }
      }
      if ($useLegacy -and (Test-Path -LiteralPath $Path -PathType Leaf)) { Remove-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue }
      if ($attempt -lt $maxAttempts) { Start-Sleep -Milliseconds (500 * $attempt) }
    }
  }
  if (-not $downloaded) {
    if (Test-Path -LiteralPath $partPath -PathType Leaf) { Remove-Item -LiteralPath $partPath -Force -ErrorAction SilentlyContinue }
    if (Test-Path -LiteralPath $Path -PathType Leaf) { Remove-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue }
    throw 'editor-download-failed'
  }
  if ((Get-FileHash -LiteralPath $Path -Algorithm $hashAlgo).Hash -ine $Hash) {
    Remove-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    throw 'editor-download-checksum'
  }
}

function Compare-EmTroLyVersion {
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
  return [string]::CompareOrdinal($a.Pre, $b.Pre)
}

function Normalize-CodexExtensionVersion([string]$Raw) {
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

function Compare-CodexExtensionVersion([string]$Current, [string]$Target) {
  return (Compare-EmTroLyVersion -Current (Normalize-CodexExtensionVersion $Current) -Target (Normalize-CodexExtensionVersion $Target))
}

function Repair-CodexExtensionCompatibility([string]$ExtensionsRoot) {
  if ([string]::IsNullOrWhiteSpace($ExtensionsRoot) -or -not (Test-Path -LiteralPath $ExtensionsRoot -PathType Container)) { return }
  $polyfillBanner = '/*__emtroly_disposable_polyfill__*/'
  $polyfillCode = $polyfillBanner + ';(function(g){if(!Symbol.dispose)Symbol.dispose=Symbol.for("nodejs.dispose");if(!Symbol.asyncDispose)Symbol.asyncDispose=Symbol.for("nodejs.asyncDispose");if(typeof g.SuppressedError==="undefined"){g.SuppressedError=class SuppressedError extends Error{constructor(e,s,m){super(m);this.name="SuppressedError";this.error=e;this.suppressed=s}}}if(typeof g.DisposableStack==="undefined"){g.DisposableStack=class DisposableStack{constructor(){this._s=[];this._d=false}get disposed(){return this._d}use(v){if(this._d)throw new ReferenceError("DisposableStack is disposed");if(v!=null){const f=v[Symbol.dispose];if(typeof f!=="function")throw new TypeError("Object is not disposable");this._s.push(()=>f.call(v))}return v}adopt(v,f){if(this._d)throw new ReferenceError("DisposableStack is disposed");if(typeof f!=="function")throw new TypeError("onDispose is not a function");this._s.push(()=>f(v));return v}defer(f){if(this._d)throw new ReferenceError("DisposableStack is disposed");if(typeof f!=="function")throw new TypeError("onDispose is not a function");this._s.push(()=>f())}move(){if(this._d)throw new ReferenceError("DisposableStack is disposed");const n=new g.DisposableStack();n._s=this._s;this._s=[];this._d=true;return n}dispose(){if(this._d)return;this._d=true;let e,h=false;while(this._s.length){const fn=this._s.pop();try{fn()}catch(err){e=h?new g.SuppressedError(err,e,"An error was suppressed during disposal"):err;h=true}}if(h)throw e}[Symbol.dispose](){this.dispose()}}}if(typeof g.AsyncDisposableStack==="undefined"){g.AsyncDisposableStack=class AsyncDisposableStack{constructor(){this._s=[];this._d=false}get disposed(){return this._d}use(v){if(this._d)throw new ReferenceError("AsyncDisposableStack is disposed");if(v!=null){const a=v[Symbol.asyncDispose],s=v[Symbol.dispose];if(typeof a==="function")this._s.push(()=>a.call(v));else if(typeof s==="function")this._s.push(()=>s.call(v));else throw new TypeError("Object is not async disposable")}return v}adopt(v,f){if(this._d)throw new ReferenceError("AsyncDisposableStack is disposed");if(typeof f!=="function")throw new TypeError("onDispose is not a function");this._s.push(()=>f(v));return v}defer(f){if(this._d)throw new ReferenceError("AsyncDisposableStack is disposed");if(typeof f!=="function")throw new TypeError("onDispose is not a function");this._s.push(()=>f())}move(){if(this._d)throw new ReferenceError("AsyncDisposableStack is disposed");const n=new g.AsyncDisposableStack();n._s=this._s;this._s=[];this._d=true;return n}async disposeAsync(){if(this._d)return;this._d=true;let e,h=false;while(this._s.length){const fn=this._s.pop();try{await fn()}catch(err){e=h?new g.SuppressedError(err,e,"An error was suppressed during disposal"):err;h=true}}if(h)throw e}[Symbol.asyncDispose](){return this.disposeAsync()}}}})(globalThis);'
  $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
  foreach ($extDir in @(Get-ChildItem -LiteralPath $ExtensionsRoot -Directory -Filter 'openai.chatgpt-*' -ErrorAction SilentlyContinue)) {
    $extJs = Join-Path $extDir.FullName 'out\extension.js'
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

function Test-TrustedOpenVsxUrl {
  param([string]$Url = '', [bool]$AllowLoopback = $false)
  if ([string]::IsNullOrWhiteSpace($Url)) { return $false }
  $parsed = $null
  if (-not [uri]::TryCreate($Url.Trim(), [System.UriKind]::Absolute, [ref]$parsed)) { return $false }
  if ($AllowLoopback -and $parsed.Scheme -ieq 'http' -and $parsed.Host -in @('127.0.0.1', 'localhost')) { return $true }
  if ($parsed.Scheme -ine 'https') { return $false }
  $h = ([string]$parsed.Host).ToLowerInvariant()
  return ($h -eq 'open-vsx.org' -or $h.EndsWith('.open-vsx.org') -or $h -eq 'openvsx.eclipsecontent.org')
}

function Test-TrustedCodexAssetUrl {
  param([string]$Url = '')
  if ([string]::IsNullOrWhiteSpace($Url)) { return $false }
  $parsed = $null
  if (-not [uri]::TryCreate($Url.Trim(), [System.UriKind]::Absolute, [ref]$parsed)) { return $false }
  if ($parsed.Scheme -ieq 'http' -and $parsed.Host -in @('127.0.0.1', 'localhost')) { return $true }
  if ($parsed.Scheme -ine 'https') { return $false }
  $h = ([string]$parsed.Host).ToLowerInvariant()
  return ($h -eq 'github.com' -or $h.EndsWith('.github.com') -or $h -eq 'githubusercontent.com' -or $h.EndsWith('.githubusercontent.com') -or $h -eq 'open-vsx.org' -or $h.EndsWith('.open-vsx.org') -or $h -eq 'openvsx.eclipsecontent.org')
}

function Test-TrustedGoogleAntigravityUrl {
  param([string]$Url = '', [bool]$AllowLoopback = $false)
  if ([string]::IsNullOrWhiteSpace($Url)) { return $false }
  $parsed = $null
  if (-not [uri]::TryCreate($Url.Trim(), [System.UriKind]::Absolute, [ref]$parsed)) { return $false }
  if ($AllowLoopback -and $parsed.Scheme -ieq 'http' -and $parsed.Host -in @('127.0.0.1', 'localhost')) { return $true }
  if ($parsed.Scheme -ine 'https') { return $false }
  $h = ([string]$parsed.Host).ToLowerInvariant()
  return ($h -in @('edgedl.me.gvt1.com', 'dl.google.com', 'storage.googleapis.com') -or $h.EndsWith('.gvt1.com') -or $h.EndsWith('.run.app'))
}

function Resolve-LatestAntigravityIdeTarget {
  param([bool]$AllowRemote = $true)
  $customUpdateUrl = if ($env:EMTROLY_ANTIGRAVITY_IDE_UPDATE_URL) { $env:EMTROLY_ANTIGRAVITY_IDE_UPDATE_URL.Trim() } else { '' }
  $skipRemote = (-not $AllowRemote) -or ($env:EMTROLY_SKIP_REMOTE_VERSION_CHECK -eq '1')
  if (-not $skipRemote) {
    $updateUrl = if ($customUpdateUrl) {
      $customUpdateUrl
    } else {
      'https://antigravity-ide-auto-updater-974169037036.us-central1.run.app/api/update/win32-x64-user/stable/0000000000000000000000000000000000000000'
    }
    $allowLoopback = ($customUpdateUrl -match '^http://(?:127\.0\.0\.1|localhost):\d+')
    if (Test-TrustedGoogleAntigravityUrl -Url $updateUrl -AllowLoopback $allowLoopback) {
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
        $remoteProdVer = if ($meta -and $meta.productVersion -and ([string]$meta.productVersion).Trim() -match '^\d+\.\d+\.\d+$') {
          ([string]$meta.productVersion).Trim()
        } else {
          $minIdeProductVersion
        }
        if ($remoteVer -match '^\d+\.\d+\.\d+$' -and
            $rawHash -match '^[a-f0-9]{64}$' -and
            (Compare-EmTroLyVersion -Current $remoteVer -Target $ideVersion) -ge 0 -and
            (Test-TrustedGoogleAntigravityUrl -Url $rawUrl -AllowLoopback $allowLoopback)) {
          return [pscustomobject]@{
            Version           = $remoteVer
            Url               = $rawUrl
            Hash              = $rawHash
            MinProductVersion = $remoteProdVer
            RemoteResolved    = $true
          }
        }
      } catch { }
    }
  }
  return [pscustomobject]@{
    Version           = $ideVersion
    Url               = $ideUrl
    Hash              = $ideHash
    MinProductVersion = $minIdeProductVersion
    RemoteResolved    = $false
  }
}

function Resolve-LatestCodexExtensionTarget {
  param([bool]$AllowRemote = $true)
  $customMetaUrl = if ($env:EMTROLY_CODEX_OPENVSX_URL) { $env:EMTROLY_CODEX_OPENVSX_URL.Trim() } else { '' }
  $skipRemote = (-not $AllowRemote) -or ($env:EMTROLY_SKIP_REMOTE_VERSION_CHECK -eq '1')
  $openVsxCand = $null
  if (-not $skipRemote) {
    $metaUrl = if ($customMetaUrl) { $customMetaUrl } else { 'https://open-vsx.org/api/openai/chatgpt/win32-x64/latest' }
    $allowLoopback = ($customMetaUrl -match '^http://(?:127\.0\.0\.1|localhost):\d+')
    if (Test-TrustedOpenVsxUrl -Url $metaUrl -AllowLoopback $allowLoopback) {
      try {
        try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]3072 -bor [Net.SecurityProtocolType]12288 } catch { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 }
        $meta = Invoke-RestMethod -UseBasicParsing -Method Get -Uri $metaUrl -TimeoutSec 8 -MaximumRedirection 3
        $remoteVer = if ($meta -and $meta.version) { ([string]$meta.version).Trim() } else { '' }
        $dlUrl = if ($meta -and $meta.files -and $meta.files.download) { ([string]$meta.files.download).Trim() } else { '' }
        $shaUrl = if ($meta -and $meta.files -and $meta.files.sha256) { ([string]$meta.files.sha256).Trim() } else { '' }
        $verCmp = if ($remoteVer -match '^\d+\.\d+\.\d+$') { Compare-CodexExtensionVersion -Current $remoteVer -Target $extensionVersion } else { -1 }
        if ($verCmp -ge 0 -and
            (Test-TrustedOpenVsxUrl -Url $dlUrl -AllowLoopback $allowLoopback) -and
            (Test-TrustedOpenVsxUrl -Url $shaUrl -AllowLoopback $allowLoopback)) {
          $shaResp = Invoke-WebRequest -UseBasicParsing -Method Get -Uri $shaUrl -TimeoutSec 8 -MaximumRedirection 3
          $shaTxt = if ($shaResp.Content -is [byte[]]) { [System.Text.Encoding]::UTF8.GetString($shaResp.Content) } else { [string]$shaResp.Content }
          $mSha = [regex]::Match($shaTxt, '(?i)\b([a-f0-9]{64})\b')
          if ($mSha.Success) {
            $openVsxCand = [pscustomobject]@{
              Version        = $remoteVer
              Url            = $dlUrl
              Hash           = $mSha.Groups[1].Value.ToLowerInvariant()
              RemoteResolved = $true
            }
            if ($customMetaUrl -or $verCmp -gt 0) {
              return $openVsxCand
            }
          }
        }
      } catch { }
    }
  }
  if (-not $skipRemote) {
    $assetUrl = if ($env:EMTROLY_CODEX_PREBUILT_VSIX_URL) { $env:EMTROLY_CODEX_PREBUILT_VSIX_URL.Trim() } else { $prebuiltExtensionUrl }
    $assetShaUrl = if ($env:EMTROLY_CODEX_PREBUILT_VSIX_SHA256_URL) { $env:EMTROLY_CODEX_PREBUILT_VSIX_SHA256_URL.Trim() } else { $assetUrl + '.sha256' }
    if ((Test-TrustedCodexAssetUrl -Url $assetUrl) -and (Test-TrustedCodexAssetUrl -Url $assetShaUrl)) {
      try {
        try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]3072 -bor [Net.SecurityProtocolType]12288 } catch { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 }
        $shaResp = Invoke-WebRequest -UseBasicParsing -Method Get -Uri $assetShaUrl -TimeoutSec 8 -MaximumRedirection 5
        $shaTxt = if ($shaResp.Content -is [byte[]]) { [System.Text.Encoding]::UTF8.GetString($shaResp.Content) } else { [string]$shaResp.Content }
        $mSha = [regex]::Match($shaTxt, '(?i)\b([a-f0-9]{64})\b')
        if ($mSha.Success) {
          return [pscustomobject]@{ Version = $extensionVersion; Url = $assetUrl; Hash = $mSha.Groups[1].Value.ToLowerInvariant(); RemoteResolved = $true }
        }
      } catch { }
    }
    if ($null -ne $openVsxCand) {
      return $openVsxCand
    }
  }
  return [pscustomobject]@{
    Version        = $extensionVersion
    Url            = $extensionUrl
    Hash           = $extensionHash
    RemoteResolved = $false
  }
}

function Install-AntigravityCliRuntime {
  param(
    [Parameter(Mandatory=$true)][string]$StagingDir,
    [switch]$PassThru
  )
  $homeProfile = if ($env:EMTROLY_TEST_USERPROFILE) { $env:EMTROLY_TEST_USERPROFILE } elseif ($env:USERPROFILE) { $env:USERPROFILE } else { '' }
  if (-not $homeProfile) {
    if ($PassThru) { return [pscustomobject]@{ Ready = $false; Skipped = $false; Version = ''; TargetVersion = '' } }
    return
  }
  $geminiBinDir = Join-Path $homeProfile '.gemini\bin'
  $agyExe = Join-Path $geminiBinDir 'agy.exe'
  $agySidecar = Join-Path $geminiBinDir 'agy.version.json'
  $defaultReleaseBase = 'https://antigravity-cli-auto-updater-974169037036.us-central1.run.app'
  $manifestUrl = if ($env:EMTROLY_AGY_CLI_MANIFEST_URL) { $env:EMTROLY_AGY_CLI_MANIFEST_URL } else { "$defaultReleaseBase/manifests/windows_amd64.json" }
  $pinnedCliVer = '1.6.1'
  $pinnedCliUrl = 'https://storage.googleapis.com/antigravity-public/antigravity-cli/1.6.1-5833254750781440/windows-x64/cli_windows_x64.exe'
  $pinnedCliSha512 = '1bc7d46da13a31c3520b108b31409274403a8dcb54266cd72e83e7415d5803d2542364e1880f0ddb51aa8de537a6e989bc4f0265a854c127e3ef2d5cfa31c410'

  $targetVer = $pinnedCliVer
  $targetUrl = $pinnedCliUrl
  $targetSha512 = $pinnedCliSha512
  try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $mf = Invoke-RestMethod -UseBasicParsing -Method Get -Uri $manifestUrl -TimeoutSec 12
    if ($mf -and $mf.version -and $mf.url -and $mf.sha512) {
      $candUrl = ([string]$mf.url).Trim()
      $uriCand = $null
      if ([uri]::TryCreate($candUrl, [UriKind]::Absolute, [ref]$uriCand) -and
          ($uriCand.Scheme -eq 'https' -or ($uriCand.Scheme -eq 'http' -and $uriCand.Host -in @('127.0.0.1', 'localhost')))) {
        $targetVer = ([string]$mf.version).Trim()
        $targetUrl = $candUrl
        $targetSha512 = ([string]$mf.sha512).Trim()
      }
    }
  } catch { }

  if (Test-Path -LiteralPath $geminiBinDir -PathType Container) {
    Remove-Item -LiteralPath (Join-Path $geminiBinDir '.agy-install.lock') -Force -ErrorAction SilentlyContinue
    foreach ($tmpOld in @(Get-ChildItem -LiteralPath $geminiBinDir -Filter 'agy.tmp.*' -Force -ErrorAction SilentlyContinue)) {
      Remove-Item -LiteralPath $tmpOld.FullName -Recurse -Force -ErrorAction SilentlyContinue
    }
  }

  $alreadyReady = $false
  $resolvedInstalledVer = ''
  if (Test-Path -LiteralPath $agyExe -PathType Leaf) {
    try {
      $curSha512 = (Get-FileHash -LiteralPath $agyExe -Algorithm SHA512).Hash
      if ($curSha512 -ieq $targetSha512) {
        $alreadyReady = $true
        $resolvedInstalledVer = $targetVer
      } else {
        $verTestPsi = New-Object System.Diagnostics.ProcessStartInfo
        $verTestPsi.FileName = $agyExe
        $verTestPsi.Arguments = '--version'
        $verTestPsi.UseShellExecute = $false
        $verTestPsi.CreateNoWindow = $true
        $verTestPsi.RedirectStandardOutput = $true
        $verTestPsi.RedirectStandardError = $true
        $verTestProc = [System.Diagnostics.Process]::Start($verTestPsi)
        if ($verTestProc.WaitForExit(10000) -and $verTestProc.ExitCode -eq 0) {
          $verOut = ($verTestProc.StandardOutput.ReadToEnd() + ' ' + $verTestProc.StandardError.ReadToEnd()).Trim()
          $mVer = [regex]::Match($verOut, '(\d+\.\d+\.\d+)')
          if ($mVer.Success) {
            $resolvedInstalledVer = $mVer.Groups[1].Value
            if ((Compare-EmTroLyVersion -Current $resolvedInstalledVer -Target $targetVer) -ge 0) { $alreadyReady = $true }
          }
        } else {
          try { if (-not $verTestProc.HasExited) { $verTestProc.Kill() } } catch { }
        }
        try { $verTestProc.Dispose() } catch { }
      }
    } catch { }
  }

  if ($alreadyReady) {
    $dispCliVer = if ($resolvedInstalledVer) { $resolvedInstalledVer } else { $targetVer }
    Write-EditorStatus "✓ Antigravity Runtime CLI (agy.exe) đã ở phiên bản v$dispCliVer — giữ nguyên không tải lại."
  } else {
    [void][IO.Directory]::CreateDirectory($geminiBinDir)
    Write-EditorStatus "Đang tải Antigravity runtime CLI v$targetVer (~234 MB) để mở Antigravity IDE ổn định..."
    $stagedCli = Join-Path $StagingDir 'cli_windows_x64.exe'
    Get-VerifiedDownload -Url $targetUrl -Path $stagedCli -Hash $targetSha512 -Algorithm 'SHA512'
    if (Test-Path -LiteralPath $agyExe -PathType Leaf) {
      $oldBackup = Join-Path $geminiBinDir ('agy.exe.old.' + [guid]::NewGuid().ToString('N').Substring(0, 8))
      try { Move-Item -LiteralPath $agyExe -Destination $oldBackup -Force -ErrorAction SilentlyContinue } catch { }
    }
    Move-Item -LiteralPath $stagedCli -Destination $agyExe -Force
    foreach ($oldF in @(Get-ChildItem -LiteralPath $geminiBinDir -Filter 'agy.exe.old.*' -File -ErrorAction SilentlyContinue)) {
      Remove-Item -LiteralPath $oldF.FullName -Force -ErrorAction SilentlyContinue
    }
    $resolvedInstalledVer = $targetVer
  }

  if ((Test-Path -LiteralPath $agyExe -PathType Leaf) -and (-not $alreadyReady -or -not (Test-Path -LiteralPath $agySidecar -PathType Leaf))) {
    try {
      $stat = Get-Item -LiteralPath $agyExe
      $mtimeMs = [double]([DateTimeOffset]$stat.LastWriteTimeUtc).ToUnixTimeMilliseconds()
      $nowMs = [double]([DateTimeOffset]::UtcNow).ToUnixTimeMilliseconds()
      $actualSha512 = (Get-FileHash -LiteralPath $agyExe -Algorithm SHA512).Hash.ToLowerInvariant()
      $sidecarObj = [ordered]@{
        schemaVersion  = 1
        version        = $targetVer
        size           = [long]$stat.Length
        mtimeMs        = $mtimeMs
        ino            = 0
        installedAt    = [long]$nowMs
        sha512         = $actualSha512
        releaseBaseUrl = $defaultReleaseBase
        lastCheckAt    = [long]$nowMs
      }
      [IO.File]::WriteAllText($agySidecar, ($sidecarObj | ConvertTo-Json -Depth 4), (New-Object System.Text.UTF8Encoding($false)))
    } catch { }
  }
  if ($PassThru) {
    return [pscustomobject]@{
      Ready         = (Test-Path -LiteralPath $agyExe -PathType Leaf)
      Skipped       = [bool]$alreadyReady
      Version       = $(if ($resolvedInstalledVer) { $resolvedInstalledVer } else { $targetVer })
      TargetVersion = $targetVer
    }
  }
}

function Invoke-HiddenProcess([string]$Executable, [string]$Arguments, [int]$TimeoutSeconds) {
  $spCmd = Get-Command Start-Process -ErrorAction SilentlyContinue
  if ($spCmd -and $spCmd.CommandType -eq 'Function') {
    $process = Start-Process -FilePath $Executable -ArgumentList $Arguments -WindowStyle Hidden -PassThru
  } else {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $Executable
    $psi.Arguments = $Arguments
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
    $psi.RedirectStandardInput = $true
    $process = [System.Diagnostics.Process]::Start($psi)
    try { $process.StandardInput.Close() } catch { }
  }
  if (-not $process.WaitForExit($TimeoutSeconds * 1000)) {
    try { Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue } catch { }
    try { if (-not $process.HasExited) { $process.Kill() } } catch { }
    throw 'editor-process-timeout'
  }
  return $process.ExitCode
}

function Quote-Cmd([string]$Value) {
  if ($Value -match '[\r\n"%]') { throw 'editor-invalid-path' }
  return '"' + $Value + '"'
}

function Get-EditorRegistryDirectories($Entry) {
  $directories = @()
  $location = [Environment]::ExpandEnvironmentVariables(([string]$Entry.InstallLocation).Trim().Trim('"'))
  if ($location -and [IO.Path]::IsPathRooted($location)) { $directories += $location }
  foreach ($value in @([string]$Entry.DisplayIcon, [string]$Entry.UninstallString)) {
    $expanded = [Environment]::ExpandEnvironmentVariables($value.Trim())
    if ($expanded -match '^"([^"\r\n]+\.exe)"' -or $expanded -match '^(.+?\.exe)(?:,\s*-?\d+|\s|$)') {
      $executable = $Matches[1].Trim()
      if ([IO.Path]::IsPathRooted($executable)) { $directories += (Split-Path -Parent $executable) }
    }
  }
  return @($directories | Where-Object { $_ } | Select-Object -Unique)
}

function Resolve-EditorBundle([string]$Root, [bool]$RequirePinnedVersion = $false) {
  if ([string]::IsNullOrWhiteSpace($Root) -or -not (Test-Path -LiteralPath $Root -PathType Container)) { return $null }
  $productPath = Join-Path $Root 'resources\app\product.json'
  if (-not (Test-Path -LiteralPath $productPath -PathType Leaf)) { return $null }
  $pairs = @(
    @{ Exe = 'Antigravity IDE.exe'; Cli = 'bin\antigravity-ide.cmd' },
    @{ Exe = 'Antigravity.exe'; Cli = 'bin\antigravity.cmd' }
  )
  $matchedExe = $null
  $matchedCli = $null
  foreach ($pair in $pairs) {
    $candidateExe = Join-Path $Root $pair.Exe
    $candidateCli = Join-Path $Root $pair.Cli
    if ((Test-Path -LiteralPath $candidateExe -PathType Leaf) -and (Test-Path -LiteralPath $candidateCli -PathType Leaf)) {
      $matchedExe = $candidateExe
      $matchedCli = $candidateCli
      break
    }
  }
  if (-not $matchedExe) { return $null }
  try {
    $product = Get-Content -LiteralPath $productPath -Raw | ConvertFrom-Json
    if ($product.applicationName -notin @('antigravity-ide', 'antigravity')) { return $null }
    if ([string]::IsNullOrWhiteSpace([string]$product.version)) { return $null }
    $ideVer = if ($product.PSObject.Properties['ideVersion']) { ([string]$product.ideVersion).Trim() } else { '' }
    $dataFolder = if ($product.PSObject.Properties['dataFolderName'] -and -not [string]::IsNullOrWhiteSpace([string]$product.dataFolderName)) {
      ([string]$product.dataFolderName).Trim()
    } else {
      '.antigravity-ide'
    }
    if ($RequirePinnedVersion) {
      if (-not [string]::IsNullOrWhiteSpace($ideVer)) {
        if ((Compare-EmTroLyVersion -Current $ideVer -Target $ideVersion) -lt 0) { return $null }
      } else {
        if ((Compare-EmTroLyVersion -Current ([string]$product.version) -Target $minIdeProductVersion) -lt 0) { return $null }
      }
    }
    return [pscustomobject]@{
      AppDir         = $Root
      Editor         = $matchedExe
      EditorCli      = $matchedCli
      Version        = [string]$product.version
      IdeVersion     = $ideVer
      DataFolderName = $dataFolder
    }
  } catch {
    return $null
  }
}

function Compare-InstalledBundleAgainstTarget($Bundle, [string]$TargetIdeVer = '', [string]$TargetMinProdVer = '') {
  if (-not $Bundle) { return -1 }
  $effIdeVer = if (-not [string]::IsNullOrWhiteSpace($TargetIdeVer)) { $TargetIdeVer } else { $ideVersion }
  $effProdVer = if (-not [string]::IsNullOrWhiteSpace($TargetMinProdVer)) { $TargetMinProdVer } else { $minIdeProductVersion }
  if (-not [string]::IsNullOrWhiteSpace([string]$Bundle.IdeVersion)) {
    return (Compare-EmTroLyVersion -Current ([string]$Bundle.IdeVersion) -Target $effIdeVer)
  }
  return (Compare-EmTroLyVersion -Current ([string]$Bundle.Version) -Target $effProdVer)
}

function Copy-SanitizedAltCodexSkillTree {
  param(
    [Parameter(Mandatory=$true)][string]$SourceSkillDir,
    [Parameter(Mandatory=$true)][string]$TargetSkillDir
  )
  if (-not (Test-Path -LiteralPath (Join-Path $SourceSkillDir 'SKILL.md') -PathType Leaf)) { return }
  $srcFull = [IO.Path]::GetFullPath($SourceSkillDir).TrimEnd('\', '/')
  $dstFull = [IO.Path]::GetFullPath($TargetSkillDir).TrimEnd('\', '/')
  if ($srcFull -ieq $dstFull) { return }
  $skipDirs = @('.git', '.hg', '.svn', '__pycache__', 'node_modules', 'venv', '.venv', '.tox', '.mypy_cache')
  $skipFiles = @('auth.json', '.env', '.env.local')
  $skipExts = @('.pyc', '.pyo', '.token', '.secret', '.sqlite', '.sqlite3', '.db', '.pem', '.key', '.p12', '.pfx')
  [void][IO.Directory]::CreateDirectory($dstFull)
  $prefix = $srcFull + [IO.Path]::DirectorySeparatorChar
  foreach ($item in @(Get-ChildItem -LiteralPath $srcFull -Recurse -File -Force -ErrorAction SilentlyContinue)) {
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
    $rel = $item.FullName.Substring($prefix.Length)
    $parts = @($rel -split '[\\/]')
    $blockedDir = $false
    for ($i = 0; $i -lt ($parts.Count - 1); $i++) {
      if ($skipDirs -icontains $parts[$i]) { $blockedDir = $true; break }
    }
    if ($blockedDir) { continue }
    $lowName = $item.Name.ToLowerInvariant()
    if ($skipFiles -contains $lowName -or $lowName.StartsWith('.env.') -or $lowName.StartsWith('auth.json.') -or $lowName.Contains('.bak-') -or ($skipExts -contains $item.Extension.ToLowerInvariant())) {
      continue
    }
    $dstFile = Join-Path $dstFull $rel
    $dstParent = Split-Path -Parent $dstFile
    if ($dstParent) { [void][IO.Directory]::CreateDirectory($dstParent) }
    Copy-Item -LiteralPath $item.FullName -Destination $dstFile -Force
  }
}

function Set-UniversalCodexContextGuardToml([string]$ConfigPath) {
  if ([string]::IsNullOrWhiteSpace($ConfigPath) -or -not (Test-Path -LiteralPath $ConfigPath -PathType Leaf)) { return }
  $item = Get-Item -LiteralPath $ConfigPath -Force -ErrorAction SilentlyContinue
  if (-not $item -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { return }
  $raw = [IO.File]::ReadAllText($ConfigPath, [System.Text.Encoding]::UTF8)
  $clean = $raw.TrimStart([char]0xFEFF)
  $nl = if ($clean.Contains("`r`n") -or [string]::IsNullOrEmpty($clean)) { "`r`n" } else { "`n" }
  $rawLines = @($clean -split "\r?\n")
  if ($rawLines.Count -gt 0 -and $rawLines[$rawLines.Count - 1] -eq '' -and $clean.EndsWith("`n")) {
    $rawLines = if ($rawLines.Count -gt 1) { $rawLines[0..($rawLines.Count - 2)] } else { @() }
  }
  $secIdx = $rawLines.Count
  for ($i = 0; $i -lt $rawLines.Count; $i++) {
    if ($rawLines[$i] -match '^\s*\[') { $secIdx = $i; break }
  }
  $desired = [ordered]@{
    model_context_window            = 272000
    model_auto_compact_token_limit  = 180000
    tool_output_token_limit         = 10000
    project_doc_max_bytes           = 65536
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
  $updated = ($finalLines -join $nl) + $nl
  if ($updated -cne $clean) {
    [IO.File]::WriteAllText($ConfigPath, $updated, (New-Object System.Text.UTF8Encoding($false)))
  }
}

function Sync-AltCodexSkillAndContextGuard {
  $repoRootCand = Split-Path -Parent $PSScriptRoot
  $skillCandidates = @(
    $(if ($repoRootCand) { Join-Path $repoRootCand 'native\skills\cau-hinh-alt-codex' }),
    $(if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'EmTroLyUI\native\skills\cau-hinh-alt-codex' }),
    $(if ($userProfileRoot) { Join-Path $userProfileRoot 'openclaw\module-catalog\skills\cau-hinh-alt-codex' })
  )
  $resolvedSkillDir = ''
  foreach ($cand in $skillCandidates) {
    if ($cand -and (Test-Path -LiteralPath (Join-Path $cand 'SKILL.md') -PathType Leaf)) {
      $resolvedSkillDir = $cand
      break
    }
  }
  if ($resolvedSkillDir) {
    foreach ($skillDest in @(
      (Join-Path $codexHome 'skills\cau-hinh-alt-codex'),
      (Join-Path $userCodexHome 'skills\cau-hinh-alt-codex'),
      (Join-Path $userProfileRoot '.agents\skills\cau-hinh-alt-codex')
    )) {
      try { Copy-SanitizedAltCodexSkillTree -SourceSkillDir $resolvedSkillDir -TargetSkillDir $skillDest } catch { }
    }
  }

  $targetConfigs = New-Object System.Collections.Generic.List[string]
  foreach ($baseCfg in @((Join-Path $codexHome 'config.toml'), (Join-Path $userCodexHome 'config.toml'))) {
    if (Test-Path -LiteralPath $baseCfg -PathType Leaf) { [void]$targetConfigs.Add($baseCfg) }
  }
  if ($env:LOCALAPPDATA -and (Test-Path -LiteralPath $env:LOCALAPPDATA -PathType Container)) {
    foreach ($prodDir in @(Get-ChildItem -LiteralPath $env:LOCALAPPDATA -Directory -ErrorAction SilentlyContinue)) {
      $profRoot = Join-Path $prodDir.FullName 'codex-profiles'
      if (Test-Path -LiteralPath $profRoot -PathType Container) {
        foreach ($profDir in @(Get-ChildItem -LiteralPath $profRoot -Directory -ErrorAction SilentlyContinue)) {
          $isoCfg = Join-Path $profDir.FullName '.codex\config.toml'
          if (Test-Path -LiteralPath $isoCfg -PathType Leaf) { [void]$targetConfigs.Add($isoCfg) }
        }
      }
    }
  }

  foreach ($cfgFile in $targetConfigs) {
    try { Set-UniversalCodexContextGuardToml -ConfigPath $cfgFile } catch { }
  }

  $spMockCheck = Get-Command Start-Process -ErrorAction SilentlyContinue
  $iwrMockCheck = Get-Command Invoke-WebRequest -ErrorAction SilentlyContinue
  $mocked = ($spMockCheck -and $spMockCheck.CommandType -eq 'Function') -or ($iwrMockCheck -and $iwrMockCheck.CommandType -eq 'Function')
  $guardPy = if ($resolvedSkillDir) { Join-Path $resolvedSkillDir 'scripts\apply_codex_context_guard.py' } else { '' }
  if (-not $mocked -and $guardPy -and (Test-Path -LiteralPath $guardPy -PathType Leaf)) {
    $pyExe = ''
    foreach ($depPyRel in @('python313\python.exe', 'python312\python.exe')) {
      $depCand = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA ("MemberInstaller\dependencies\" + $depPyRel) } else { '' }
      if ($depCand -and (Test-Path -LiteralPath $depCand -PathType Leaf)) { $pyExe = $depCand; break }
    }
    if (-not $pyExe) {
      $sysPy = @(Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue | Where-Object { $_.Source -and $_.Source -notlike '*\WindowsApps\*' } | Select-Object -First 1)
      if ($sysPy.Count -gt 0) { $pyExe = $sysPy[0].Source }
    }
    if ($pyExe) {
      foreach ($cfgFile in $targetConfigs) {
        try { & $pyExe -X utf8 $guardPy --preset universal --config $cfgFile --apply *> $null } catch { }
      }
    }
  }
}

function Sync-StandardUserCodexAndEditorSettings {
  param(
    [Parameter(Mandatory=$true)][string]$ApiKey,
    [Parameter(Mandatory=$true)][string]$Model
  )
  $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
  foreach ($dirTarget in @($codexHome, $userCodexHome)) {
    if (-not (Test-Path -LiteralPath $dirTarget -PathType Container)) {
      Set-PrivateDirectoryAcl $dirTarget
    }
  }

  # Write EmTroLy Codex mirror for internal CLI/Auto-Heal shims (with cau-hinh-alt-codex universal context guard)
  $mirrorToml = @"
model_provider = "router"
model = "$Model"
model_context_window = 272000
model_auto_compact_token_limit = 180000
tool_output_token_limit = 10000
project_doc_max_bytes = 65536
cli_auth_credentials_store = "file"

[model_providers.router]
name = "router"
base_url = "https://codex.anhlaptrinh.vn/v1"
wire_api = "responses"
requires_openai_auth = true
"@
  [IO.File]::WriteAllText((Join-Path $codexHome 'config.toml'), $mirrorToml, $utf8NoBom)
  [IO.File]::WriteAllText((Join-Path $codexHome 'auth.json'), (@{ OPENAI_API_KEY = $ApiKey } | ConvertTo-Json -Compress), $utf8NoBom)

  # Sync standard ~/.codex/config.toml & auth.json while preserving user's existing projects & MCP servers
  $userCfgPath = Join-Path $userCodexHome 'config.toml'
  $existingRaw = if (Test-Path -LiteralPath $userCfgPath -PathType Leaf) { [IO.File]::ReadAllText($userCfgPath, [System.Text.Encoding]::UTF8) } else { '' }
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
  $outLines = New-Object System.Collections.Generic.List[string]
  foreach ($hLine in @(
    'model_provider = "router"',
    "model = `"$Model`"",
    'model_context_window = 272000',
    'model_auto_compact_token_limit = 180000',
    'tool_output_token_limit = 10000',
    'project_doc_max_bytes = 65536',
    'cli_auth_credentials_store = "file"'
  )) { [void]$outLines.Add($hLine) }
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
  [void]$outLines.Add('base_url = "https://codex.anhlaptrinh.vn/v1"')
  [void]$outLines.Add('wire_api = "responses"')
  [void]$outLines.Add('requires_openai_auth = true')
  [IO.File]::WriteAllText($userCfgPath, (($outLines -join "`r`n") + "`r`n"), $utf8NoBom)

  $userAuthPath = Join-Path $userCodexHome 'auth.json'
  $authObj = [ordered]@{}
  if (Test-Path -LiteralPath $userAuthPath -PathType Leaf) {
    try {
      $prevAuth = [IO.File]::ReadAllText($userAuthPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
      if ($prevAuth) {
        foreach ($prop in $prevAuth.PSObject.Properties) {
          if ($prop.Name -notin @('OPENAI_API_KEY', 'auth_mode', 'tokens', 'last_refresh')) {
            $authObj[$prop.Name] = $prop.Value
          }
        }
      }
    } catch { }
  }
  $authObj['OPENAI_API_KEY'] = $ApiKey
  [IO.File]::WriteAllText($userAuthPath, ($authObj | ConvertTo-Json -Compress), $utf8NoBom)

  Sync-AltCodexSkillAndContextGuard

  # Gently ensure Windows Codex runs natively (never locking update.mode or autoUpdate in standard Antigravity IDE!)
  if ($appDataRoaming) {
    $userSettDir = Join-Path $appDataRoaming 'Antigravity IDE\User'
    [void][IO.Directory]::CreateDirectory($userSettDir)
    $userSettFile = Join-Path $userSettDir 'settings.json'
    $sMap = [ordered]@{}
    if (Test-Path -LiteralPath $userSettFile -PathType Leaf) {
      try {
        $oldSett = [IO.File]::ReadAllText($userSettFile, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
        if ($oldSett) {
          foreach ($sp in $oldSett.PSObject.Properties) { $sMap[$sp.Name] = $sp.Value }
        }
      } catch { }
    }
    if (-not $sMap.Contains('chatgpt.runCodexInWindowsSubsystemForLinux')) {
      $sMap['chatgpt.runCodexInWindowsSubsystemForLinux'] = $false
      [IO.File]::WriteAllText($userSettFile, ($sMap | ConvertTo-Json -Depth 10), $utf8NoBom)
    }
  }
}

function Test-GoogleAuthenticodeSignature([string]$Path, [string]$ExpectedHash, [switch]$AllowUnknownWithGoogleSigner) {
  $signature = Get-AuthenticodeSignature -LiteralPath $Path
  $subject = [string]$signature.SignerCertificate.Subject
  if ([string]::IsNullOrWhiteSpace($subject) -or $subject -notmatch '(?i)Google LLC') { return $false }
  if ($signature.Status -eq 'Valid') { return $true }
  if ($signature.Status -in @([System.Management.Automation.SignatureStatus]::UnknownError, [System.Management.Automation.SignatureStatus]::NotTrusted) -or ([string]$signature.Status) -in @('Unknown', 'UnknownError', 'NotTrusted')) {
    if ($ExpectedHash) {
      return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -ieq $ExpectedHash
    }
    return [bool]$AllowUnknownWithGoogleSigner
  }
  return $false
}

function Test-EditorInstallation([string]$Editor, [string]$TargetIdeVer = '', [string]$TargetMinProdVer = '') {
  $checkDir = Split-Path -Parent $Editor
  $checkBundle = Resolve-EditorBundle -Root $checkDir -RequirePinnedVersion $false
  if (-not $checkBundle) { throw 'editor-cli-missing' }
  $effIdeVer = if (-not [string]::IsNullOrWhiteSpace($TargetIdeVer)) { $TargetIdeVer } else { $ideVersion }
  $effProdVer = if (-not [string]::IsNullOrWhiteSpace($TargetMinProdVer)) { $TargetMinProdVer } else { $minIdeProductVersion }
  $prodOk = (Compare-EmTroLyVersion -Current ([string]$checkBundle.Version) -Target $effProdVer) -ge 0
  $ideOk = (-not [string]::IsNullOrWhiteSpace([string]$checkBundle.IdeVersion)) -and ((Compare-EmTroLyVersion -Current ([string]$checkBundle.IdeVersion) -Target $effIdeVer) -ge 0)
  if (-not $prodOk -and -not $ideOk) { throw 'editor-version-unsupported' }
}

function Get-EditorRegistryEntries {
  $uninstallKeys = @('HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*', 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*', 'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*')
  $userAppId = '{AA73B3E3-C6C8-45C8-B1DC-4AE56C751432}_is1'
  $sysAppId = '{BEE6BE00-C896-407F-9BF9-C566EB74E37C}_is1'
  Get-ItemProperty $uninstallKeys -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -match '^Antigravity IDE' -or $_.PSChildName -in @($userAppId, $sysAppId) }
}

if ($ComponentMode -eq 'cli-runtime-only') {
  if ($env:OS -ne 'Windows_NT') { throw 'editor-windows-required' }
  if ($CheckOnly) { return }
  [void][IO.Directory]::CreateDirectory($downloadDir)
  try {
    Install-AntigravityCliRuntime -StagingDir $downloadDir
  } finally {
    if (Test-Path -LiteralPath $downloadDir) { Remove-Item -LiteralPath $downloadDir -Recurse -Force -ErrorAction SilentlyContinue }
  }
  return
}

if (Test-Path -LiteralPath $base -PathType Leaf) { throw 'editor-data-exists' }
if ($env:OS -ne 'Windows_NT') { throw 'editor-windows-required' }
if (([string]$Settings.base_url).TrimEnd('/') -cne 'https://codex.anhlaptrinh.vn/v1') { throw 'editor-provider-unsupported' }
if ([string]::IsNullOrWhiteSpace([string]$Settings.ai_api_key)) { throw 'editor-api-key-missing' }
if (-not (Test-Path -LiteralPath (Split-Path -Parent $shortcutPath) -PathType Container)) {
  if ($startMenuShortcutPath -and $env:EMTROLY_DISABLE_STARTMENU_FALLBACK -ne '1' -and (Test-Path -LiteralPath (Split-Path -Parent $startMenuShortcutPath) -PathType Container)) {
    $shortcutPath = $startMenuShortcutPath
  } else {
    throw 'editor-desktop-missing'
  }
}
foreach ($path in @($editor, $editorCli, $extensions, $codexHome, $userCodexHome, $downloadDir, $base, $activationProbe, $activationTest)) { [void](Quote-Cmd $path) }
foreach ($file in @('test.js', 'extension.js', 'package.json')) {
  if (-not (Test-Path -LiteralPath (Join-Path $activationProbe $file) -PathType Leaf)) { throw 'editor-activation-missing' }
}

# 1. Smart detection of existing standard Antigravity IDE installation on the machine
$reusedBundle = $null
foreach ($programDirectory in @((Join-Path $env:LOCALAPPDATA 'Programs'), $env:ProgramFiles, ${env:ProgramFiles(x86)})) {
  if ($reusedBundle) { break }
  if (-not $programDirectory) { continue }
  foreach ($folderName in @('Antigravity IDE', 'Antigravity')) {
    $candidateDir = Join-Path $programDirectory $folderName
    foreach ($exeName in @('Antigravity IDE.exe', 'Antigravity.exe')) {
      if (Test-Path -LiteralPath (Join-Path $candidateDir $exeName) -PathType Leaf) {
        $bundle = Resolve-EditorBundle -Root $candidateDir -RequirePinnedVersion $false
        if (-not $bundle) { throw 'editor-version-unsupported' }
        $reusedBundle = $bundle
        break
      }
    }
    if ($reusedBundle) { break }
  }
  if ($reusedBundle) { break }
}

$existing = @(Get-EditorRegistryEntries)
foreach ($entry in $existing) {
  $directories = @(Get-EditorRegistryDirectories $entry)
  if ($directories.Count -eq 0 -and -not $reusedBundle) { throw 'editor-registry-ambiguous' }
  foreach ($directory in $directories) {
    $privatePrefix = (Join-Path $env:LOCALAPPDATA 'Programs\EmTroLy-Antigravity-IDE-').TrimEnd('\')
    if ($directory.TrimEnd('\') -like ($privatePrefix + '*')) { continue }
    foreach ($name in @('Antigravity IDE.exe', 'Antigravity.exe')) {
      if (Test-Path -LiteralPath (Join-Path $directory $name) -PathType Leaf) {
        if (-not $reusedBundle) {
          $bundle = Resolve-EditorBundle -Root $directory -RequirePinnedVersion $false
          if (-not $bundle) { throw 'editor-version-unsupported' }
          $reusedBundle = $bundle
        }
        break
      }
    }
  }
}

$spTestCmd = Get-Command Start-Process -ErrorAction SilentlyContinue
$iwrTestCmd = Get-Command Invoke-WebRequest -ErrorAction SilentlyContinue
$irmTestCmd = Get-Command Invoke-RestMethod -ErrorAction SilentlyContinue
$isMockedFixtureRun = ($spTestCmd -and $spTestCmd.CommandType -eq 'Function') -or
  ($iwrTestCmd -and $iwrTestCmd.CommandType -eq 'Function') -or
  ($irmTestCmd -and $irmTestCmd.CommandType -eq 'Function')
$allowIdeRemote = ((-not $CheckOnly) -and (-not $isMockedFixtureRun)) -or (-not [string]::IsNullOrWhiteSpace($env:EMTROLY_ANTIGRAVITY_IDE_UPDATE_URL))
$ideTarget = Resolve-LatestAntigravityIdeTarget -AllowRemote:$allowIdeRemote
$targetIdeVersion = $ideTarget.Version
$targetIdeUrl = $ideTarget.Url
$targetIdeHash = $ideTarget.Hash
$targetMinIdeProductVersion = $ideTarget.MinProductVersion

$ideAction = 'install'
$ideCmp = -1
if ($null -ne $reusedBundle) {
  $ideCmp = Compare-InstalledBundleAgainstTarget -Bundle $reusedBundle -TargetIdeVer $targetIdeVersion -TargetMinProdVer $targetMinIdeProductVersion
  if ($ideCmp -lt 0) {
    $ideAction = 'upgrade'
    # Upgrade in-place if under LOCALAPPDATA or user-writable; otherwise install user-level standard copy
    if ($env:LOCALAPPDATA -and $reusedBundle.AppDir.StartsWith($env:LOCALAPPDATA, [StringComparison]::OrdinalIgnoreCase)) {
      $appDir = $reusedBundle.AppDir
    }
  } else {
    $ideAction = 'skip'
    $appDir = $reusedBundle.AppDir
    $editor = $reusedBundle.Editor
    $editorCli = $reusedBundle.EditorCli
    $extensions = Join-Path $userProfileRoot ($reusedBundle.DataFolderName + '\extensions')
    foreach ($reusedPath in @($appDir, $editor, $editorCli, $extensions)) { [void](Quote-Cmd $reusedPath) }
  }
} elseif ($ComponentMode -eq 'extension-only') {
  throw 'editor-ide-missing'
}

if ($CheckOnly) { return }

$oldCodexHome = $env:CODEX_HOME
$oldApiKey = $env:OPENAI_API_KEY
$oldIpcHook = $env:VSCODE_IPC_HOOK_CLI
$oldElectronNode = $env:ELECTRON_RUN_AS_NODE
$oldNodeOptions = $env:NODE_OPTIONS
$oldActivationMarker = $env:EMTROLY_CODEX_ACTIVATION_MARKER
$oldUserProfileEnv = $env:USERPROFILE
$oldAppDataEnv = $env:APPDATA
try {
  if (Test-Path -LiteralPath $base -PathType Container) {
    Set-PrivateDirectoryAcl $base
  } else {
    New-PrivateDirectory $base
  }
  [IO.File]::WriteAllText($receipt, $jobId)
  New-PrivateDirectory $downloadDir

  if ($ideAction -eq 'skip') {
    $dispIde = if ($reusedBundle.IdeVersion) { "v$($reusedBundle.IdeVersion)" } else { "v$($reusedBundle.Version)" }
    if ($ideCmp -gt 0) {
      Write-EditorStatus "✓ Antigravity IDE trên máy ($dispIde) cao hơn bản mới nhất hiện hành (v$targetIdeVersion) — giữ nguyên không cần nâng cấp."
    } else {
      Write-EditorStatus "✓ Antigravity IDE đã ở phiên bản mới nhất ($dispIde) — giữ nguyên không cài lại."
    }
  } else {
    if ($ideAction -eq 'upgrade') {
      $oldDisp = if ($reusedBundle.IdeVersion) { "v$($reusedBundle.IdeVersion)" } else { "v$($reusedBundle.Version)" }
      Write-EditorStatus "Phát hiện Antigravity IDE $oldDisp cũ hơn bản mới nhất v$targetIdeVersion — đang tải bản nâng cấp chuẩn hệ điều hành..."
    } else {
      Write-EditorStatus "Đang tải Antigravity IDE v$targetIdeVersion mới nhất chuẩn chính thức (~191 MB)..."
    }
    $setup = Join-Path $downloadDir 'antigravity-ide-setup.exe'
    Get-VerifiedDownload -Url $targetIdeUrl -Path $setup -Hash $targetIdeHash
    if (-not (Test-GoogleAuthenticodeSignature -Path $setup -ExpectedHash $targetIdeHash)) { throw 'editor-installer-signature-invalid' }
    $installMsg = if ($ideAction -eq 'upgrade') { "Đang nâng cấp Antigravity IDE lên v$targetIdeVersion..." } else { "Đang cài đặt Antigravity IDE v$targetIdeVersion (chuẩn như cài tay trên máy)..." }
    Write-EditorStatus $installMsg
    $closeAppsFlag = if ($ideAction -eq 'upgrade') { '/CLOSEAPPLICATIONS' } else { '/NOCLOSEAPPLICATIONS' }
    $setupArgs = "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART $closeAppsFlag /NORESTARTAPPLICATIONS /SP- /MERGETASKS=`"!runcode`" /DIR=" + (Quote-Cmd $appDir)
    if ((Invoke-HiddenProcess $setup $setupArgs 1200) -ne 0) { throw 'editor-install-failed' }
    $installedBundle = Resolve-EditorBundle -Root $appDir -RequirePinnedVersion $false
    if (-not $installedBundle) { throw 'editor-cli-missing' }
    $editor = $installedBundle.Editor
    $editorCli = $installedBundle.EditorCli
    $extensions = Join-Path $userProfileRoot ($installedBundle.DataFolderName + '\extensions')
    Test-EditorInstallation -Editor $editor -TargetIdeVer $targetIdeVersion -TargetMinProdVer $targetMinIdeProductVersion
  }
  [IO.File]::WriteAllText((Join-Path $base 'editor-app-path.txt'), $appDir, (New-Object Text.UTF8Encoding($false)))

  # Clean up any legacy isolated EmTroLy shortcut/launcher so users always open standard Antigravity IDE
  foreach ($legacySc in @($legacyIsolatedShortcutPath, $legacyStartMenuShortcutPath, (Join-Path $base 'launch-antigravity.vbs'))) {
    if ($legacySc -and (Test-Path -LiteralPath $legacySc -PathType Leaf)) {
      Remove-Item -LiteralPath $legacySc -Force -ErrorAction SilentlyContinue
    }
  }

  # Pre-stage Antigravity runtime CLI (~/.gemini/bin/agy.exe)
  $agyExeCheck = if ($userProfileRoot) { Join-Path $userProfileRoot '.gemini\bin\agy.exe' } else { '' }
  $skipAgyForExtOnly = ($ComponentMode -eq 'extension-only' -and $agyExeCheck -and (Test-Path -LiteralPath $agyExeCheck -PathType Leaf))
  $ideNeedsRuntimeCli = ($ComponentMode -eq 'all' -or $ComponentMode -eq 'ide-only')
  if (($ideNeedsRuntimeCli -or $env:EMTROLY_SKIP_AGY_CLI_PREFETCH -ne '1') -and -not $isMockedFixtureRun -and -not $skipAgyForExtOnly) {
    Install-AntigravityCliRuntime -StagingDir $downloadDir
  }

  Write-EditorStatus 'Đang đồng bộ cấu hình Codex chuẩn hệ điều hành (~/.codex)...'
  $model = [string]$Settings.model
  if ($model -notmatch '^[A-Za-z0-9._-]+$') { throw 'editor-invalid-model' }
  Sync-StandardUserCodexAndEditorSettings -ApiKey ([string]$Settings.ai_api_key) -Model $model
  [void][IO.Directory]::CreateDirectory($extensions)

  $vsix = ''
  if ($ComponentMode -ne 'ide-only') {
    Write-EditorStatus 'Đang kiểm tra phiên bản Codex Extension mới nhất...'
    $allowExtRemote = (-not $isMockedFixtureRun) -or (-not [string]::IsNullOrWhiteSpace($env:EMTROLY_CODEX_OPENVSX_URL))
    $extTarget = Resolve-LatestCodexExtensionTarget -AllowRemote:$allowExtRemote
    $targetExtVer = $extTarget.Version
    $targetExtUrl = $extTarget.Url
    $targetExtHash = $extTarget.Hash

    $existingExtMatches = @(Get-ChildItem -LiteralPath $extensions -Directory -Filter 'openai.chatgpt-*' -ErrorAction SilentlyContinue | ForEach-Object {
      $mf = Join-Path $_.FullName 'package.json'
      $bx = Join-Path $_.FullName 'bin\windows-x86_64\codex.exe'
      if ((Test-Path -LiteralPath $mf -PathType Leaf) -and (Test-Path -LiteralPath $bx -PathType Leaf)) {
        try {
          $pk = Get-Content -LiteralPath $mf -Raw | ConvertFrom-Json
          if ($pk.publisher -eq 'openai' -and $pk.name -eq 'chatgpt' -and -not [string]::IsNullOrWhiteSpace([string]$pk.version)) {
            [pscustomobject]@{
              Dir     = $_.FullName
              Version = ([string]$pk.version).Trim()
              Codex   = $bx
            }
          }
        } catch { }
      }
    } | Where-Object { $null -ne $_ -and (Compare-CodexExtensionVersion -Current $_.Version -Target $targetExtVer) -ge 0 })

    if ($existingExtMatches.Count -gt 0) {
      $newestMatch = $existingExtMatches[0]
      foreach ($mItem in $existingExtMatches) {
        if ((Compare-CodexExtensionVersion -Current $mItem.Version -Target $newestMatch.Version) -gt 0) {
          $newestMatch = $mItem
        }
      }
      Repair-CodexExtensionCompatibility -ExtensionsRoot $extensions
      $extCmp = Compare-CodexExtensionVersion -Current $newestMatch.Version -Target $targetExtVer
      if ($extCmp -gt 0) {
        Write-EditorStatus "✓ Codex Extension trên máy (v$($newestMatch.Version)) cao hơn bản trong Em Trợ Lý (v$targetExtVer) — giữ nguyên không nâng cấp."
      } else {
        Write-EditorStatus "✓ Codex Extension đã cài sẵn phiên bản v$($newestMatch.Version) — giữ nguyên không cài lại."
      }
    } else {
      $vsix = Join-Path $base ('codex-' + $targetExtVer + '.vsix')
      if (-not (Test-Path -LiteralPath $vsix -PathType Leaf) -or (Get-FileHash -LiteralPath $vsix -Algorithm SHA256).Hash -ine $targetExtHash) {
        Write-EditorStatus "Đang tải Codex Extension v$targetExtVer mới nhất (khoảng 450 MB)..."
        $part = Join-Path $downloadDir 'codex.vsix'
        try {
          Get-VerifiedDownload -Url $targetExtUrl -Path $part -Hash $targetExtHash
        } catch {
          if ($targetExtUrl -match '^https://open-vsx\.org/api/(.+)/file/(.+)$') {
            $cdnMirrorUrl = "https://openvsx.eclipsecontent.org/$($Matches[1])/$($Matches[2])"
            Get-VerifiedDownload -Url $cdnMirrorUrl -Path $part -Hash $targetExtHash
          } else {
            throw
          }
        }
        Move-Item -LiteralPath $part -Destination $vsix -Force
      }
      $env:USERPROFILE = $userProfileRoot
      $env:APPDATA = $appDataRoaming
      $env:CODEX_HOME = $userCodexHome
      $env:OPENAI_API_KEY = $null
      $env:VSCODE_IPC_HOOK_CLI = $null
      $env:ELECTRON_RUN_AS_NODE = $null
      $env:NODE_OPTIONS = $null
      Write-EditorStatus "Đang cài Codex Extension v$targetExtVer vào Antigravity IDE chuẩn..."
      $cmd = Join-Path $env:SystemRoot 'System32\cmd.exe'
      $extLog = Join-Path $downloadDir 'ext-install.log'
      $cliArgs = '/d /v:off /s /c "chcp 65001 >nul && ' + (Quote-Cmd $editorCli) + ' --install-extension ' + (Quote-Cmd $vsix) + ' --force --do-not-include-pack-dependencies > ' + (Quote-Cmd $extLog) + ' 2>&1"'
      $extInstalledOk = $false
      for ($extAttempt = 1; $extAttempt -le 3; $extAttempt++) {
        if ((Invoke-HiddenProcess $cmd $cliArgs 900) -eq 0) {
          $extInstalledOk = $true
          break
        }
        if ($extAttempt -lt 3) {
          Start-Sleep -Seconds 3
        }
      }
      if (-not $extInstalledOk) { throw 'editor-extension-install-failed' }
      $installed = @(Get-ChildItem -LiteralPath $extensions -Directory -Filter 'openai.chatgpt-*' -ErrorAction SilentlyContinue | Where-Object {
        $manifest = Join-Path $_.FullName 'package.json'
        if (-not (Test-Path -LiteralPath $manifest)) { return $false }
        try {
          $package = Get-Content -LiteralPath $manifest -Raw | ConvertFrom-Json
          return $package.publisher -eq 'openai' -and $package.name -eq 'chatgpt' -and
            (Compare-CodexExtensionVersion -Current ([string]$package.version) -Target $targetExtVer) -ge 0
        } catch { return $false }
      })
      if ($installed.Count -lt 1) { throw 'editor-extension-verification-failed' }
      $keepExt = $installed | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
      foreach ($allExtDir in @(Get-ChildItem -LiteralPath $extensions -Directory -Filter 'openai.chatgpt-*' -ErrorAction SilentlyContinue)) {
        if ($allExtDir.FullName -cne $keepExt.FullName) {
          Remove-Item -LiteralPath $allExtDir.FullName -Recurse -Force -ErrorAction SilentlyContinue
        }
      }
      Repair-CodexExtensionCompatibility -ExtensionsRoot $extensions
      $codex = Join-Path $keepExt.FullName 'bin\windows-x86_64\codex.exe'
      if (-not (Test-Path -LiteralPath $codex -PathType Leaf)) { throw 'editor-codex-missing' }

      Write-EditorStatus 'Đang kiểm tra Codex và API bằng một yêu cầu thử...'
      $probeArgs = 'exec --skip-git-repo-check --sandbox read-only ' + (Quote-Cmd 'Reply with OK only.')
      $codexProbeOk = $false
      $codexProbeDelayMs = if ($env:TEST_FAIL_CODEX) { 100 } else { 2000 }
      for ($probeAttempt = 1; $probeAttempt -le 3; $probeAttempt++) {
        if ((Invoke-HiddenProcess $codex $probeArgs 180) -eq 0) {
          $codexProbeOk = $true
          break
        }
        if ($probeAttempt -lt 3) { Start-Sleep -Milliseconds ($codexProbeDelayMs * $probeAttempt) }
      }
      if (-not $codexProbeOk) { throw 'editor-codex-probe-failed' }

      Write-EditorStatus 'Đang kiểm tra kích hoạt Codex Extension trong Antigravity IDE...'
      $activationMarker = Join-Path $downloadDir 'activation.ok'
      $probeUserData = Join-Path $downloadDir 'probe-userdata'
      [void][IO.Directory]::CreateDirectory($probeUserData)
      $env:EMTROLY_CODEX_ACTIVATION_MARKER = $activationMarker
      $activationOk = $false
      $gpuFlagsList = @('--disable-gpu', '--disable-gpu --disable-software-rasterizer')
      for ($actAttempt = 0; $actAttempt -lt $gpuFlagsList.Count; $actAttempt++) {
        if (Test-Path -LiteralPath $activationMarker -PathType Leaf) {
          Remove-Item -LiteralPath $activationMarker -Force -ErrorAction SilentlyContinue
        }
        $activationArgs = $gpuFlagsList[$actAttempt] + ' --skip-welcome --disable-workspace-trust --user-data-dir ' + (Quote-Cmd $probeUserData) +
          ' --extensions-dir ' + (Quote-Cmd $extensions) + ' --extensionDevelopmentPath ' + (Quote-Cmd $activationProbe) +
          ' --extensionTestsPath ' + (Quote-Cmd $activationTest) + ' ' + (Quote-Cmd $downloadDir)
        if ((Invoke-HiddenProcess $editor $activationArgs 180) -eq 0 -and
            (Test-Path -LiteralPath $activationMarker -PathType Leaf) -and
            ([IO.File]::ReadAllText($activationMarker) -ceq 'ok')) {
          $activationOk = $true
          break
        }
        if ($actAttempt -lt ($gpuFlagsList.Count - 1)) { Start-Sleep -Seconds 2 }
      }
      if (-not $activationOk) { throw 'editor-activation-failed' }
    }
  }

  # Ensure standard OS Desktop shortcut 'Antigravity IDE.lnk' points directly to Antigravity IDE.exe (just like manual install)
  $shell = New-Object -ComObject WScript.Shell
  $shortcutValid = $false
  if (Test-Path -LiteralPath $shortcutPath -PathType Leaf) {
    try {
      $existingSc = $shell.CreateShortcut($shortcutPath)
      if ($existingSc.TargetPath -ieq $editor -and [string]::IsNullOrWhiteSpace([string]$existingSc.Arguments)) {
        $shortcutValid = $true
      }
    } catch { }
  }
  if (-not $shortcutValid) {
    $temporaryShortcut = Join-Path $downloadDir 'antigravity-ide.lnk'
    $shortcut = $shell.CreateShortcut($temporaryShortcut)
    $shortcut.TargetPath = $editor
    $shortcut.Arguments = ''
    $shortcut.WorkingDirectory = $appDir
    $shortcut.IconLocation = $editor + ',0'
    $shortcut.Description = 'Antigravity IDE'
    $shortcut.Save()
    $shortcutMoved = $false
    for ($scTry = 1; $scTry -le 3; $scTry++) {
      try {
        if (Test-Path -LiteralPath $shortcutPath) { Remove-Item -LiteralPath $shortcutPath -Force }
        [IO.File]::Move($temporaryShortcut, $shortcutPath)
        $shortcutMoved = $true
        break
      } catch {
        if ($scTry -lt 3) { Start-Sleep -Milliseconds (400 * $scTry) }
      }
    }
    if (-not $shortcutMoved -and $startMenuShortcutPath -and ($shortcutPath -ine $startMenuShortcutPath) -and $env:EMTROLY_DISABLE_STARTMENU_FALLBACK -ne '1' -and (Test-Path -LiteralPath (Split-Path -Parent $startMenuShortcutPath) -PathType Container)) {
      try {
        if (Test-Path -LiteralPath $startMenuShortcutPath) { Remove-Item -LiteralPath $startMenuShortcutPath -Force }
        [IO.File]::Move($temporaryShortcut, $startMenuShortcutPath)
        $shortcutPath = $startMenuShortcutPath
        $shortcutMoved = $true
      } catch { }
    }
    if (-not $shortcutMoved) { throw 'editor-shortcut-failed' }
    $saved = $shell.CreateShortcut($shortcutPath)
    $savedTargetNorm = if ($saved.TargetPath -and (Test-Path -LiteralPath $saved.TargetPath)) { (Get-Item -LiteralPath $saved.TargetPath).FullName } else { [string]$saved.TargetPath }
    $editorNorm = (Get-Item -LiteralPath $editor).FullName
    $savedWorkNorm = if ($saved.WorkingDirectory -and (Test-Path -LiteralPath $saved.WorkingDirectory)) { (Get-Item -LiteralPath $saved.WorkingDirectory).FullName.TrimEnd('\') } else { ([string]$saved.WorkingDirectory).TrimEnd('\') }
    $appDirNorm = (Get-Item -LiteralPath $appDir).FullName.TrimEnd('\')
    if ($savedTargetNorm -ine $editorNorm -or $savedWorkNorm -ine $appDirNorm) { throw 'editor-shortcut-failed' }
  }

  if ($ComponentMode -ne 'ide-only' -and $vsix -and (Test-Path -LiteralPath $vsix -PathType Leaf)) {
    Remove-Item -LiteralPath $vsix -Force -ErrorAction SilentlyContinue
  }
  $repoPayloadDir = Split-Path -Parent $PSScriptRoot
  $skillPackApply = if ($repoPayloadDir) { Join-Path $repoPayloadDir 'native\apply_skill_pack.py' } else { '' }
  if (-not $CheckOnly -and $skillPackApply -and (Test-Path -LiteralPath $skillPackApply -PathType Leaf)) {
    $pySkillExe = ''
    foreach ($depPyName in @('python313\python.exe', 'python312\python.exe')) {
      $depPy = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA ("MemberInstaller\dependencies\" + $depPyName) } else { '' }
      if ($depPy -and (Test-Path -LiteralPath $depPy -PathType Leaf)) {
        $pySkillExe = $depPy
        break
      }
    }
    if (-not $pySkillExe) {
      $sysPyCmd = @(Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue | Where-Object { $_.Source -and $_.Source -notlike '*\WindowsApps\*' } | Select-Object -First 1)
      if ($sysPyCmd.Count -gt 0) { $pySkillExe = $sysPyCmd[0].Source }
    }
    if ($pySkillExe) {
      try {
        & $pySkillExe -X utf8 $skillPackApply apply --home $userProfileRoot --pack customer-essential --sync-installed-packs *> $null
      } catch { }
    }
  }
} finally {
  $env:CODEX_HOME = $oldCodexHome
  $env:OPENAI_API_KEY = $oldApiKey
  $env:VSCODE_IPC_HOOK_CLI = $oldIpcHook
  $env:ELECTRON_RUN_AS_NODE = $oldElectronNode
  $env:NODE_OPTIONS = $oldNodeOptions
  $env:EMTROLY_CODEX_ACTIVATION_MARKER = $oldActivationMarker
  $env:USERPROFILE = $oldUserProfileEnv
  $env:APPDATA = $oldAppDataEnv
  if (Test-Path -LiteralPath $downloadDir) { Remove-Item -LiteralPath $downloadDir -Recurse -Force -ErrorAction SilentlyContinue }
}
