param([switch]$RuntimeOnly)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$tools = Join-Path $root '.tools'
New-Item -ItemType Directory -Force $tools | Out-Null
$mamba = Join-Path $tools 'micromamba.exe'
if (-not (Test-Path $mamba)) {
    Invoke-WebRequest 'https://github.com/mamba-org/micromamba-releases/releases/download/2.10.0-0/micromamba-win-64.exe' -UseBasicParsing -TimeoutSec 120 -OutFile "$mamba.part"
    if ((Get-FileHash "$mamba.part" -Algorithm SHA256).Hash -ne 'F8B4284BD4EB1134122EAF93B3EA6C7BE567E596DE5829E1A6F478E34E41974A') {
        throw 'Micromamba checksum mismatch'
    }
    Move-Item "$mamba.part" $mamba
}
$env:MAMBA_ROOT_PREFIX = Join-Path $tools 'mamba'
$operation = if (Test-Path (Join-Path $tools 'runtime\conda-meta')) { 'install' } else { 'create' }
& $mamba $operation --yes --prefix (Join-Path $tools 'runtime') --file (Join-Path $root 'tools\win-64.lock')
if ($LASTEXITCODE -ne 0) { throw 'Native dependency installation failed' }
$osmand = Join-Path $tools 'osmand'
$source = Join-Path $tools 'OsmAndMapCreator-2025-06-01.zip'
if (-not (Test-Path $source)) {
    Invoke-WebRequest 'https://download.osmand.net/latest-night-build/test/OsmAndMapCreator-2025-06-01.zip' -UseBasicParsing -TimeoutSec 600 -OutFile "$source.part"
    if ((Get-FileHash "$source.part" -Algorithm SHA256).Hash -ne '88ABB8BFDE35B9B884D35F8B462EAB52A1DF36C9C84938E216A13C049034F800') {
        throw 'OsmAnd tools checksum mismatch'
    }
    Move-Item "$source.part" $source
}
if ((Get-FileHash $source -Algorithm SHA256).Hash -ne '88ABB8BFDE35B9B884D35F8B462EAB52A1DF36C9C84938E216A13C049034F800') {
    throw 'Existing OsmAnd tools ZIP checksum mismatch. Remove it and run bootstrap again.'
}
New-Item -ItemType Directory -Force $osmand | Out-Null
Expand-Archive -LiteralPath $source -DestinationPath $osmand -Force
& $mamba run --prefix (Join-Path $tools 'runtime') java -version
if ($LASTEXITCODE -ne 0) { throw 'Native Java startup failed' }
$package = if ($RuntimeOnly) { $root } else { "$root[test]" }
& (Join-Path $tools 'runtime\python.exe') -m pip install -e $package -c (Join-Path $root 'tools\python.lock')
if ($LASTEXITCODE -ne 0) { throw 'Python dependency installation failed' }
if ($RuntimeOnly) {
    if (-not (Test-Path (Join-Path $root 'web\dist\index.html'))) { throw 'Packaged UI is missing.' }
    return
}
Push-Location (Join-Path $root 'web')
try {
    & npm ci --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed' }
    & npm run build
    if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed' }
} finally {
    Pop-Location
}
