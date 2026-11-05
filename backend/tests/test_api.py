import json
import shutil
import sqlite3
from pathlib import Path

import pytest
from app.main import create_app
from app.models import JobSpec
from fastapi.testclient import TestClient
from shapely.geometry import box, mapping

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def api(tmp_path):
    app = create_app(tmp_path, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        token = client.get("/api/session").json()["token"]
        client.headers["x-map-token"] = token
        yield client, app


def test_loopback_token_and_origin_guards(api):
    client, _ = api
    assert client.post("/api/jobs", headers={"x-map-token": ""}, json={}).status_code == 403
    assert client.get("/api/session", headers={"host": "evil.test"}).status_code == 403
    assert client.get("/api/session", headers={"origin": "https://evil.test"}).status_code == 403
    assert client.get("/api/session", headers={"sec-fetch-site": "cross-site"}).status_code == 403


def test_raw_generation_is_explicitly_retired(api):
    client, _ = api
    for endpoint in ("/api/import", "/api/preflight", "/api/jobs"):
        response = client.post(endpoint, json={})
        assert response.status_code == 410
        assert "retired" in response.json()["detail"]
    assert client.get("/api/catalog").status_code == 410


def test_store_claim_recovery_and_bounded_events(api):
    _, app = api
    store = app.state.store
    spec = JobSpec(geometry=mapping(box(0, 0, 1, 1))).model_dump()
    job = store.create(spec, {})
    assert store.claim()["id"] == job["id"]
    assert store.claim() is None
    store.recover()
    assert store.get(job["id"])["state"] == "interrupted"
    assert store.get(job["id"])["error"]
    assert store.events(job["id"]) == []


@pytest.mark.skipif(not (ROOT / ".tools" / "native fixture space" / "output.pmtiles").exists(),
                    reason="Generate native fixtures first")
def test_artifact_ranges_and_mbtiles_xyz_tms(api):
    client, app = api
    store = app.state.store
    for extension in ("pmtiles", "mbtiles"):
        spec = JobSpec(geometry=mapping(box(0, 0, 1, 1)), format=extension).model_dump()
        job = store.create(spec, {})
        directory = store.directory(job["id"])
        shutil.copyfile(ROOT / ".tools" / "native fixture space" / f"output.{extension}",
                        directory / f"map.{extension}")
        (directory / "manifest.json").write_text(json.dumps({"name": "fixture"}))
        store.update(job["id"], "ready")
        endpoint = f"/api/jobs/{job['id']}"
        response = client.get(f"{endpoint}/artifact", headers={"Range": "bytes=0-6"})
        assert response.status_code == 206
        assert len(response.content) == 7
        assert response.headers["content-range"].startswith("bytes 0-6/")
        assert client.get(f"{endpoint}/artifact", headers={"Range": "bytes=999999999-"}).status_code == 416
        assert client.head(f"{endpoint}/artifact").status_code == 200
        if extension == "mbtiles":
            with sqlite3.connect(directory / "map.mbtiles") as db:
                z, x, tms = db.execute("SELECT zoom_level,tile_column,tile_row FROM tiles LIMIT 1").fetchone()
            result = client.get(f"{endpoint}/tiles/{z}/{x}/{(1 << z) - 1 - tms}.pbf")
            assert result.status_code == 200
            assert len(result.content) > 0
            assert client.get(f"{endpoint}/tiles/2/0/8.pbf").status_code == 404
        assert client.post(f"{endpoint}/cancel").status_code == 409
