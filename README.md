# Fieldwork

A native Windows, locally hosted workspace for **local Shortbread 1.0 vector MBTiles** and **OsmAnd OBF map-index features**. Open an existing map, select a region, preview additional decoded features, and export a region package. No Docker, WSL, cloud map services, external map-data downloads, glyph services or raw OSM generation are required.

## Install and run

Extract the Fieldwork 0.2.0 Windows ZIP and run `Install.cmd`. Setup prompts for separate application and map-data directories. Defaults are `%LOCALAPPDATA%\Fieldwork` and `%LOCALAPPDATA%\MapCreator`; explicit `-InstallDirectory`, `-DataDirectory`, `-NonInteractive` and `-NoShortcuts` parameters are supported. Application paths must be ASCII; data directories and source filenames can be Unicode. Launch from the Start menu and keep the server terminal open.

**Setup still needs internet.** The ZIP includes the prebuilt UI and source, not a fully offline runtime. Setup downloads pinned Python/OpenJDK and dated official OsmAnd Java tools, then installs Python dependencies. It no longer downloads Osmium or Planetiler. It never downloads map datasets. Existing runtimes may retain old components until their old installation is uninstalled.

For development, with 64-bit Windows, PowerShell and Node.js 22+/npm:

```powershell
.\scripts\bootstrap.ps1
.\scripts\start.ps1
```

The app listens only at `http://127.0.0.1:8765`. `MAP_CREATOR_DATA` overrides the installation's saved directory; `scripts\start.ps1 -Port 8766 -NoBrowser` selects another port. One worker owns a data directory. Closing the app interrupts work explicitly; completed exports and history persist.

Uninstall uses file/hash ownership and preserves map data, modified files and user-added files. Do not remove your old installation until data is backed up. See `installer\INSTALL.txt` for upgrade/uninstall details.

## Local workflow

1. **Open Shortbread MBTiles.** `.mbtiles` and `.mbt` are accepted only when they are real SQLite vector MBTiles. The archive must identify Shortbread by name and declare schema version `1.0`, supported vector layers, geographic bounds and zooms 0–14. Metadata and actual tile samples are checked; renaming an arbitrary database is not format conversion. One base archive is used per workspace.
2. The real local tiles appear immediately with the bundled Shortbread inspection style. Labels are rasterized from local system fonts (Segoe UI on Windows); no font/sprite/tile URLs leave the local app. Available glyphs depend on installed Windows fonts.
3. Optionally **add local `.obf` files**. Import checks OBF version and map-index bounds. Select overlays and a detail zoom independently of the MBTiles export zooms. Detail zoom 15 normally selects detailed OsmAnd map objects; the chosen file must contain an applicable map level.
4. Draw a rectangle/polygon, edit a drawn polygon, or import GeoJSON Polygon/MultiPolygon, including holes. The base's declared extent is the initial region. Review the coverage, disk estimate and limitations. The estimate uses stored tiles inside the region's bounding box at selected zooms, not the size of the original archive; holes and sparse multipolygons can make it conservative.
5. **Build region workspace.** A durable worker copies the intersecting base tiles and decodes/clips OBF geometry. Progress and errors are recorded; cancellation terminates only owned processes. Preview the actual exported base tiles with magenta OBF features, inspect clicked attributes, and toggle the overlay.
6. Export a ZIP containing `map.mbtiles`, `overlay.geojson`, `selection.geojson` and `manifest.json`. MBTiles, overlay GeoJSON and provenance can also be saved individually. An empty overlay FeatureCollection is intentional only when no OBF source was selected; a selected OBF with no intersecting supported features fails explicitly.

## What export means

**Base map: tile-level extraction, not exact feature clipping.** Original MVT bytes, layers, attributes and compression are preserved. Every stored tile intersecting the selection is copied; that tile can contain features outside the polygon or inside its holes. No detail can be created beyond the source archive. Output bounds describe the copied tiles, while the exact selection is retained separately. Declared archive bounds do not prove all tiles are present. Antimeridian-spanning base archives are currently rejected rather than misinterpreted.

**OBF overlay: decoded map-index geometry clipped to the selected polygon.** The official OsmAnd Java reader decodes points, lines, explicitly encoded areas/holes, type/additional-type dictionaries and names. IDs are retained as strings with source/index provenance, not claimed to reconstruct original OSM IDs. Geometry is already generalized for the selected OBF detail level. Closed ways without an encoded area flag remain lines; Fieldwork does not infer polygon semantics from a building tag.

Quantization can produce invalid/degenerate geometry in real OBF files. GEOS `make_valid` repairs it before intersection. Repaired features retain `_obf_original_geometry` and `_obf_geometry_repaired` properties; logs and the manifest report repairs. Unrepairable geometry fails the job, not silently disappears. Identical duplicate objects are deduplicated, but separate fragments sharing an OBF ID are retained.

Convenient flattened tag/name properties are accompanied by `_obf_dictionary`, retaining every decoded type, additional type and name entry even when dictionary entries share a tag.

**Not supported:** separate OBF POI, routing, address, transport, elevation/contour and rendering-rule indexes; routing-only/POI-only OBFs; arbitrary MBTiles schemas; raster archives; OBF writing; OBF-to-original-OSM reconstruction; PMTiles generation; raw `.osm.pbf` generation. A feature found only in an unsupported OBF index will not appear. These limits appear in review and exported provenance. OBF map objects can include POI-like points, but this is not support for the separate POI index.

The overlay is limited to 250,000 decoded map objects / 100 MiB GeoJSON, 1 GiB Java heap and a five-minute per-source decode budget. Header inspection has a one-minute budget. Choose a smaller region when a limit is reached. Representative country-scale performance/memory calibration remains outstanding.

## Architecture and input safety

React/MapLibre/TerraDraw -> same-origin FastAPI -> read-only SQLite local tile serving -> SQLite job queue -> separate Python worker -> transactional tile extraction + separate Java OBF reader -> clipped GeoJSON/MBTiles/ZIP -> atomic ready-state publication.

Original files are never written. SQLite is opened read-only in a transaction; active WAL/journal files are rejected. Source size/mtime is checked around processing and SHA-256 recorded in provenance. OBF reads are also checked for source changes. Keep source files closed in other editors while processing. Inputs are not copied wholesale or merged; only selected tiles and decoded region objects are written. No hard links, source mutation or pretend format registration is used.

The GPL-3.0-or-later adapter `tiles\ObfReader.java` is a separate CLI using the dated official `OsmAndMapCreator-2025-06-01` Java distribution (SHA-256 in `scripts\bootstrap.ps1`). It does not launch OsmAnd UI, native rendering or Docker. Its license is included in `tools\licenses\ObfReader-GPL-3.0.txt`; upstream software/data notices and source links are in `THIRD_PARTY_NOTICES.md`. The online installer downloads the upstream runtime rather than bundling it.

Previous raw-OSM jobs are not regenerated. Their completed PMTiles/MBTiles remain downloadable from legacy history; old queued jobs fail with a migration explanation. Existing map data is not deleted. Historical generation modules and their regression fixtures remain in source for compatibility/reference but are not the 0.2 runtime workflow.

## Validation and fixture provenance

Real native Windows validation uses Geofabrik's Monaco Shortbread 1.0 MBTiles, OsmAnd's Monaco OBF, and OsmAnd-resources' small `city01.obf`. External Python sockets/HTTP are blocked during backend import-through-export tests; the Java adapter forces HTTP(S) to an unreachable loopback proxy. Browser tests reject all external requests and require **actual rendered base and overlay features**, not just successful HTTP responses.

Fetch the explicit development fixtures (not application map-data loading), then test:

```powershell
.\scripts\fetch-archive-fixtures.ps1
.\.tools\runtime\python.exe -m pytest -q
.\.tools\runtime\python.exe -m ruff check backend
npm --prefix web test
npm --prefix web run build
.\scripts\build-installer.ps1
```

Native legacy tests additionally require the old developer runtime and `scripts\test-native.ps1`; otherwise they are explicitly skipped. Legacy generation needs at least 2 GiB available RAM for its minimum JVM budget and reserve. New archive tests require the explicit real fixtures and native OBF tools.

Browser verification uses a dedicated data directory:

```powershell
$env:MAP_CREATOR_DATA = "$PWD\.tools\archive-browser"
.\scripts\seed-archives.ps1
.\scripts\start.ps1 -NoBrowser
```

In another terminal:

```powershell
$env:PLAYWRIGHT_BROWSERS_PATH = "$PWD\.tools\playwright"
Set-Location web
npm exec -- playwright test --reporter=line
```

The browser test replaces only the OS picker boundary with registered real archives; import decoding is independently exercised through the real backend picker/header path. Tests and installer checks are not a certification of all OBF variants or country-sized datasets. Never expose the local API to a LAN/public interface.
