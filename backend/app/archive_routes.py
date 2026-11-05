import json
import logging
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Literal

from fastapi import HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from shapely.geometry import box

from app.archives import (
    OBF_WARNING,
    TILE_WARNING,
    export_disk_required,
    inspect_mbtiles,
    inspect_obf,
    read_tile,
    unchanged,
)
from app.geometry import describe_region, normalize_region

LOGGER = logging.getLogger(__name__)


class ArchiveSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(default="My local region", min_length=1, max_length=100)
    geometry: dict
    base: str
    overlays: list[str] = Field(default_factory=list, max_length=8)
    minzoom: int = Field(default=0, ge=0, le=14)
    maxzoom: int = Field(default=14, ge=0, le=14)
    obf_zoom: int = Field(default=15, ge=0, le=22)

    @model_validator(mode="after")
    def valid(self):
        if self.minzoom > self.maxzoom:
            raise ValueError("Minimum zoom must not exceed maximum zoom.")
        if len(set(self.overlays)) != len(self.overlays):
            raise ValueError("Choose each OBF overlay only once.")
        return self


class ArchiveSubmission(BaseModel):
    spec: ArchiveSpec
    review_id: str


def install_archive_routes(app, store, tools):
    registry_path = store.root / "archives.json"
    records = json.loads(registry_path.read_text(encoding="utf-8")) if registry_path.exists() else {}
    lock = threading.Lock()
    reviews = {}
    app.state.archives = records

    def public(source):
        return {key: value for key, value in source.items() if key != "local_path"}

    @app.get("/api/library")
    def library():
        return [public(source) for source in records.values()]

    @app.post("/api/library/import/{kind}")
    def import_archive(kind: Literal["base", "obf"]):
        import tkinter
        from tkinter import filedialog

        dialog = tkinter.Tk()
        dialog.withdraw()
        try:
            selected = filedialog.askopenfilenames(
                title="Choose local Shortbread MBTiles" if kind == "base" else "Choose local OsmAnd OBF",
                filetypes=[("Shortbread MBTiles", "*.mbtiles *.mbt")] if kind == "base"
                else [("OsmAnd map data", "*.obf")])
        finally:
            dialog.destroy()
        imported = []
        for name in selected:
            path = Path(name).resolve(strict=True)
            if not path.is_file() or path.suffix.lower() not in (
                {".mbt", ".mbtiles"} if kind == "base" else {".obf"}
            ):
                raise ValueError("Choose a local file with the expected archive extension.")
            stat = path.stat()
            source = {"id": uuid.uuid4().hex, "kind": kind, "name": path.name,
                      "local_path": str(path), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
            try:
                with tempfile.TemporaryDirectory(prefix="inspect-", dir=store.root) as temporary:
                    info = inspect_mbtiles(source) if kind == "base" else inspect_obf(
                        source, tools, Path(temporary))
            except (OSError, sqlite3.Error) as error:
                LOGGER.exception("Local archive import failed")
                raise ValueError(f"Cannot read local archive {path.name}: {error}") from error
            imported.append({**source, **info})
        if imported:
            with lock:
                updated = {**records, **{source["id"]: source for source in imported}}
                temporary = registry_path.with_suffix(".part")
                temporary.write_text(json.dumps(updated), encoding="utf-8")
                temporary.replace(registry_path)
                records.update(updated)
        return [public(source) for source in imported]

    @app.get("/api/library/{source_id}/tiles/{z}/{x}/{y}.pbf")
    def library_tile(source_id: str, z: int, x: int, y: int):
        source = records[source_id]
        if source["kind"] != "base":
            raise HTTPException(404, "Not a base map.")
        if not 0 <= z <= 14 or not (0 <= x < (1 << z) and 0 <= y < (1 << z)):
            raise HTTPException(404, "Tile not found.")
        try:
            data = read_tile(unchanged(source), z, x, y)
            unchanged(source)
        except sqlite3.Error as error:
            LOGGER.exception("Local tile read failed")
            raise HTTPException(422, f"Cannot read local MBTiles: {error}") from error
        if data is None:
            return Response(status_code=204)
        return Response(data, media_type="application/vnd.mapbox-vector-tile",
                        headers={"Content-Encoding": "gzip"} if data[:2] == b"\x1f\x8b" else {})

    @app.post("/api/library/review")
    def review(spec: ArchiveSpec):
        region = normalize_region(spec.geometry)
        sources = [records[source_id] for source_id in [spec.base, *spec.overlays]]
        base, *overlays = sources
        if base["kind"] != "base" or any(source["kind"] != "obf" for source in overlays):
            raise ValueError("Choose one Shortbread base and only OBF overlay sources.")
        for source in sources:
            unchanged(source)
        if not box(*base["bounds"]).covers(region):
            raise ValueError("The region must be inside the base archive's declared bounds.")
        if spec.minzoom < base["minzoom"] or spec.maxzoom > base["maxzoom"]:
            raise ValueError("Choose zooms stored in this base archive.")
        for source in overlays:
            levels = [level for index in source["indexes"] for level in index["levels"]
                      if level["minzoom"] <= spec.obf_zoom <= level["maxzoom"]]
            if not any(box(*level["bounds"]).intersects(region) for level in levels):
                raise ValueError(f"{source['name']} has no map-index coverage at OBF detail zoom "
                                 f"{spec.obf_zoom} for this selection.")
        required = export_disk_required(base, region, spec.minzoom, spec.maxzoom)
        errors = [] if shutil.disk_usage(store.root).free >= required else [
            "Insufficient disk space for temporary archive and export ZIP."]
        plan = {**describe_region(region), "sources": sources, "auxiliary": [],
                "disk_required": required, "errors": errors,
                "warnings": [TILE_WARNING, OBF_WARNING,
                             "Declared bounds do not prove every selected tile or feature is present."]}
        with lock:
            for key in list(reviews):
                if time.monotonic() - reviews[key]["time"] > 1800:
                    del reviews[key]
            key = uuid.uuid4().hex
            reviews[key] = {"time": time.monotonic(), "spec": spec.model_dump(), "plan": plan}
        return {**plan, "review_id": key, "sources": [public(source) for source in sources]}

    @app.post("/api/library/exports", status_code=201)
    def export(submission: ArchiveSubmission):
        with lock:
            reviewed = reviews.get(submission.review_id)
            if (not reviewed or time.monotonic() - reviewed["time"] > 1800 or
                reviewed["spec"] != submission.spec.model_dump() or reviewed["plan"]["errors"]):
                raise HTTPException(409, "Review expired or configuration changed. Review again.")
            for source in reviewed["plan"]["sources"]:
                unchanged(source)
            spec = {**submission.spec.model_dump(), "workflow": "archive", "format": "zip"}
            job = store.create(spec, reviewed["plan"])
            del reviews[submission.review_id]
        return {key: value for key, value in job.items() if key != "plan"}

    @app.get("/api/library/exports/{job_id}/{filename}")
    def export_file(job_id: str, filename: Literal["overlay.geojson", "map.mbtiles"]):
        job = store.get(job_id)
        if job["state"] != "ready" or job["spec"].get("workflow") != "archive":
            raise HTTPException(409, "Archive workspace is not ready.")
        return FileResponse(store.directory(job_id) / filename, filename=filename,
                            media_type="application/geo+json" if filename.endswith("geojson")
                            else "application/octet-stream")

    @app.get("/api/library/exports/{job_id}/tiles/{z}/{x}/{y}.pbf")
    def export_tile(job_id: str, z: int, x: int, y: int):
        job = store.get(job_id)
        if job["state"] != "ready" or job["spec"].get("workflow") != "archive":
            raise HTTPException(409, "Archive workspace is not ready.")
        if not 0 <= z <= 14 or not (0 <= x < (1 << z) and 0 <= y < (1 << z)):
            raise HTTPException(404, "Tile not found.")
        data = read_tile(store.directory(job_id) / "map.mbtiles", z, x, y)
        if data is None:
            return Response(status_code=204)
        return Response(data, media_type="application/vnd.mapbox-vector-tile",
                        headers={"Content-Encoding": "gzip"} if data[:2] == b"\x1f\x8b" else {})
