"""Tiny API + static UI.   uvicorn server:app --reload   ->  http://localhost:8000"""
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from quorum.run import simulate, sweep
from quorum.sim import SimConfig

app = FastAPI(title="Quorum")
ROOT = Path(__file__).parent
UI = ROOT / "ui" / "index.html"         # single-file fallback UI
DIST = ROOT / "web" / "dist"            # React console (cd web && npm ci && npm run build)


@app.get("/api/run")
def run(seed: int = 0, nodes: int = Query(5, ge=1, le=9), bug: str | None = None,
        drop: float = Query(0.02, ge=0, le=0.5), nemesis: bool = True):
    cfg = SimConfig(nodes=nodes, bug=bug or None, drop_p=drop, nemesis=nemesis)
    return simulate(seed, cfg)


@app.get("/api/sweep")
def run_sweep(n: int = Query(50, le=1000), bug: str | None = None):
    return sweep(n, bug or None)


# ------------------------------------------------------------------ console
if (DIST / "index.html").exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404)
        f = (DIST / path).resolve()
        if path and f.is_file() and DIST.resolve() in f.parents:
            return FileResponse(f)
        return FileResponse(DIST / "index.html")
else:
    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(UI)
