"""Full benchmark: writes results/bench.json (read by the console and the README).

    python -m quorum.bench                 # defaults below
    python -m quorum.bench --seeds 100 --budget 400 --trials 3   # quicker

1. Matrix: every mode (correct + 5 bugs) on N random seeds, on its own read path.
2. Hunt: random vs swarm vs coverage-guided search per bug, runs-to-first-failure.
3. Shrink: the first failing schedule each hunt found, minimised with ddmin.
4. Scenario: the scripted Figure 8 interleaving, buggy and correct.
"""
from __future__ import annotations

import argparse
import json
import platform
import time
from dataclasses import asdict, replace
from pathlib import Path

from .run import sweep
from .scenarios import figure8
from .search import compare
from .shrink import shrink
from .sim import BUGS, SimConfig

OUT = Path(__file__).resolve().parent.parent / "results" / "bench.json"


def config_for(bug: str | None, nodes: int) -> SimConfig:
    """The configuration each bug is hunted in. Read-path bugs need their read path, and
    the Figure-8 bug is masked by the leader no-op, so it is hunted without one."""
    kw: dict = {"nodes": nodes, "bug": bug}
    if bug == "lease_no_margin":
        kw["reads"] = "lease"
    if bug == "commit_old_terms":
        kw["leader_noop"] = False
    return SimConfig(**kw)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=300)
    ap.add_argument("--budget", type=int, default=1000)
    ap.add_argument("--trials", type=int, default=5)
    ap.add_argument("--nodes", type=int, default=5)
    ap.add_argument("--hunt-ms", type=int, default=3000, help="simulated duration per hunt run")
    a = ap.parse_args()
    t0 = time.time()
    res: dict = {"generated": time.strftime("%Y-%m-%d %H:%M"), "python": platform.python_version(),
                 "params": vars(a), "matrix": [], "hunts": [], "shrinks": [], "scenarios": []}

    print(f"matrix: {a.seeds} random seeds per mode", flush=True)
    for bug in (None, *BUGS):
        cfg = config_for(bug, 5)
        r = sweep(a.seeds, bug, cfg=cfg) | {"reads": cfg.reads, "nodes": cfg.nodes, "leader_noop": cfg.leader_noop}
        res["matrix"].append(r)
        print(f"  {r['bug']:<20} {r['failing']:>4}/{r['seeds']}  first={r['first_failing_seed']}", flush=True)
    # the correct implementation on every read path, so "0 false positives" covers all of them
    for reads in ("log", "lease"):
        r = sweep(a.seeds, None, start=10_000, cfg=replace(SimConfig(), reads=reads)) | {"reads": reads, "nodes": 5,
                                                                                        "leader_noop": True}
        res["matrix"].append(r)
        print(f"  none/{reads:<15} {r['failing']:>4}/{r['seeds']}", flush=True)

    print(f"hunt: budget {a.budget} runs x {a.trials} trials, {a.nodes} nodes", flush=True)
    for bug in BUGS:
        cfg = replace(config_for(bug, a.nodes), duration_ms=a.hunt_ms, settle_ms=1000)
        c = compare(cfg, a.budget, a.trials)
        c["config"] = {k: v for k, v in asdict(cfg).items() if k in ("nodes", "reads", "leader_noop", "duration_ms")}
        res["hunts"].append(c)
        s = c["strategies"]
        print(f"  {bug:<20} " + "   ".join(f"{k} {v['found']}/{a.trials} med={v['median_runs']}" for k, v in s.items()),
              flush=True)
        ex = s["guided"]["example"] or s["swarm"]["example"] or s["random"]["example"]
        if ex:
            sh = shrink(ex["seed"], cfg, ex["schedule"])
            sh.pop("result", None)
            res["shrinks"].append({"bug": bug} | sh | {"config_full": asdict(cfg) | sh.get("config", {})})
            print(f"    shrink: {sh['before']['faults']} -> {sh['after']['faults']} faults,"
                  f" {sh['before']['ops']} -> {sh['after']['ops']} ops ({sh['runs']} runs)", flush=True)

    for bug in (True, False):
        r = figure8(bug)
        res["scenarios"].append({"name": "figure8", "bug": bug, "safe": r["safe"], "failure": r["failure"],
                                 "violations": sorted({v["kind"] for v in r["violations"]}),
                                 "steps": r["scenario"]["steps"]})
        print(f"scenario figure8 bug={bug}: safe={r['safe']} {r['failure']}", flush=True)

    res["wall_s"] = round(time.time() - t0, 1)
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(res, indent=1, default=list), encoding="utf-8")
    print(f"wrote {OUT} in {res['wall_s']} s")


if __name__ == "__main__":
    main()
