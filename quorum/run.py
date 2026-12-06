"""Run simulations, sweeps, searches and shrinks from the command line.

    python -m quorum.run --seed 7                         # one run, prints the verdict
    python -m quorum.run --seed 7 --bug stale_reads --out trace.json
    python -m quorum.run --sweep 300 --bug forget_vote    # random seeds
    python -m quorum.run --matrix 200                     # every bug x N random seeds
    python -m quorum.run --hunt forget_vote --budget 400  # random vs coverage-guided search
    python -m quorum.run --shrink 12 --bug stale_reads    # minimise a failing schedule
    python -m quorum.bench                                # full benchmark -> results/bench.json
"""
from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from dataclasses import asdict, replace

from .checker import check_history
from .nemesis import install, schedule_for_seed
from .raft import Node
from .sim import BUGS, READ_PATHS, Sim, SimConfig
from .workload import Client

MODES = [None, *BUGS]


def build(seed: int, cfg: SimConfig, schedule: list[dict]) -> Sim:
    """A ready-to-run simulation: nodes, clients and the fault schedule installed."""
    sim = Sim(seed, cfg)
    ids = [f"n{i}" for i in range(cfg.nodes)]
    for i in ids:
        sim.nodes[i] = Node(i, [p for p in ids if p != i], sim)
    for c in range(cfg.clients):
        sim.clients[f"c{c}"] = Client(f"c{c}", sim)
        sim.clients[f"c{c}"].start()
    install(sim, schedule)
    return sim


def simulate(seed: int, cfg: SimConfig | None = None, schedule: list[dict] | None = None,
             check: bool = True) -> dict:
    """Run one simulation. With no schedule, the seed's own random schedule is used."""
    cfg = cfg or SimConfig()
    if schedule is None:
        schedule = schedule_for_seed(seed, cfg)
    sim = build(seed, cfg, schedule)
    t0 = time.perf_counter()
    sim.run(cfg.duration_ms + cfg.settle_ms)
    return finish(sim, schedule, time.perf_counter() - t0, check)


def finish(sim: Sim, schedule: list[dict], sim_s: float = 0.0, check: bool = True) -> dict:
    cfg = sim.cfg
    t1 = time.perf_counter()
    lin = check_history(sim.history) if check else {"linearizable": True, "keys": {}}
    check_s = time.perf_counter() - t1
    ok_ops = sum(h["status"] == "ok" for h in sim.history)
    info_ops = sum(h["status"] == "info" for h in sim.history)
    return {
        "seed": sim.seed,
        "config": asdict(cfg),
        "schedule": schedule,
        "safe": lin["linearizable"] is not False and not sim.violations,
        "linearizability": lin,
        "violations": sim.violations,
        "failure": failure_kind(lin, sim.violations),
        "coverage": sim.coverage,
        "stats": {
            "ops": len(sim.history), "ok": ok_ops, "indeterminate": info_ops,
            "availability": round(ok_ops / max(1, len(sim.history)), 3),
            "messages": sim.msg_count, "terms": max((n.term for n in sim.nodes.values()), default=0),
            "leaders": len(sim.leader_of_term), "faults": len(schedule),
            "snapshots": sum(1 for e in sim.trace if e["ev"] == "snapshot"),
            "coverage": len(sim.coverage),
            "sim_wall_ms": round(sim_s * 1000, 1), "check_wall_ms": round(check_s * 1000, 1),
        },
        "trace": sim.trace,
        "history": sim.history,
    }


def failure_kind(lin: dict, violations: list[dict]) -> str | None:
    if violations:
        return violations[0]["kind"]
    if lin["linearizable"] is False:
        return "non_linearizable"
    return None


def public(r: dict) -> dict:
    """JSON-safe view of a result (coverage is a set of tuples)."""
    return {k: v for k, v in r.items() if k != "coverage"}


def sweep(n: int, bug: str | None, start: int = 0, cfg: SimConfig | None = None) -> dict:
    cfg = replace(cfg or SimConfig(), bug=bug)
    fails, first, kinds, check_ms = 0, None, Counter(), 0.0
    for s in range(start, start + n):
        r = simulate(s, cfg)
        check_ms += r["stats"]["check_wall_ms"]
        if not r["safe"]:
            fails += 1
            first = first if first is not None else s
            kinds[r["failure"]] += 1
    return {"bug": bug or "none", "seeds": n, "failing": fails, "first_failing_seed": first,
            "by_kind": dict(kinds), "mean_check_ms": round(check_ms / max(1, n), 2)}


def summary(r: dict) -> dict:
    return {k: r[k] for k in ("seed", "safe", "failure", "stats", "violations")} | {
        "linearizability": {k: {kk: vv for kk, vv in v.items() if kk != "blame"}
                            for k, v in r["linearizability"]["keys"].items()}}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--bug", default=None, choices=BUGS)
    ap.add_argument("--reads", default="readindex", choices=READ_PATHS)
    ap.add_argument("--nodes", type=int, default=5)
    ap.add_argument("--sweep", type=int)
    ap.add_argument("--matrix", type=int)
    ap.add_argument("--hunt", choices=BUGS)
    ap.add_argument("--budget", type=int, default=400)
    ap.add_argument("--trials", type=int, default=5)
    ap.add_argument("--shrink", type=int, metavar="SEED")
    ap.add_argument("--out")
    a = ap.parse_args()
    cfg = SimConfig(nodes=a.nodes, reads=a.reads, bug=a.bug)

    if a.matrix:
        print(f"{'mode':<20}{'seeds':>7}{'failing':>9}  first  kinds")
        for b in MODES:
            r = sweep(a.matrix, b, cfg=replace(cfg, reads=_reads_for(b, a.reads)))
            print(f"{r['bug']:<20}{r['seeds']:>7}{r['failing']:>9}  {str(r['first_failing_seed']):>5}  {r['by_kind']}")
        return
    if a.sweep:
        print(json.dumps(sweep(a.sweep, a.bug, cfg=cfg), indent=2))
        return
    if a.hunt:
        from .search import compare
        print(json.dumps(compare(replace(cfg, bug=a.hunt, reads=_reads_for(a.hunt, a.reads)),
                                 a.budget, a.trials), indent=2))
        return
    if a.shrink is not None:
        from .shrink import shrink
        r = shrink(a.shrink, cfg, schedule_for_seed(a.shrink, cfg))
        print(json.dumps({k: v for k, v in r.items() if k != "result"}, indent=2))
        return
    r = simulate(a.seed, cfg)
    print(json.dumps(summary(r), indent=2))
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(public(r), f)


def _reads_for(bug: str | None, default: str) -> str:
    """Each read-path bug only exists on its own read path."""
    return {"lease_no_margin": "lease", "readindex_no_noop": "readindex"}.get(bug or "", default)


if __name__ == "__main__":
    main()
