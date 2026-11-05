import asyncio
import logging
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
from contextlib import asynccontextmanager, closing
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from app.archive_routes import install_archive_routes
from app.process import WindowsJob
from app.store import TERMINAL, Store

LOGGER = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[2]


def create_app(data_root: Path | None = None, start_worker=True) -> FastAPI:
    data_root = data_root or Path(os.environ.get(
        "MAP_CREATOR_DATA", str(Path(os.environ.get("LOCALAPPDATA", Path.home())) / "MapCreator")))
    data_root = data_root.resolve()
    store = Store(data_root)
    token = secrets.token_urlsafe(32)
    tools = ROOT / ".tools"

    @asynccontextmanager
    async def lifespan(app):
        process = None
        owner = WindowsJob()
        worker_log = None
        try:
            if start_worker:
                worker_log = (data_root / "worker.log").open("w", encoding="utf-8")
                process = await asyncio.to_thread(subprocess.Popen,
                    [sys.executable, "-m", "app.worker", str(data_root), str(tools)],
                    cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT / "backend")},
                    stdout=worker_log, stderr=subprocess.STDOUT,
                    creationflags=0x08000000 if os.name == "nt" else 0)
                owner.assign(process)
                await asyncio.sleep(0.5)
                if process.poll() is not None:
                    log_tail = (data_root / "worker.log").read_text(encoding="utf-8")[-2000:]
                    raise RuntimeError(f"Worker could not start: {log_tail}")
            app.state.worker = process
            yield
        finally:
            owner.close()
            if process and process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
            if worker_log:
                worker_log.close()

    app = FastAPI(title="Fieldwork local archive workspace", lifespan=lifespan)
    app.state.store = store
    install_archive_routes(app, store, tools)

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        host = request.url.hostname
        origin = request.headers.get("origin")
        allowed_origin = f"{request.url.scheme}://{request.headers.get('host')}"
        if (host not in {"127.0.0.1", "localhost", "::1"} or
            (origin and origin != allowed_origin) or
            (request.headers.get("sec-fetch-site") == "cross-site" and
             request.url.path.startswith("/api/"))):
            return JSONResponse({"detail": "Only same-origin loopback requests are allowed."}, status_code=403)
        if request.method not in {"GET", "HEAD", "OPTIONS"} and not secrets.compare_digest(
            request.headers.get("x-map-token", ""), token
        ):
            return JSONResponse({"detail": "Missing or invalid local session token."}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.exception_handler(KeyError)
    async def missing(request, error):
        return JSONResponse({"detail": "Job or source not found."}, status_code=404)

    @app.exception_handler(ValueError)
    async def invalid(request, error):
        return JSONResponse({"detail": str(error)}, status_code=422)

    @app.exception_handler(OSError)
    @app.exception_handler(sqlite3.Error)
    async def unreadable(request, error):
        LOGGER.exception("Local file operation failed")
        return JSONResponse({"detail": f"Cannot access local data: {error}"}, status_code=422)

    @app.get("/api/session")
    def session():
        return {"token": token, "data_directory": str(data_root),
                "formats": ["Shortbread 1.0 MBTiles", "OsmAnd OBF v2 map index"],
                "obf_ready": (tools / "osmand" / "lib").is_dir() and
                    (tools / "runtime" / "Library" / "bin" / "java.exe").is_file()}

    @app.get("/api/catalog")
    @app.post("/api/import")
    @app.post("/api/preflight")
    @app.post("/api/jobs")
    def retired_generation():
        raise HTTPException(410, "Raw OSM generation and provider downloads were retired in "
                            "Fieldwork 0.2. Use local Shortbread MBTiles and OBF in the archive workspace.")

    def public_job(job):
        return {key: value for key, value in job.items() if key != "plan"}

    @app.get("/api/jobs")
    def jobs():
        process = getattr(app.state, "worker", None)
        if process and process.poll() is not None:
            raise HTTPException(503, "Worker stopped unexpectedly. Restart the application; see worker.log.")
        return [public_job(job) for job in store.list()]

    @app.get("/api/jobs/{job_id}")
    def job_detail(job_id: str):
        return public_job(store.get(job_id))

    @app.get("/api/jobs/{job_id}/events")
    def job_events(job_id: str, after: int = 0):
        store.get(job_id)
        return store.events(job_id, max(0, after))

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel(job_id: str):
        job = store.get(job_id)
        if job["state"] in TERMINAL:
            raise HTTPException(409, "Job is already finished.")
        store.cancel(job_id)
        return {"status": "cancelling"}

    @app.delete("/api/jobs/{job_id}/scratch")
    def cleanup_scratch(job_id: str):
        if store.get(job_id)["state"] not in TERMINAL:
            raise HTTPException(409, "Cannot clean an active job.")
        scratch = store.directory(job_id) / "scratch"
        if scratch.exists():
            shutil.rmtree(scratch)
        return {"status": "cleaned"}

    @app.delete("/api/cache")
    def cleanup_cache():
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            active = db.execute("""SELECT count(*) FROM jobs
                WHERE state NOT IN ('ready','failed','cancelled','interrupted')""").fetchone()[0]
            if active:
                raise HTTPException(409, "Cannot remove cached sources while jobs are queued or running.")
            cache = data_root / "cache"
            if cache.exists():
                shutil.rmtree(cache)
        return {"status": "cleaned"}

    def ready_directory(job_id):
        job = store.get(job_id)
        if job["state"] != "ready":
            raise HTTPException(409, "Artifact is not ready.")
        return job, store.directory(job_id)

    @app.get("/api/jobs/{job_id}/manifest")
    def get_manifest(job_id: str):
        _, directory = ready_directory(job_id)
        return FileResponse(directory / "manifest.json", filename="manifest.json",
                            media_type="application/json")

    @app.api_route("/api/jobs/{job_id}/artifact", methods=["GET", "HEAD"])
    def artifact(job_id: str):
        job, directory = ready_directory(job_id)
        format = job["spec"]["format"]
        if format not in {"mbtiles", "pmtiles", "zip"}:
            raise HTTPException(422, "Unsupported stored archive format.")
        return FileResponse(directory / f"map.{format}", filename=f"map.{format}",
                            media_type="application/octet-stream")

    @app.get("/api/jobs/{job_id}/tiles/{z}/{x}/{y}.pbf")
    def legacy_mbtile(job_id: str, z: int, x: int, y: int):
        job, directory = ready_directory(job_id)
        if job["spec"]["format"] != "mbtiles" or not 0 <= z <= 14 or not (
            0 <= x < (1 << z) and 0 <= y < (1 << z)
        ):
            raise HTTPException(404, "Tile not found.")
        with closing(sqlite3.connect(
            f"{(directory / 'map.mbtiles').as_uri()}?mode=ro", uri=True
        )) as db:
            row = db.execute("""SELECT tile_data FROM tiles
                              WHERE zoom_level=? AND tile_column=? AND tile_row=?""",
                             (z, x, (1 << z) - 1 - y)).fetchone()
        if row is None:
            return Response(status_code=204)
        headers = {"Content-Encoding": "gzip"} if row[0].startswith(b"\x1f\x8b") else {}
        return Response(row[0], media_type="application/vnd.mapbox-vector-tile", headers=headers)

    built = ROOT / "web" / "dist"
    if built.exists():
        app.mount("/assets", StaticFiles(directory=built / "assets"), name="assets")

        @app.get("/world.geojson")
        def world():
            return FileResponse(built / "world.geojson", media_type="application/geo+json")

        @app.get("/")
        def index():
            return FileResponse(built / "index.html")
    return app
