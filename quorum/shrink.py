"""Shrink a failing run to a minimal reproduction.

Delta debugging (Zeller & Hildebrandt, 2002) over the fault schedule: find a
1-minimal subset of fault events that still produces the *same kind* of
failure. Because randomness is split into independent streams and faults are
plain data, dropping an event leaves the network, timer and client choices
unchanged, so most of the run stays the same and the search converges quickly.

After the schedule is minimal, the run is shortened (duration) and thinned
(fewer clients) while the failure still reproduces.
"""
from __future__ import annotations

from dataclasses import replace

from .run import simulate
from .sim import SimConfig


def shrink(seed: int, cfg: SimConfig, schedule: list[dict], max_runs: int = 400) -> dict:
    first = simulate(seed, cfg, schedule)
    kind = first["failure"]
    if kind is None:
        return {"ok": False, "reason": "run does not fail", "seed": seed}
    runs = 1

    def fails(c: SimConfig, s: list[dict]) -> bool:
        nonlocal runs
        runs += 1
        return simulate(seed, c, s)["failure"] == kind

    # ddmin over fault events
    cur, n = list(schedule), 2
    while len(cur) >= 2 and runs < max_runs:
        chunk = max(1, len(cur) // n)
        parts = [cur[i:i + chunk] for i in range(0, len(cur), chunk)]
        reduced = False
        for i in range(len(parts)):                          # try each complement
            comp = [e for j, p in enumerate(parts) if j != i for e in p]
            if comp and fails(cfg, comp):
                cur, n, reduced = comp, max(n - 1, 2), True
                break
        if not reduced:
            if n >= len(cur):
                break
            n = min(len(cur), n * 2)
    if len(cur) == 1 and fails(cfg, []):
        cur = []

    # shorten the run, then thin the clients
    c = cfg
    t_fail = _fail_time(simulate(seed, c, cur))
    for dur in sorted({max(500, (t_fail // 250 + 1) * 250), c.duration_ms // 2}):
        if dur < c.duration_ms and runs < max_runs:
            trial = replace(c, duration_ms=dur)
            if fails(trial, [e for e in cur if e["t"] < dur]):
                c = trial
                cur = [e for e in cur if e["t"] < dur]
                break
    for k in range(1, c.clients):
        if runs >= max_runs:
            break
        trial = replace(c, clients=k)
        if fails(trial, cur):
            c = trial
            break

    final = simulate(seed, c, cur)
    return {
        "ok": True, "seed": seed, "failure": kind, "runs": runs,
        "before": {"faults": len(schedule), "ops": first["stats"]["ops"], "duration_ms": cfg.duration_ms,
                   "clients": cfg.clients},
        "after": {"faults": len(cur), "ops": final["stats"]["ops"], "duration_ms": c.duration_ms,
                  "clients": c.clients},
        "schedule": cur,
        "config": {"duration_ms": c.duration_ms, "clients": c.clients},
        "result": final,
    }


def _fail_time(r: dict) -> int:
    if r["violations"]:
        return r["violations"][0]["t"]
    blamed = [b["invoke"] for k in r["linearizability"]["keys"].values() for b in k["blame"]]
    return max(blamed) + 400 if blamed else r["config"]["duration_ms"]
