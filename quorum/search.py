"""Hunting for bugs: three ways to choose fault schedules.

random   a fresh seed and that seed's uniform random fault schedule each run
swarm    a fresh seed, but each schedule first draws its own fault profile (a
         subset of fault kinds and a density), as in swarm testing
guided   coverage-guided search, i.e. AFL applied to fault schedules:

  * every run reports a set of abstract protocol-state features (role
    transitions, vote outcomes for restarted voters, commit decisions on
    old-term entries, log truncations, read paths, the fault that preceded
    each of these, and bucketed client-outcome counts; see `Sim.feature`)
  * a run that reaches a feature no earlier run reached joins the corpus
  * new candidates are havoc mutations of corpus entries (insert, delete,
    shift, retarget or duplicate a fault, or splice two schedules), plus
    occasional fresh swarm schedules for exploration
  * entries are picked by a power schedule (AFLFast): weight = rarity of the
    rarest feature the entry reaches, so effort flows to the frontier
  * some features are distances, not events: the lease-slack buckets reward
    schedules that bring a lease closer to being unsafe (cf. AFLGo)

Both strategies stop at the first unsafe run. `compare` reports, per strategy,
how many trials found the bug within the budget and how many runs it took.
"""
from __future__ import annotations

import random
import statistics
import time
from collections import Counter
from dataclasses import dataclass, field

from .nemesis import mutate, random_schedule, schedule_for_seed
from .run import simulate
from .sim import SimConfig


@dataclass
class Hunt:
    strategy: str
    found_at: int | None = None            # 1-based run index of the first failure
    failure: str | None = None
    seed: int | None = None
    schedule: list[dict] | None = None
    coverage_curve: list[int] = field(default_factory=list)
    corpus: int = 0
    wall_s: float = 0.0


def random_search(cfg: SimConfig, budget: int, trial: int = 0) -> Hunt:
    h, cov, t0 = Hunt("random"), set(), time.perf_counter()
    for i in range(budget):
        seed = trial * 1_000_003 + i
        sched = schedule_for_seed(seed, cfg)
        r = simulate(seed, cfg, sched)
        cov |= r["coverage"]
        h.coverage_curve.append(len(cov))
        if r["failure"]:
            h.found_at, h.failure, h.seed, h.schedule = i + 1, r["failure"], seed, sched
            break
    h.wall_s = round(time.perf_counter() - t0, 2)
    return h


def swarm_search(cfg: SimConfig, budget: int, trial: int = 0) -> Hunt:
    rng = random.Random(f"swarm/{trial}")
    h, cov, t0 = Hunt("swarm"), set(), time.perf_counter()
    for i in range(budget):
        seed = trial * 1_000_003 + 250_000 + i
        sched = random_schedule(rng, cfg, swarm=True)
        r = simulate(seed, cfg, sched)
        cov |= r["coverage"]
        h.coverage_curve.append(len(cov))
        if r["failure"]:
            h.found_at, h.failure, h.seed, h.schedule = i + 1, r["failure"], seed, sched
            break
    h.wall_s = round(time.perf_counter() - t0, 2)
    return h


def guided_search(cfg: SimConfig, budget: int, trial: int = 0, explore: float = 0.15) -> Hunt:
    rng = random.Random(f"guided/{trial}")
    h, t0 = Hunt("guided"), time.perf_counter()
    hits: Counter = Counter()                                # runs that reached each feature
    corpus: list[tuple[int, list[dict], frozenset]] = []     # (seed, schedule, its features)
    for i in range(budget):
        if len(corpus) < 4 or rng.random() < explore:
            seed = trial * 1_000_003 + 500_000 + i
            sched = random_schedule(rng, cfg, swarm=True)
        else:
            # power schedule (AFLFast): spend mutations on entries that reach rare features
            energy = [max(1.0 / hits[f] for f in feats) for _, _, feats in corpus]
            seed, sched, _ = rng.choices(corpus, weights=energy)[0]
            other = rng.choice(corpus)[1]
            for _ in range(rng.choice([1, 1, 2, 3, 4])):
                sched = mutate(rng, sched, cfg, other)
            if rng.random() < 0.2:
                seed = rng.randrange(1 << 30)
        r = simulate(seed, cfg, sched)
        new = [f for f in r["coverage"] if f not in hits]
        hits.update(r["coverage"])
        h.coverage_curve.append(len(hits))
        if r["failure"]:
            h.found_at, h.failure, h.seed, h.schedule = i + 1, r["failure"], seed, sched
            break
        if new:
            corpus.append((seed, sched, frozenset(r["coverage"])))
    h.corpus = len(corpus)
    h.wall_s = round(time.perf_counter() - t0, 2)
    return h


STRATEGIES = {"random": random_search, "swarm": swarm_search, "guided": guided_search}


def compare(cfg: SimConfig, budget: int = 400, trials: int = 5) -> dict:
    out = {"bug": cfg.bug, "reads": cfg.reads, "budget": budget, "trials": trials, "strategies": {}}
    for name, fn in STRATEGIES.items():
        hunts = [fn(cfg, budget, t) for t in range(trials)]
        found = [x.found_at for x in hunts if x.found_at]
        out["strategies"][name] = {
            "found": len(found),
            "runs_to_failure": [x.found_at for x in hunts],
            "median_runs": statistics.median(found) if found else None,
            "failures": sorted({x.failure for x in hunts if x.failure}),
            "wall_s": round(sum(x.wall_s for x in hunts), 1),
            "coverage_curve": _mean_curve([x.coverage_curve for x in hunts], budget),
            "example": next(({"seed": x.seed, "schedule": x.schedule, "failure": x.failure}
                             for x in hunts if x.found_at), None),
        }
    return out


def _mean_curve(curves: list[list[int]], budget: int, points: int = 40) -> list[dict]:
    """Mean cumulative coverage, carrying each trial's last value forward after it stops."""
    if not curves:
        return []
    step = max(1, budget // points)
    out = []
    for i in range(0, budget, step):
        vals = [c[min(i, len(c) - 1)] for c in curves if c]
        out.append({"run": i + 1, "features": round(sum(vals) / len(vals), 1)})
    return out
