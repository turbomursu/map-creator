import gzip
import hashlib
import json
import shutil
import socket
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import httpx
import mapbox_vector_tile
import pytest
from app.archives import (
    ArchivePipeline,
    export_disk_required,
    inspect_mbtiles,
    inspect_obf,
    tile_bounds,
    unchanged,
)
from app.main import create_app
from app.store import Store
from fastapi.testclient import TestClient
from shapely.geometry import box, mapping, shape

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / ".tools" / "obf-gate"
BASE = FIXTURES / "monaco-shortbread-1.0.mbtiles"
OBF = FIXTURES / "monaco" / "Monaco_europe_2.obf"
TOOLS = ROOT / ".tools"


def source(path, kind):
    stat = path.stat()
    return {"id": kind, "kind": kind, "name": path.name, "local_path": str(path),
            "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


@pytest.fixture
def offline(monkeypatch):
    connect = socket.socket.connect

    def blocked(*args, **kwargs):
        raise AssertionError("External network is blocked")

    def local(sock, address):
        if address[0] not in {"127.0.0.1", "::1"}:
            blocked()
        return connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", local)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", blocked)


@pytest.mark.skipif(not BASE.exists() or not OBF.exists(), reason="Fetch real archive fixtures first")
def test_real_archive_import_decode_export_offline(tmp_path, monkeypatch, offline):
    import tkinter
    from tkinter import filedialog

    original_hashes = [hashlib.sha256(path.read_bytes()).hexdigest() for path in (BASE, OBF)]
    monkeypatch.setattr(tkinter, "Tk", Mock())
    chosen = iter([[str(BASE)], [str(OBF)]])
    monkeypatch.setattr(filedialog, "askopenfilenames", lambda **kwargs: next(chosen))
    app = create_app(tmp_path, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        client.headers["x-map-token"] = client.get("/api/session").json()["token"]
        base = client.post("/api/library/import/base")
        assert base.status_code == 200, base.text
        base = base.json()[0]
        assert base["schema"] == "Shortbread 1.0"
        overlay = client.post("/api/library/import/obf")
        assert overlay.status_code == 200, overlay.text
        overlay = overlay.json()[0]
        assert overlay["version"] == 2 and overlay["indexes"]
        geometry = mapping(box(7.419, 43.732, 7.425, 43.737))
        spec = {"name": "Real Monaco region", "base": base["id"], "overlays": [overlay["id"]],
                "geometry": geometry, "minzoom": 13, "maxzoom": 14, "obf_zoom": 15}
        review = client.post("/api/library/review", json=spec)
        assert review.status_code == 200, review.text
        reviewed = review.json()
        assert not reviewed["errors"]
        assert any("whole intersecting tiles" in warning for warning in reviewed["warnings"])
        created = client.post("/api/library/exports", json={"spec": spec, "review_id": reviewed["review_id"]})
        assert created.status_code == 201, created.text
        job_id = created.json()["id"]
        pipeline = ArchivePipeline(app.state.store, TOOLS)
        pipeline.execute(app.state.store.claim())
        job = app.state.store.get(job_id)
        assert job["state"] == "ready", job["error"]
        data = client.get(f"/api/library/exports/{job_id}/overlay.geojson")
        assert data.status_code == 200
        features = data.json()["features"]
        assert features
        selection = shape(geometry)
        assert all(selection.covers(shape(feature["geometry"])) for feature in features)
        assert all("_obf_id" in feature["properties"] for feature in features)
        assert all("_obf_dictionary" in feature["properties"] for feature in features)
        assert any("name" in feature["properties"] for feature in features)
        manifest = client.get(f"/api/jobs/{job_id}/manifest").json()
        assert manifest["obf_features"] == len(features)
        assert all(item["sha256"] for item in manifest["sources"])
        output = app.state.store.directory(job_id)
        with zipfile.ZipFile(output / "map.zip") as archive:
            assert set(archive.namelist()) == {"map.mbtiles", "overlay.geojson", "manifest.json", "selection.geojson"}
        with closing(sqlite3.connect(output / "map.mbtiles")) as db, closing(sqlite3.connect(BASE)) as original:
            for z, x, row, tile in db.execute("SELECT * FROM tiles"):
                assert original.execute("SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?",
                                        (z, x, row)).fetchone()[0] == tile
                y = (1 << z) - 1 - row
                assert client.get(f"/api/library/{base['id']}/tiles/{z}/{x}/{y}.pbf").status_code == 200
                assert client.get(f"/api/library/exports/{job_id}/tiles/{z}/{x}/{y}.pbf").status_code == 200
                assert shape(geometry).intersects(box(*tile_bounds(z, x, y)))
                assert mapbox_vector_tile.decode(gzip.decompress(tile) if tile[:2] == b"\x1f\x8b" else tile)
        assert client.get(f"/api/jobs/{job_id}/artifact").content[:2] == b"PK"
        assert client.get(f"/api/jobs/{job_id}/artifact", headers={"Range": "bytes=0-6"}).status_code == 206
    assert [hashlib.sha256(path.read_bytes()).hexdigest() for path in (BASE, OBF)] == original_hashes


@pytest.mark.skipif(not BASE.exists(), reason="Fetch real Shortbread fixture first")
def test_mbt_is_real_readonly_mbtiles_and_changes_fail(tmp_path):
    path = tmp_path / "source \u00e4\u5730.mbt"
    shutil.copyfile(BASE, path)
    record = source(path, "base")
    assert inspect_mbtiles(record)["schema"] == "Shortbread 1.0"
    path.write_bytes(b"not sqlite")
    with pytest.raises(ValueError, match="changed"):
        inspect_mbtiles(record)
    with pytest.raises(ValueError, match="Invalid Shortbread"):
        inspect_mbtiles(source(path, "base"))


def test_disk_estimate_uses_selected_tiles_not_whole_archive(tmp_path):
    path = tmp_path / "map.mbtiles"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE tiles(zoom_level,tile_column,tile_row,tile_data)")
        db.executemany("INSERT INTO tiles VALUES (?,?,?,?)",
                       [(2, 2, 2, b"selected"), (2, 0, 0, b"outside" * 10000)])
        db.commit()
    required = export_disk_required(source(path, "base"), box(1, 1, 2, 2), 2, 2)
    assert required == (len(b"selected") + 4096) * 3 + 300 * 1024 ** 2


@pytest.mark.skipif(not BASE.exists(), reason="Fetch real Shortbread fixture first")
@pytest.mark.parametrize("key,value,message", [
    ("format", "png", "vector"), ("name", "OpenMapTiles", "Shortbread"),
    ("version", "2.0", "version"), ("bounds", "bad", "could not convert"),
])
def test_archive_rejects_unsupported_metadata(tmp_path, key, value, message):
    path = tmp_path / "map.mbtiles"
    shutil.copyfile(BASE, path)
    with closing(sqlite3.connect(path)) as db:
        db.execute("UPDATE metadata SET value=? WHERE name=?", (value, key))
        db.commit()
    with pytest.raises(ValueError, match=message):
        inspect_mbtiles(source(path, "base"))


@pytest.mark.skipif(not OBF.exists(), reason="Fetch real OBF fixture first")
def test_real_obf_gate_preserves_encoded_geometry_types_and_tags(tmp_path, offline):
    tiny = FIXTURES / "city01.obf"
    if not tiny.exists():
        pytest.skip("Fetch upstream small OBF fixture first")
    metadata = inspect_obf(source(tiny, "obf"), TOOLS, tmp_path)
    assert metadata["version"] == 2
    assert metadata["unsupported"]
    store = Store(tmp_path / "store")
    pipeline = ArchivePipeline(store, TOOLS)
    count = pipeline.copy_overlays([source(tiny, "obf")], tmp_path,
                                  box(*metadata["bounds"]).buffer(0.001), 15,
                                  lambda: False, lambda line: None)
    features = json.loads((tmp_path / "overlay.geojson").read_text())["features"]
    assert count > 900
    assert {feature["geometry"]["type"] for feature in features} == {"Point", "LineString", "Polygon"}
    assert any(feature["properties"].get("name") == "Westerpad" for feature in features)


def test_cancelled_archive_never_publishes(tmp_path):
    store = Store(tmp_path)
    job = store.create({"name": "cancel", "format": "zip"}, {})
    store.cancel(job["id"])
    ArchivePipeline(store, TOOLS).execute(store.claim())
    assert store.get(job["id"])["state"] == "cancelled"
    assert not (store.directory(job["id"]) / "map.zip").exists()


@pytest.mark.skipif(not BASE.exists(), reason="Fetch real Shortbread fixture first")
def test_review_single_use_changed_config_and_local_writer_rejected(tmp_path):
    app = create_app(tmp_path / "data", start_worker=False)
    record = {**source(BASE, "base"), **inspect_mbtiles(source(BASE, "base"))}
    app.state.archives["base"] = record
    spec = {"name": "review", "base": "base", "geometry": mapping(box(7.419, 43.732, 7.425, 43.737)),
            "minzoom": 13, "maxzoom": 14}
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        client.headers["x-map-token"] = client.get("/api/session").json()["token"]
        reviewed = client.post("/api/library/review", json=spec).json()
        assert not reviewed["errors"]
        changed = {**spec, "maxzoom": 13}
        assert client.post("/api/library/exports", json={
            "spec": changed, "review_id": reviewed["review_id"]}).status_code == 409
        job = client.post("/api/library/exports", json={
            "spec": spec, "review_id": reviewed["review_id"]})
        assert job.status_code == 201
        assert client.post("/api/library/exports", json={
            "spec": spec, "review_id": reviewed["review_id"]}).status_code == 409
        job_id = job.json()["id"]
        assert client.delete("/api/cache").status_code == 409
        assert client.delete(f"/api/jobs/{job_id}/scratch").status_code == 409
        assert client.post(f"/api/jobs/{job_id}/cancel").status_code == 200
    copy = tmp_path / "map.mbt"
    shutil.copyfile(BASE, copy)
    Path(str(copy) + "-wal").write_bytes(b"active writer")
    with pytest.raises(ValueError, match="WAL/journal"):
        unchanged(source(copy, "base"))


def test_tile_extraction_holes_preserves_entire_mvt_bytes(tmp_path):
    path = tmp_path / "grid.mbtiles"
    payload = mapbox_vector_tile.encode({"name": "pois", "features": [
        {"geometry": {"type": "Point", "coordinates": [100, 100]}, "properties": {"name": "fixture"}}
    ]})
    with closing(sqlite3.connect(path)) as db:
        db.executescript("CREATE TABLE metadata(name TEXT,value TEXT); "
                         "CREATE TABLE tiles(zoom_level INTEGER,tile_column INTEGER,tile_row INTEGER,tile_data BLOB);")
        db.execute("INSERT INTO metadata VALUES ('name','Shortbread')")
        for x in range(8, 11):
            for y in range(6, 9):
                db.execute("INSERT INTO tiles VALUES (4,?,?,?)", (x, 15 - y, payload))
        db.commit()
    outer = box(*tile_bounds(4, 8, 8)).union(box(*tile_bounds(4, 10, 6))).envelope
    hole = box(*tile_bounds(4, 9, 7))
    region = outer.difference(hole.buffer(0.00001))
    store = Store(tmp_path / "data")
    pipeline = ArchivePipeline(store, TOOLS)
    pipeline.copy_tiles({**source(path, "base"), "attribution": "OSM"}, tmp_path / "copy.mbtiles",
                        region, {"minzoom": 4, "maxzoom": 4}, lambda: False)
    with closing(sqlite3.connect(tmp_path / "copy.mbtiles")) as db:
        tiles = db.execute("SELECT tile_column,tile_row,tile_data FROM tiles").fetchall()
    assert len(tiles) == 8
    assert not any(x == 9 and row == 8 for x, row, _ in tiles)
    assert all(data == payload for _, _, data in tiles)


@pytest.mark.skipif(not (FIXTURES / "city01.obf").exists(), reason="Fetch real small OBF fixture")
def test_obf_hole_clipping_and_unicode_source(tmp_path, offline):
    tmp_path = tmp_path / "map data \u00e4\u5730"
    tmp_path.mkdir()
    path = tmp_path / "local \u00e4\u5730.obf"
    shutil.copyfile(FIXTURES / "city01.obf", path)
    record = source(path, "obf")
    info = inspect_obf(record, TOOLS, tmp_path)
    region = box(*info["bounds"]).difference(box(5.355, 51.72, 5.358, 51.722))
    pipeline = ArchivePipeline(Store(tmp_path / "data"), TOOLS)
    assert pipeline.copy_overlays([record], tmp_path, region, 15, lambda: False, lambda line: None) > 0
    features = json.loads((tmp_path / "overlay.geojson").read_text())["features"]
    assert all(region.covers(shape(feature["geometry"])) for feature in features)


def test_invalid_obf_fails_instead_of_fake_registration(tmp_path, offline):
    path = tmp_path / "invalid.obf"
    path.write_bytes(b"this is not OBF")
    with pytest.raises(ValueError, match="OBF decoding failed"):
        inspect_obf(source(path, "obf"), TOOLS, tmp_path)
