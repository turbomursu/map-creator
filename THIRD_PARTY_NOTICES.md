# Data and software notices

This project downloads dependencies for the user's own installation. Native executables/JVM packages and map datasets are not included in the installer ZIP. Review each dependency's installed license before redistributing binaries, bundles, tiles, or styles. Fieldwork 0.2 uses local Shortbread MBTiles and OsmAnd OBF; older generation components listed below remain only in historical source/tests.

| Component/data | License / source |
|---|---|
| OpenStreetMap | ODbL 1.0; https://www.openstreetmap.org/copyright and https://opendatacommons.org/licenses/odbl/ |
| Shortbread schema / Geofabrik vector tiles | Schema CC0-1.0 (https://shortbread-tiles.org/); map data ODbL 1.0; preserve archive attribution, author and license metadata. Fieldwork's inspection style is original code, not an upstream cartographic-style copy. |
| OsmAnd OBF / Java reader | Map data derived from OSM: ODbL 1.0 and source-specific notices; reader GPL-3.0-or-later with third-party exceptions. https://github.com/osmandapp/OsmAnd/blob/master/LICENSE and https://github.com/osmandapp/OsmAnd-tools/blob/master/LICENSE |
| Geofabrik extracts | OSM data licensing and provider notices; https://download.geofabrik.de/ |
| OpenMapTiles schema/profile | BSD-3-Clause / attribution requirements in upstream distribution; https://github.com/openmaptiles/planetiler-openmaptiles and https://github.com/openmaptiles/openmaptiles |
| Planetiler 0.10.2 | Apache-2.0 plus bundled dependency notices; https://github.com/onthegomap/planetiler/tree/v0.10.2 |
| Osmium Tool 1.19.1 | GPL-3.0-only; https://github.com/osmcode/osmium-tool; conda-forge package/build recipe: https://github.com/conda-forge/osmium-tool-feedstock |
| OpenJDK runtime | GPL-2.0 with Classpath Exception and bundled third-party notices; conda-forge OpenJDK package license files and https://github.com/conda-forge/openjdk-feedstock |
| Micromamba | BSD-3-Clause and linked dependency notices; https://github.com/mamba-org/mamba |
| Natural Earth | Public domain; https://www.naturalearthdata.com/about/terms-of-use/ |
| Lake centerlines | Upstream source/license notices; https://github.com/acalcutt/osm-lakelines |
| MapLibre GL JS | BSD-3-Clause; https://github.com/maplibre/maplibre-gl-js |
| TerraDraw and adapter | MIT; https://github.com/JamesLMilner/terra-draw |
| PMTiles | BSD-3-Clause; https://github.com/protomaps/PMTiles |
| React | MIT; https://github.com/facebook/react |
| FastAPI / Starlette | MIT / BSD-3-Clause; installed package licenses |
| Shapely / GEOS / PROJ | BSD-3-Clause / LGPL-2.1 / MIT; installed wheel and library notices |

Every map must retain visible OpenStreetMap contributor attribution and applicable source/provider attribution. Shortbread output preserves the archive's metadata and MVT bytes; OBF overlays identify OsmAnd/OSM and retain source provenance. The exported manifest includes selected source metadata and SHA-256. Imported files may have additional licensing/attribution requirements; users must verify their right to share them. ODbL obligations for sharing databases/derived databases are distinct from produced-work attribution; an archive export does not waive them.

The bundled overview `web\public\world.geojson` is Natural Earth's public-domain 1:110m land data from commit `ca96624a56bd078437bca8184e78163e5039ad19` of `nvkelso/natural-earth-vector`, with SHA-256 `9e0729ee253ca7d7a5c4ae9395fb1902264c5377c52e224d13dd85010e2835d9`.

Native conda packages are locked to their exact package URLs and hashes in `tools\win-64.lock`. Their installed `info`/license records and upstream feedstock recipes provide dependency notices and source/build references. The online installer ZIP includes the prebuilt web application and its production dependency license texts in `THIRD_PARTY_LICENSES.txt`; it downloads native binaries from upstream during installation rather than redistributing them. Any future offline native bundle must include all notices and fulfill applicable source-offer/source-availability obligations, particularly for Osmium and the JVM.

The separate CLI adapter `tiles\ObfReader.java` is licensed GPL-3.0-or-later; its source and full license (`tools\licenses\ObfReader-GPL-3.0.txt`) are included in the package. It uses the official dated `OsmAndMapCreator-2025-06-01.zip`, SHA-256 `88abb8bfde35b9b884d35f8b462eab52a1df36c9c84938e216a13c049034f800`. Setup downloads that distribution for the user's installation; Fieldwork does not redistribute its Java binaries, artwork, UI or fonts. Upstream source/build projects are https://github.com/osmandapp/OsmAnd, https://github.com/osmandapp/OsmAnd-tools and https://github.com/osmandapp/OsmAnd-resources. Their licenses/exceptions apply to their contents; do not treat all upstream resources as freely reusable artwork.

Explicit developer fixtures are fetched by `scripts\fetch-archive-fixtures.ps1`, not by the application. The checked Monaco Shortbread archive is from https://download.geofabrik.de/europe/monaco-shortbread-1.0.mbtiles (OpenStreetMap contributors / Geofabrik, ODbL 1.0), SHA-256 `ff9bdf13bcb9eba44391fdde9081836f34364342ba0e256fa2d620f78fdb4c4e`. The Monaco OBF is from OsmAnd's standard map download (2026-11 snapshot), uncompressed SHA-256 `82dd542066c32032cda3dc856d31108ceb138a4459c3dbe4134bef89d20bf266`; the ZIP checksum is pinned in the script. `city01.obf` is OsmAnd-resources' real small test map at commit `d0ed5113a2a7b9eaebffa4d4f293e42f9819fba3`, SHA-256 `f46ab85ba40133884f06a3d6e23e3d1d9d3c4a681d653b26ae1d8128862d26f6`. Fixtures are not bundled or relabeled synthetic data. Rolling provider URLs may change: a checksum mismatch requires deliberate provenance review rather than silently accepting replacement data.
