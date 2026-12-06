"""Run one simulation or a seed sweep.

    python -m quorum.run --seed 7                     # one run, prints verdict
    python -m quorum.run --sweep 300                  # correct impl over 300 seeds
    python -m quorum.run --sweep 300 --bug stale_reads
    python -m quorum.run --matrix 200                 # bug-detection matrix (all modes)
    python -m quorum.run --seed 7 --out trace.json    # dump trace for the UI
"""
from __future__ import annotations

import argparse
import json
import time
from dataclasses import asdict

from .checker import check_history
from .raft import Node
from .sim import Sim, SimConfig
from .workload import Client, Nemesis

BUGS = [None, "stale_reads", "forget_vote", "commit_old_terms"]


def simulate(seed: int, cfg: SimConfig | None = None) -> dict:
    cfg = cfg or SimConfig()
    sim = Sim(seed, cfg)
    ids = [f"n{i}" for i in range(cfg.nodes)]
    for i in ids:
        sim.nodes[i] = Node(i, [p for p in ids if p != i], sim)
    for c in range(cfg.clients):
        sim.clients[f"c{c}"] = Client(f"c{c}", sim)
        sim.clients[f"c{c}"].start()
    if cfg.nemesis:
        Nemesis(sim).start()
    t0 = time.perf_counter()
    sim.run(cfg.duration_ms + cfg.settle_ms)
    sim_s = time.perf_counter() - t0
    t1 = time.perf_counter()
    lin = check_history(sim.history)
    check_s = time.perf_counter() - t1
    ok_ops = sum(h["status"] == "ok" for h in sim.history)
    info_ops = sum(h["status"] == "info" for h in sim.history)
    return {
        "seed": seed,
        "config": asdict(cfg),
        "safe": lin["linearizable"] and not sim.violations,
        "linearizability": lin,
        "violations": sim.violations,
        "stats": {
            "ops": len(sim.history), "ok": ok_ops, "indeterminate": info_ops,
            "availability": round(ok_ops / max(1, len(sim.history)), 3),
            "messages": sim.msg_count, "terms": max((n.term for n in sim.nodes.values()), default=0),
            "leaders": len(sim.leader_of_term), "sim_wall_ms": round(sim_s * 1000, 1),
            "check_wall_ms": round(check_s * 1000, 1),
        },
        "trace": sim.trace,
        "history": sim.history,
    }


def sweep(n: int, bug: str | None, start: int = 0) -> dict:
    fails, first = 0, None
    kinds: dict[str, int] = {}
    for s in range(start, start + n):
        r = simulate(s, SimConfig(bug=bug))
        if not r["safe"]:
            fails += 1
            first = first if first is not None else s
            if not r["linearizability"]["linearizable"]:
                kinds["non-linearizable"] = kinds.get("non-linearizable", 0) + 1
            for v in r["violations"]:
                kinds[v["kind"]] = kinds.get(v["kind"], 0) + 1
    return {"bug": bug or "none", "seeds": n, "failing": fails, "first_failing_seed": first, "by_kind": kinds}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--bug", default=None, choices=[b for b in BUGS if b])
    ap.add_argument("--sweep", type=int)
    ap.add_argument("--matrix", type=int)
    ap.add_argument("--out")
    a = ap.parse_args()
    if a.matrix:
        rows = [sweep(a.matrix, b) for b in BUGS]
        print(f"{'mode':<18}{'seeds':>7}{'failing':>9}  first  kinds")
        for r in rows:
            print(f"{r['bug']:<18}{r['seeds']:>7}{r['failing']:>9}  {str(r['first_failing_seed']):>5}  {r['by_kind']}")
        return
    if a.sweep:
        print(json.dumps(sweep(a.sweep, a.bug), indent=2))
        return
    r = simulate(a.seed, SimConfig(bug=a.bug))
    print(json.dumps({k: r[k] for k in ("seed", "safe", "stats", "violations")} |
                     {"linearizability": {k: {kk: vv for kk, vv in v.items() if kk != "blame"}
                                          for k, v in r["linearizability"]["keys"].items()}}, indent=2))
    if a.out:
        with open(a.out, "w") as f:
            json.dump(r, f)


if __name__ == "__main__":
    main()
