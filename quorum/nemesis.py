"""Fault schedules: generation, application, and mutation.

A schedule is plain data, a time-ordered list of fault events:

    {"t": 812, "f": "partition", "groups": [["n0", "n3"], ["n1", "n2", "n4"]]}
    {"t": 990, "f": "bounce", "node": "leader", "down": 120}

Because faults are data rather than RNG draws made mid-run, a schedule can be
saved, replayed, shrunk (shrink.py) and mutated (search.py). Targets such as
"leader" are resolved when the event fires, so a schedule keeps its meaning
when the events before it change.

Fault kinds:
  partition   split the cluster into two groups
  isolate     cut one node (often the leader) off from everyone
  bridge      two halves that can only talk through one bridge node
              (the classic topology for overlapping majorities)
  crash       stop a node; persistent state survives
  restart     restart a crashed node
  bounce      crash a node and restart it `down` ms later
  crash_on    arm a trigger: crash a node right after it next sends a message
              of the given kind, restart it `down` ms later. Faults land at
              protocol steps rather than wall-clock times (cf. FoundationDB
              BUGGIFY, Jepsen's targeted nemeses)
  skew        set a node's clock rate (within the configured drift bound)
  heal        restore all links
"""
from __future__ import annotations

import random

from .sim import Sim, SimConfig

KINDS = ("partition", "isolate", "bridge", "crash", "restart", "bounce", "crash_on", "skew", "heal")
MSG_KINDS = ("vote_req", "vote_resp", "append", "append_resp", "snapshot", "client_resp")


def node_ids(cfg: SimConfig) -> list[str]:
    return [f"n{i}" for i in range(cfg.nodes)]


# --------------------------------------------------------------- generation
def fault_mix(cfg: SimConfig) -> dict[str, int]:
    mix = {"partition": 3, "isolate": 3, "crash": 2, "restart": 3, "bounce": 2, "crash_on": 2, "heal": 2}
    if cfg.nodes >= 5:
        mix["bridge"] = 1
    if cfg.skew:
        mix["skew"] = 1
    return mix


def random_event(rng: random.Random, cfg: SimConfig, t: int, mix: dict[str, int] | None = None) -> dict:
    ids = node_ids(cfg)
    mix = mix or fault_mix(cfg)
    f = rng.choices(list(mix), weights=list(mix.values()))[0]
    who = lambda: rng.choice(["leader", "leader", *ids])
    if f == "partition":
        order = ids[:]
        rng.shuffle(order)
        cut = rng.randint(1, len(order) - 1) if len(order) > 1 else 1
        return {"t": t, "f": f, "groups": [sorted(order[:cut]), sorted(order[cut:])]}
    if f == "bridge":
        order = ids[:]
        rng.shuffle(order)
        b, rest = order[0], order[1:]
        h = len(rest) // 2
        return {"t": t, "f": f, "bridge": b, "sides": [sorted(rest[:h]), sorted(rest[h:])]}
    if f in ("isolate", "crash"):
        return {"t": t, "f": f, "node": who()}
    if f == "restart":
        return {"t": t, "f": f, "node": "any"}
    if f == "bounce":
        return {"t": t, "f": f, "node": who(), "down": rng.choice([5, 20, 60, 150, 400])}
    if f == "crash_on":
        return {"t": t, "f": f, "node": who(), "msg": rng.choice(MSG_KINDS), "down": rng.choice([1, 5, 20, 150])}
    if f == "skew":
        d = cfg.max_drift
        rate = rng.choice([1 / (1 + d), 1 / (1 + d / 2), 1.0, 1 + d / 2, 1 + d])
        return {"t": t, "f": f, "node": who(), "rate": round(rate, 4)}
    return {"t": t, "f": "heal"}


def random_schedule(rng: random.Random, cfg: SimConfig, swarm: bool = False) -> list[dict]:
    """Uniform random faults. With `swarm`, first draw a fault *profile* for this schedule:
    a random subset of fault kinds and a random density (swarm testing, Groce et al. 2012).
    Omitting some faults entirely is what lets rare interleavings happen: a schedule
    without heals keeps partitions in place, one without restarts keeps nodes down."""
    if not cfg.nemesis:
        return []
    mix, every = fault_mix(cfg), cfg.nemesis_every_ms
    if swarm:
        kinds = [k for k in mix if rng.random() < 0.5] or [rng.choice(list(mix))]
        mix = {k: mix[k] for k in kinds}
        every = rng.choice([(30, 120), (80, 250), (150, 450), every])
    out, t = [], rng.randint(*every)
    while t < cfg.duration_ms:
        out.append(random_event(rng, cfg, t, mix))
        t += rng.randint(*every)
    return out


def schedule_for_seed(seed: int, cfg: SimConfig) -> list[dict]:
    return random_schedule(random.Random(f"{seed}/nemesis"), cfg)


# --------------------------------------------------------------- application
def install(sim: Sim, schedule: list[dict]) -> None:
    for ev in sorted(schedule, key=lambda e: e["t"]):
        if ev["t"] < sim.cfg.duration_ms:
            sim.after(ev["t"] - sim.now, lambda e=ev: apply(sim, e))
    sim.after(sim.cfg.duration_ms - sim.now, lambda: heal_all(sim))


def _resolve(sim: Sim, who: str) -> str | None:
    if who != "leader":
        return who if who in sim.nodes else None
    leaders = [n for n in sim.nodes.values() if n.alive and n.role == "leader"]
    return max(leaders, key=lambda n: n.term).id if leaders else None


def _cut(sim: Sim, a: list[str], b: list[str]) -> None:
    sim.blocked = {frozenset((x, y)) for x in a for y in b if x != y}


def _can_crash(sim: Sim) -> bool:
    dead = sum(not n.alive for n in sim.nodes.values())
    return dead + 1 <= (len(sim.nodes) - 1) // 2          # keep a majority alive


def apply(sim: Sim, ev: dict) -> None:
    f = ev["f"]
    ids = list(sim.nodes)
    done = True
    if f == "partition":
        _cut(sim, ev["groups"][0], ev["groups"][1])
        sim.emit("partition", groups=ev["groups"])
    elif f == "bridge":
        a, b = ev["sides"]
        _cut(sim, a, b)
        sim.emit("partition", groups=[a + [ev["bridge"]], b + [ev["bridge"]]], bridge=ev["bridge"])
    elif f == "isolate":
        n = _resolve(sim, ev["node"])
        if n:
            rest = [i for i in ids if i != n]
            _cut(sim, [n], rest)
            sim.emit("partition", groups=[[n], rest])
        done = n is not None
    elif f in ("crash", "bounce"):
        n = _resolve(sim, ev["node"])
        if f == "bounce":
            done = bool(n) and crash_for(sim, n, ev["down"], "bounce")
        else:
            done = bool(n) and sim.nodes[n].alive and _can_crash(sim)
            if done:
                sim.nodes[n].crash()
    elif f == "restart":
        dead = sorted(i for i in ids if not sim.nodes[i].alive)
        target = dead[0] if ev["node"] == "any" and dead else (ev["node"] if ev["node"] in dead else None)
        done = target is not None
        if target:
            sim.nodes[target].restart()
    elif f == "crash_on":
        n = _resolve(sim, ev["node"])
        done = n is not None
        if n:
            sim.triggers[n] = (ev["msg"], ev["down"])
    elif f == "skew":
        n = _resolve(sim, ev["node"])
        done = n is not None
        if n:
            sim.set_rate(n, ev["rate"])
            sim.emit("skew", node=n, rate=ev["rate"])
    elif f == "heal":
        sim.blocked = set()
        sim.emit("heal")
    sim.feature("fault", f, done, sim.last_fault)
    if done:
        sim.last_fault = f


def crash_for(sim: Sim, n: str, down: int, why: str) -> bool:
    if not (sim.nodes[n].alive and _can_crash(sim)):
        return False
    sim.nodes[n].crash()
    sim.feature("fault_fired", why, sim.nodes[n].role)
    sim.after(down, lambda: _restart(sim, n))
    return True


def _restart(sim: Sim, n: str) -> None:
    if not sim.nodes[n].alive:
        sim.nodes[n].restart()


def heal_all(sim: Sim) -> None:
    sim.blocked = set()
    sim.triggers.clear()
    sim.emit("heal")
    for nid, n in sim.nodes.items():
        if sim.rate(nid) != 1.0:
            sim.set_rate(nid, 1.0)
        if not n.alive:
            n.restart()


# ----------------------------------------------------------------- mutation
def mutate(rng: random.Random, sched: list[dict], cfg: SimConfig, other: list[dict] | None = None) -> list[dict]:
    """One AFL-style havoc step on a schedule."""
    s = [dict(e) for e in sched]
    ops = ["insert", "insert", "delete", "shift", "retime", "tweak", "dup"]
    if other:
        ops.append("splice")
    op = rng.choice(ops) if s else "insert"
    T = cfg.duration_ms
    if op == "insert":
        s.append(random_event(rng, cfg, rng.randrange(1, T)))
    elif op == "delete":
        s.pop(rng.randrange(len(s)))
    elif op == "shift":
        e = rng.choice(s)
        e["t"] = min(T - 1, max(1, e["t"] + rng.choice([-200, -50, -10, 10, 50, 200])))
    elif op == "retime":
        rng.choice(s)["t"] = rng.randrange(1, T)
    elif op == "tweak":
        i = rng.randrange(len(s))
        s[i] = random_event(rng, cfg, s[i]["t"]) if rng.random() < 0.5 else _tweak(rng, s[i], cfg)
    elif op == "dup":
        e = dict(rng.choice(s))
        e["t"] = min(T - 1, e["t"] + rng.choice([5, 30, 100, 300]))
        s.append(e)
    else:  # splice: our prefix + their suffix
        cut = rng.randrange(1, T)
        s = [e for e in s if e["t"] < cut] + [dict(e) for e in other if e["t"] >= cut]
    s.sort(key=lambda e: e["t"])
    return s


def _tweak(rng: random.Random, e: dict, cfg: SimConfig) -> dict:
    e = dict(e)
    if "down" in e:
        e["down"] = rng.choice([1, 5, 20, 60, 150, 400])
    elif "msg" in e and rng.random() < 0.5:
        e["msg"] = rng.choice(MSG_KINDS)
    elif "rate" in e:
        d = cfg.max_drift
        e["rate"] = round(rng.choice([1 / (1 + d), 1 + d, 1.0]), 4)
    elif "node" in e and e["node"] != "any":
        e["node"] = rng.choice(["leader", *node_ids(cfg)])
    return e
