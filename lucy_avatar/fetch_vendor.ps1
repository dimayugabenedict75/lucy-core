# Builds the renderer files in web\vendor\ (they are embedded into the exe by `cargo build`).
#   1. Live2D Cubism 5 Core               -> web\vendor\live2dcubismcore.min.js   (download)
#   2. Live2D Cubism 5 Web Framework      -> renderer\framework\                  (download, tag below)
#   3. framework + renderer\src\engine.ts -> web\vendor\live2d-engine.js          (esbuild, needs Node.js 18+)
#
# Licences: the Cubism Core is Live2D's proprietary runtime
# (https://www.live2d.com/eula/live2d-proprietary-software-license-agreement_en.html);
# the Web Framework is under the Live2D Open Software License
# (https://www.live2d.com/eula/live2d-open-software-license-agreement_en.html).
# Running this script means you accept both.
param(
  [string]$FrameworkTag = '5-r.1',
  [switch]$Force
)
$ErrorActionPreference = 'Stop'
$root   = $PSScriptRoot
$vendor = Join-Path $root 'web\vendor'
$rdir   = Join-Path $root 'renderer'
$fw     = Join-Path $rdir 'framework'
New-Item -ItemType Directory -Force $vendor | Out-Null

# 1. Core
$core = Join-Path $vendor 'live2dcubismcore.min.js'
Invoke-WebRequest -Uri 'https://cubism.live2d.com/sdk-web/cubismcore/live2dcubismcore.min.js' -OutFile $core -UseBasicParsing
Write-Host ("ok  Cubism Core ({0:N0} bytes)" -f (Get-Item $core).Length)

# 2. Framework source
if ($Force -and (Test-Path $fw)) { Remove-Item -Recurse -Force $fw }
if (-not (Test-Path (Join-Path $fw 'src\live2dcubismframework.ts'))) {
  $zip = Join-Path $env:TEMP "CubismWebFramework-$FrameworkTag.zip"
  $url = "https://github.com/Live2D/CubismWebFramework/archive/refs/tags/$FrameworkTag.zip"
  Write-Host "downloading $url"
  Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
  $tmp = Join-Path $env:TEMP "cwf-$FrameworkTag"
  if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
  Expand-Archive -Path $zip -DestinationPath $tmp
  $inner = Get-ChildItem $tmp -Directory | Select-Object -First 1
  if (Test-Path $fw) { Remove-Item -Recurse -Force $fw }
  Move-Item $inner.FullName $fw
  Write-Host "ok  Cubism Web Framework $FrameworkTag"
} else {
  Write-Host "ok  Cubism Web Framework already in renderer\framework (use -Force to re-download)"
}

# 3. Bundle
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { throw 'Node.js (npm) is needed: https://nodejs.org' }
Push-Location $rdir
try {
  npm install --no-audit --no-fund
  if ($LASTEXITCODE -ne 0) { throw 'npm install failed' }
  npm run build
  if ($LASTEXITCODE -ne 0) { throw 'bundling failed' }
} finally { Pop-Location }
$eng = Join-Path $vendor 'live2d-engine.js'
Write-Host ("ok  live2d-engine.js ({0:N0} bytes)" -f (Get-Item $eng).Length)
Write-Host 'Done. Now run: cargo build --release'
