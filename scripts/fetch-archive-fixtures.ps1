$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$destination = Join-Path $root '.tools\obf-gate'
New-Item -ItemType Directory -Force $destination | Out-Null
$fixtures = @(
    @{
        Name = 'city01.obf'
        Url = 'https://raw.githubusercontent.com/osmandapp/OsmAnd-resources/d0ed5113a2a7b9eaebffa4d4f293e42f9819fba3/test-resources/approximation/city01.obf'
        Hash = 'F46AB85BA40133884F06A3D6E23E3D1D9D3C4A681D653B26AE1D8128862D26F6'
    },
    @{
        Name = 'monaco-shortbread-1.0.mbtiles'
        Url = 'https://download.geofabrik.de/europe/monaco-shortbread-1.0.mbtiles'
        Hash = 'FF9BDF13BCB9EBA44391FDDE9081836F34364342BA0E256FA2D620F78FDB4C4E'
    },
    @{
        Name = 'Monaco.obf.zip'
        Url = 'https://download.osmand.net/download?standard=yes&file=Monaco_europe_2.obf.zip'
        Hash = 'D28D897BF16EF68C9F791F874A61ED7B8F0646D62BE42869BD32380ED59BACAA'
    }
)
foreach ($fixture in $fixtures) {
    $target = Join-Path $destination $fixture.Name
    if (-not (Test-Path -LiteralPath $target)) {
        Invoke-WebRequest $fixture.Url -UseBasicParsing -TimeoutSec 120 -OutFile "$target.part"
        if ((Get-FileHash -LiteralPath "$target.part" -Algorithm SHA256).Hash -ne $fixture.Hash) {
            throw "Fixture changed upstream: $($fixture.Name). Review its provenance before updating the pinned hash."
        }
        Move-Item -LiteralPath "$target.part" -Destination $target
    }
    if ((Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -ne $fixture.Hash) {
        throw "Local fixture checksum mismatch: $($fixture.Name)"
    }
}
Expand-Archive -LiteralPath (Join-Path $destination 'Monaco.obf.zip') -DestinationPath (Join-Path $destination 'monaco') -Force
Write-Output 'Verified real archive fixtures. These explicit development downloads are not used by the application.'
