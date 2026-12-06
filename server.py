"""Quorum API + console.   uvicorn server:app --reload   ->  http://localhost:8000"""
import json
from dataclasses import asdict
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from quorum.nemesis import KINDS, MSG_KINDS, schedule_for_seed
from quorum.run import public, simulate, sweep
from quorum.scenarios import figure8
from quorum.shrink import shrink
from quorum.sim import BUGS, READ_PATHS, SimConfig

app = FastAPI(title="Quorum")
ROOT = Path(__file__).parent
UI = ROOT / "ui" / "index.html"         # single-file fallback UI
DIST = ROOT / "web" / "dist"            # React console (cd web && npm ci && npm run build)
BENCH = ROOT / "results" / "bench.json"


class RunBody(BaseModel):
    seed: int = 0
    nodes: int = 5
    bug: str | None = None
    reads: str = "readindex"
    drop: float = 0.02
    nemesis: bool = True
    leader_noop: bool = True
    duration_ms: int = 6000
    clients: int = 4
    schedule: list[dict] | None = None   # omit to use the seed's own random schedule


def _cfg(b: RunBody) -> SimConfig:
    if b.bug and b.bug not in BUGS:
        raise HTTPException(400, f"unknown bug {b.bug}")
    if b.reads not in READ_PATHS:
        raise HTTPException(400, f"unknown read path {b.reads}")
    if not (1 <= b.nodes <= 9 and 0 <= b.drop <= 0.5 and 500 <= b.duration_ms <= 20000 and 1 <= b.clients <= 8):
        raise HTTPException(400, "parameter out of range")
    return SimConfig(nodes=b.nodes, bug=b.bug or None, reads=b.reads, drop_p=b.drop, nemesis=b.nemesis,
                     leader_noop=b.leader_noop, duration_ms=b.duration_ms, clients=b.clients)


@app.get("/api/meta")
def meta():
    return {"bugs": list(BUGS), "reads": list(READ_PATHS), "faults": list(KINDS), "msg_kinds": list(MSG_KINDS),
            "defaults": asdict(SimConfig())}


@app.get("/api/run")
def run(seed: int = 0, nodes: int = Query(5, ge=1, le=9), bug: str | None = None, reads: str = "readindex",
        drop: float = Query(0.02, ge=0, le=0.5), nemesis: bool = True, leader_noop: bool = True):
    return public(simulate(seed, _cfg(RunBody(seed=seed, nodes=nodes, bug=bug, reads=reads, drop=drop,
                                              nemesis=nemesis, leader_noop=leader_noop))))


@app.post("/api/run")
def run_custom(b: RunBody):
    """Replay a seed with an explicit fault schedule (edited in the console, or from a shrink)."""
    return public(simulate(b.seed, _cfg(b), b.schedule))


@app.post("/api/shrink")
def run_shrink(b: RunBody):
    cfg = _cfg(b)
    sched = b.schedule if b.schedule is not None else schedule_for_seed(b.seed, cfg)
    r = shrink(b.seed, cfg, sched, max_runs=250)
    if r.get("result"):
        r["result"] = public(r["result"])
    return r


@app.get("/api/scenario/figure8")
def scenario_figure8(bug: bool = True):
    """The scripted Figure 8 interleaving (quorum/scenarios.py), returned as a normal run."""
    return public(figure8(bug))


@app.get("/api/sweep")
def run_sweep(n: int = Query(50, ge=1, le=1000), bug: str | None = None, reads: str = "readindex"):
    if bug and bug not in BUGS:
        raise HTTPException(400, f"unknown bug {bug}")
    return sweep(n, bug or None, cfg=SimConfig(reads=reads, bug=bug or None))


@app.get("/api/bench")
def bench():
    if not BENCH.exists():
        raise HTTPException(404, "no benchmark yet: python -m quorum.bench")
    return json.loads(BENCH.read_text(encoding="utf-8"))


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
