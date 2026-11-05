$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
if (-not $env:MAP_CREATOR_DATA) { throw 'Set MAP_CREATOR_DATA to a dedicated test directory.' }
$env:PYTHONPATH = Join-Path $root 'backend'
@'
import json
import os
from pathlib import Path
from app.archives import inspect_mbtiles, inspect_obf
from app.store import Store

root = Path.cwd()
data = Path(os.environ["MAP_CREATOR_DATA"]).resolve()
store = Store(data)
fixtures = root / ".tools" / "obf-gate"
records = {}
for kind, path in [
    ("base", fixtures / "monaco-shortbread-1.0.mbtiles"),
    ("obf", fixtures / "monaco" / "Monaco_europe_2.obf"),
]:
    stat = path.stat()
    source = {"id": kind, "kind": kind, "name": path.name, "local_path": str(path),
              "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    info = inspect_mbtiles(source) if kind == "base" else inspect_obf(source, root / ".tools", data)
    records[kind] = {**source, **info}
(data / "archives.json").write_text(json.dumps(records), encoding="utf-8")
print("Real Shortbread and OBF fixtures registered; no network used.")
'@ | & (Join-Path $root '.tools\runtime\python.exe') -
if ($LASTEXITCODE) { throw 'Archive fixture seeding failed.' }
