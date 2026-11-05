import gzip
import json
import logging
import math
import os
import shutil
import sqlite3
import time
import zipfile
from contextlib import closing, contextmanager
from pathlib import Path

import mapbox_vector_tile
from google.protobuf.message import DecodeError
from shapely import make_valid
from shapely.geometry import box, mapping, shape
from shapely.validation import explain_validity

from app.artifacts import checksum
from app.geometry import normalize_region
from app.process import Cancelled, run_native

LOGGER = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[2]
SHORTBREAD_LAYERS = {
    "ocean", "water_polygons", "water_polygons_labels", "water_lines", "water_lines_labels",
    "dam_lines", "dam_polygons", "pier_lines", "pier_polygons", "bridges", "street_polygons",
    "streets_polygons_labels", "streets", "streets_lowzoom", "streets_mediumzoom", "street_labels",
    "street_labels_points", "aerialways", "ferries", "boundaries", "boundary_labels", "buildings",
    "land", "sites", "pois", "place_labels", "addresses", "public_transport",
}
TILE_WARNING = ("Base exports copy whole intersecting tiles, including features outside the selection "
                "and across holes. No exact base-feature clipping or new tile generation is performed.")
OBF_WARNING = ("OBF support reads only version-2 map-index objects at the selected OBF detail zoom. "
               "Separate POI, routing, address, transport, elevation and rendering indexes are not "
               "displayed or exported. Generalized geometry and retained tags are not original OSM. "
               "Closed ways without an encoded area flag remain lines; no inferred polygons. "
               "Invalid quantized geometries are made valid with original coordinates/reason retained "
               "in feature properties and repairs counted in provenance.")
ATTRIBUTION = "© OpenStreetMap contributors (ODbL 1.0)"


def unchanged(source):
    path = Path(source["local_path"])
    stat = path.stat()
    if (stat.st_size, stat.st_mtime_ns) != (source["size"], source["mtime_ns"]):
        raise ValueError(f"Local file changed: {source['name']}. Import it again after closing writers.")
    if source["kind"] == "base" and any(
        Path(str(path) + suffix).exists() for suffix in ("-wal", "-journal")
    ):
        raise ValueError("Close the MBTiles writer and checkpoint its WAL/journal before importing.")
    return path


@contextmanager
def read_database(path):
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=5)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        yield db


def tile_bounds(z, x, y):
    n = 1 << z

    def lat(value):
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * value / n))))

    return x / n * 360 - 180, lat(y + 1), (x + 1) / n * 360 - 180, lat(y)


def tile_range(bounds, zoom):
    west, south, east, north = bounds
    n = 1 << zoom

    def x(lon):
        return min(n - 1, max(0, math.floor((lon + 180) / 360 * n)))

    def y(lat):
        return min(n - 1, max(0, math.floor(
            (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)))

    return x(west), x(east), y(north), y(south)


def inspect_mbtiles(source):
    path = unchanged(source)
    if path.suffix.lower() not in {".mbt", ".mbtiles"}:
        raise ValueError("Choose .mbtiles or .mbt containing a SQLite MBTiles vector archive.")
    try:
        with read_database(path) as db:
            metadata = dict(db.execute("SELECT name,value FROM metadata"))
            if metadata.get("format") != "pbf":
                raise ValueError("Only vector PBF MBTiles are supported, not raster archives.")
            if "shortbread" not in metadata.get("name", "").lower():
                raise ValueError("Archive metadata must identify the Shortbread schema by name.")
            if metadata.get("version") != "1.0":
                raise ValueError("Only Shortbread schema version 1.0 is supported.")
            layers = json.loads(metadata["json"])["vector_layers"]
            ids = [layer["id"] for layer in layers]
            if not ids or len(ids) != len(set(ids)) or set(ids) - SHORTBREAD_LAYERS:
                raise ValueError("Unsupported or duplicate Shortbread vector layer IDs.")
            bounds = [float(value) for value in metadata["bounds"].split(",")]
            if len(bounds) != 4 or not (
                -180 <= bounds[0] < bounds[2] <= 180 and -85.051129 <= bounds[1] < bounds[3] <= 85.051129
            ):
                raise ValueError("MBTiles must declare valid non-wrapping Mercator bounds.")
            minimum, maximum = int(metadata["minzoom"]), int(metadata["maxzoom"])
            if not 0 <= minimum <= maximum <= 14:
                raise ValueError("Shortbread zooms must be between 0 and 14.")
            actual = db.execute("SELECT min(zoom_level),max(zoom_level) FROM tiles").fetchone()
            if actual != (minimum, maximum):
                raise ValueError("MBTiles zoom metadata does not match stored tiles.")
            samples = db.execute("""SELECT zoom_level,tile_column,tile_row,tile_data FROM tiles
                                  WHERE zoom_level=? LIMIT 8""", (maximum,)).fetchall()
            if not samples:
                raise ValueError("MBTiles contains no tiles.")
            for z, x, row, data in samples:
                if not 0 <= x < (1 << z) or not 0 <= row < (1 << z):
                    raise ValueError("Invalid MBTiles TMS tile coordinates.")
                decoded = mapbox_vector_tile.decode(gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data)
                if not decoded or set(decoded) - set(ids):
                    raise ValueError("Tile layers do not match the declared Shortbread schema.")
    except (sqlite3.Error, KeyError, TypeError, json.JSONDecodeError, DecodeError,
            gzip.BadGzipFile, EOFError) as error:
        raise ValueError(f"Invalid Shortbread MBTiles: {error}") from error
    unchanged(source)
    return {"metadata": metadata, "layers": ids, "bounds": bounds,
            "minzoom": minimum, "maxzoom": maximum, "schema": "Shortbread 1.0",
            "attribution": metadata.get("attribution") or
                f"{ATTRIBUTION}; {metadata.get('author', 'Shortbread')}",
            "warnings": [TILE_WARNING]}


def obf_read(source, tools, directory, *, bounds=None, zoom=15, cancelled=lambda: False, log=LOGGER.info):
    path = unchanged(source)
    config = {"input": str(path)}
    if bounds is not None:
        config.update(output=str(directory / "objects.ndjson"), bounds=list(bounds), zoom=zoom)
    request = directory / "obf-request.json"
    request.write_text(json.dumps(config), encoding="utf-8")
    started = time.monotonic()

    def bounded():
        if time.monotonic() - started > (300 if bounds is not None else 60):
            raise ValueError("OBF reader time limit exceeded. Select a smaller region or another file.")
        return cancelled()

    binary = tools / "runtime" / "Library" / "bin"
    env = {**os.environ, "PATH": str(binary) + os.pathsep + os.environ.get("PATH", "")}
    try:
        info = json.loads(run_native([
            str(binary / "java.exe"), "-Xmx1g", "-Dfile.encoding=UTF-8",
            "-Dhttp.proxyHost=127.0.0.1", "-Dhttp.proxyPort=9",
            "-Dhttps.proxyHost=127.0.0.1", "-Dhttps.proxyPort=9",
            "-cp", str(tools / "osmand" / "lib" / "*"),
            str(ROOT / "tiles" / "ObfReader.java"), request.name,
        ], directory, env, bounded, log))
    except RuntimeError as error:
        raise ValueError("OBF decoding failed. See job/server logs for the reader error. "
                         "Only supported version-2 map indexes can be read.") from error
    unchanged(source)
    return info


def inspect_obf(source, tools, directory):
    info = obf_read(source, tools, directory)
    bounds = [level["bounds"] for index in info["indexes"] for level in index["levels"]]
    if not bounds:
        raise ValueError("OBF has no map-index bounds.")
    return {**info, "bounds": [min(b[0] for b in bounds), min(b[1] for b in bounds),
                              max(b[2] for b in bounds), max(b[3] for b in bounds)],
            "warnings": [OBF_WARNING], "attribution": f"{ATTRIBUTION}; OsmAnd map data"}


def read_tile(path, z, x, y):
    with read_database(path) as db:
        row = db.execute("""SELECT tile_data FROM tiles
                            WHERE zoom_level=? AND tile_column=? AND tile_row=?""",
                         (z, x, (1 << z) - 1 - y)).fetchone()
    return row[0] if row else None


def export_disk_required(source, region, minimum, maximum):
    estimate = 0
    with read_database(unchanged(source)) as db:
        for zoom in range(minimum, maximum + 1):
            left, right, top, bottom = tile_range(region.bounds, zoom)
            count, size = db.execute("""SELECT count(*),coalesce(sum(length(tile_data)),0)
                FROM tiles WHERE zoom_level=? AND tile_column BETWEEN ? AND ?
                AND tile_row BETWEEN ? AND ?""",
                (zoom, left, right, (1 << zoom) - 1 - bottom, (1 << zoom) - 1 - top)).fetchone()
            estimate += size + count * 4096
    unchanged(source)
    return estimate * 3 + 300 * 1024 ** 2


class ArchivePipeline:
    def __init__(self, store, tools):
        self.store, self.tools = store, tools
        self.repairs = 0

    def check(self, job_id):
        if self.store.cancelled(job_id):
            raise Cancelled("Cancelled by user.")
        if shutil.disk_usage(self.store.root).free < 100 * 1024 ** 2:
            raise ValueError("Less than 100 MiB disk space remains. Export stopped.")
        return False

    def execute(self, job):
        job_id, spec, plan = job["id"], job["spec"], job["plan"]
        directory = self.store.directory(job_id)
        scratch = directory / "scratch"
        scratch.mkdir(exist_ok=True)
        check = lambda: self.check(job_id)
        try:
            check()
            region = normalize_region(spec["geometry"])
            base, *overlays = plan["sources"]
            for source in plan["sources"]:
                unchanged(source)
            self.store.update(job_id, "extracting")
            bounds = self.copy_tiles(base, scratch / "map.mbtiles", region, spec, check)
            self.store.update(job_id, "decoding")
            feature_count = self.copy_overlays(overlays, scratch, region, spec["obf_zoom"], check,
                                              lambda line: self.store.event(job_id, "decoding", line))
            self.store.update(job_id, "verifying")
            provenance = []
            for source in plan["sources"]:
                digest = checksum(unchanged(source), check)
                unchanged(source)
                provenance.append({key: value for key, value in source.items() if key != "local_path"}
                                  | {"sha256": digest})
            manifest = {
                "name": spec["name"], "selection": mapping(region), "base_bounds": bounds,
                "schema": "Shortbread 1.0", "obf_detail_zoom": spec["obf_zoom"],
                "obf_features": feature_count, "sources": provenance,
                "obf_geometry_repairs": self.repairs,
                "limitations": [TILE_WARNING, OBF_WARNING],
                "attribution": [source["attribution"] for source in plan["sources"]],
                "obf_reader": "OsmAndMapCreator-2025-06-01; GPL-3.0-or-later CLI",
            }
            (scratch / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            (scratch / "selection.geojson").write_text(json.dumps(mapping(region)), encoding="utf-8")
            with zipfile.ZipFile(scratch / "map.zip", "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for name in ("map.mbtiles", "overlay.geojson", "manifest.json", "selection.geojson"):
                    with (scratch / name).open("rb") as source, archive.open(name, "w", force_zip64=True) as target:
                        for chunk in iter(lambda: source.read(1024 * 1024), b""):
                            check()
                            target.write(chunk)
            check()
            for name in ("map.zip", "map.mbtiles", "overlay.geojson", "manifest.json"):
                (scratch / name).replace(directory / name)
            shutil.rmtree(scratch)
            self.store.update(job_id, "ready")
        except Cancelled as error:
            self.store.update(job_id, "cancelled", str(error))
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
            LOGGER.exception("Archive job %s failed", job_id)
            self.store.update(job_id, "failed", str(error))

    def copy_tiles(self, source, output, region, spec, check):
        count = 0
        extent = [180., 90., -180., -90.]
        with read_database(unchanged(source)) as db, closing(sqlite3.connect(output)) as target:
            target.executescript("""
                CREATE TABLE metadata(name TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE tiles(zoom_level INTEGER,tile_column INTEGER,tile_row INTEGER,tile_data BLOB,
                                   PRIMARY KEY(zoom_level,tile_column,tile_row));
            """)
            parts = list(region.geoms) if region.geom_type == "MultiPolygon" else [region]
            for z in range(spec["minzoom"], spec["maxzoom"] + 1):
                seen = set()
                for part in parts:
                    left, right, top, bottom = tile_range(part.bounds, z)
                    for x, row, data in db.execute("""SELECT tile_column,tile_row,tile_data FROM tiles
                        WHERE zoom_level=? AND tile_column BETWEEN ? AND ? AND tile_row BETWEEN ? AND ?""",
                        (z, left, right, (1 << z) - 1 - bottom, (1 << z) - 1 - top)):
                        check()
                        if (x, row) in seen:
                            continue
                        seen.add((x, row))
                        bounds = tile_bounds(z, x, (1 << z) - 1 - row)
                        if not region.intersection(box(*bounds)).area:
                            continue
                        target.execute("INSERT INTO tiles VALUES (?,?,?,?)", (z, x, row, data))
                        count += 1
                        extent = [min(extent[0], bounds[0]), min(extent[1], bounds[1]),
                                  max(extent[2], bounds[2]), max(extent[3], bounds[3])]
            if not count:
                raise ValueError("No base tiles intersect the selection at these zooms.")
            metadata = dict(db.execute("SELECT name,value FROM metadata"))
            actual = target.execute("SELECT min(zoom_level),max(zoom_level) FROM tiles").fetchone()
            metadata.update(bounds=",".join(str(v) for v in extent), minzoom=str(actual[0]),
                            maxzoom=str(actual[1]), attribution=source["attribution"])
            metadata.pop("center", None)
            metadata["description"] = TILE_WARNING
            target.executemany("INSERT INTO metadata VALUES (?,?)", metadata.items())
            target.commit()
        unchanged(source)
        return extent

    def copy_overlays(self, sources, directory, region, zoom, check, log):
        total = 0
        self.repairs = 0
        with (directory / "overlay.geojson").open("w", encoding="utf-8") as output:
            output.write('{"type":"FeatureCollection","features":[')
            for source in sources:
                before = total
                obf_read(source, self.tools, directory, bounds=region.bounds, zoom=zoom,
                         cancelled=check, log=log)
                seen = set()
                with (directory / "objects.ndjson").open(encoding="utf-8") as decoded:
                    for line in decoded:
                        check()
                        feature = json.loads(line)
                        key = json.dumps(feature, sort_keys=True)
                        if key in seen:
                            continue
                        seen.add(key)
                        geometry = shape(feature["geometry"])
                        if not geometry.is_valid:
                            feature["properties"]["_obf_original_geometry"] = json.dumps(feature["geometry"])
                            feature["properties"]["_obf_geometry_repaired"] = explain_validity(geometry)
                            geometry = make_valid(geometry)
                            if geometry.is_empty or not geometry.is_valid:
                                raise ValueError("OBF geometry could not be made valid without losing it.")
                            self.repairs += 1
                            log(f"Repaired OBF object {feature['properties']['_obf_id']}: "
                                f"{feature['properties']['_obf_geometry_repaired']}")
                        clipped = geometry.intersection(region)
                        if clipped.is_empty:
                            continue
                        feature["geometry"] = mapping(clipped)
                        feature["properties"]["_obf_source"] = source["name"]
                        if total:
                            output.write(",")
                        output.write(json.dumps(feature))
                        total += 1
                        if total > 250_000 or output.tell() > 100 * 1024 ** 2:
                            raise ValueError("Overlay exceeds 250000 features or 100 MiB. Select a smaller region.")
                if total == before:
                    raise ValueError(f"No map features intersect the region from {source['name']} at detail zoom {zoom}. "
                                     "Choose a covered region/detail level or remove this overlay.")
            output.write("]}")
        return total
