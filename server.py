"""Tiny API + static UI.   uvicorn server:app --reload   ->  http://localhost:8000"""
from pathlib import Path

from fastapi import FastAPI, Query
from fastapi.responses import FileResponse

from quorum.run import simulate, sweep
from quorum.sim import SimConfig

app = FastAPI(title="Quorum")
UI = Path(__file__).parent / "ui" / "index.html"


@app.get("/")
def index():
    return FileResponse(UI)


@app.get("/api/run")
def run(seed: int = 0, nodes: int = Query(5, ge=1, le=9), bug: str | None = None,
        drop: float = Query(0.02, ge=0, le=0.5), nemesis: bool = True):
    cfg = SimConfig(nodes=nodes, bug=bug or None, drop_p=drop, nemesis=nemesis)
    return simulate(seed, cfg)


@app.get("/api/sweep")
def run_sweep(n: int = Query(50, le=1000), bug: str | None = None):
    return sweep(n, bug or None)
