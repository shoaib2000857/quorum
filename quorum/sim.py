"""Deterministic discrete-event simulator.

Every source of nondeterminism (network latency, drops, duplication, timers,
client think-time, fault injection) flows from seeded RNGs, so any run is
exactly reproducible from (seed, config, fault schedule). This is the
FoundationDB / TigerBeetle "deterministic simulation testing" idea at small
scale.

Randomness is split into independent *streams* (network, timers, clients).
Faults are not drawn during the run at all: they come from an explicit
schedule (see nemesis.py). Deleting one fault from a schedule therefore leaves
every other random choice unchanged, which is what makes shrinking and
coverage-guided mutation meaningful.

Each node has its own clock that may run fast or slow (clock-skew faults).
Node timers are expressed in local time; the simulator converts them to real
time. Leader leases depend on this.
"""
from __future__ import annotations

import heapq
import random
from dataclasses import dataclass, field
from typing import Any, Callable

BUGS = ("stale_reads", "forget_vote", "commit_old_terms", "lease_no_margin", "readindex_no_noop")
READ_PATHS = ("log", "readindex", "lease")


@dataclass
class SimConfig:
    nodes: int = 5
    clients: int = 4
    duration_ms: int = 6000
    settle_ms: int = 1500          # fault-free tail so the cluster can converge
    latency_ms: tuple[int, int] = (2, 20)
    drop_p: float = 0.02
    dup_p: float = 0.01
    election_ms: tuple[int, int] = (150, 300)
    heartbeat_ms: int = 50
    client_timeout_ms: int = 400   # after this an op is recorded as indeterminate
    client_retry_ms: int = 100     # unanswered requests fail over to another node
    keys: tuple[str, ...] = ("x", "y")
    reads: str = "readindex"       # log | readindex | lease
    max_drift: float = 0.5         # clock rates stay within [1/(1+d), 1+d]
    snapshot_every: int = 64       # compact the log every N applied entries (0 = never)
    leader_noop: bool = True       # new leaders append a no-op (masks the Figure-8 bug)
    nemesis: bool = True
    nemesis_every_ms: tuple[int, int] = (250, 700)
    skew: bool = True              # allow clock-skew faults in generated schedules
    bug: str | None = None         # None | one of BUGS
    max_trace_msgs: int = 8000

    def __post_init__(self) -> None:
        if self.bug is not None and self.bug not in BUGS:
            raise ValueError(f"unknown bug {self.bug!r}")
        if self.reads not in READ_PATHS:
            raise ValueError(f"unknown read path {self.reads!r}")
        self.latency_ms = tuple(self.latency_ms)
        self.election_ms = tuple(self.election_ms)
        self.nemesis_every_ms = tuple(self.nemesis_every_ms)
        self.keys = tuple(self.keys)


def stream(seed: int, name: str) -> random.Random:
    return random.Random(f"{seed}/{name}")


@dataclass
class Sim:
    seed: int
    cfg: SimConfig = field(default_factory=SimConfig)

    def __post_init__(self) -> None:
        self.net = stream(self.seed, "net")
        self.timers = stream(self.seed, "timers")
        self.workload = stream(self.seed, "clients")
        self.now = 0
        self._q: list[tuple[int, int, Callable[[], None]]] = []
        self._seq = 0
        self.nodes: dict[str, Any] = {}
        self.clients: dict[str, Any] = {}
        self.blocked: set[frozenset[str]] = set()   # node pairs that cannot talk
        self.muted: set[str] = set()                # nodes clients cannot reach
        self.trace: list[dict] = []
        self.history: list[dict] = []
        self.violations: list[dict] = []
        self.leader_of_term: dict[int, str] = {}
        self.committed: dict[int, tuple[int, Any]] = {}
        self.votes_cast: dict[tuple[str, int], str] = {}
        self.coverage: set[tuple] = set()
        self.last_fault = "none"
        self.msg_count = 0
        self.triggers: dict[str, tuple[str, int]] = {}   # node -> (message kind, down ms)
        # per-node clocks: local = base_local + (now - base_real) * rate
        self._clock: dict[str, tuple[float, int, float]] = {}

    # ---- scheduling -------------------------------------------------------
    def after(self, dt: float, fn: Callable[[], None]) -> None:
        self._seq += 1
        heapq.heappush(self._q, (self.now + max(0, int(round(dt))), self._seq, fn))

    def run(self, until: int) -> None:
        while self._q and self._q[0][0] <= until:
            t, _, fn = heapq.heappop(self._q)
            self.now = t
            fn()
        self.now = until

    # ---- clocks -----------------------------------------------------------
    def rate(self, node: str) -> float:
        return self._clock.get(node, (0.0, 0, 1.0))[2]

    def local_now(self, node: str) -> float:
        base_local, base_real, rate = self._clock.get(node, (0.0, 0, 1.0))
        return base_local + (self.now - base_real) * rate

    def set_rate(self, node: str, rate: float) -> None:
        self._clock[node] = (self.local_now(node), self.now, rate)

    def after_local(self, node: str, dt_local: float, fn: Callable[[], None]) -> None:
        """Fire after `dt_local` ms of the node's own clock."""
        self.after(dt_local / self.rate(node), fn)

    # ---- network ----------------------------------------------------------
    def can_talk(self, a: str, b: str) -> bool:
        if a in self.clients or b in self.clients:
            return not (self.muted & {a, b})       # scripted scenarios can hide nodes from clients
        return frozenset((a, b)) not in self.blocked

    def send(self, src: str, dst: str, msg: dict) -> None:
        self.msg_count += 1
        trig = self.triggers.get(src)
        if trig and trig[0] == msg["type"]:
            del self.triggers[src]
            self.after(0, lambda: self._fire_trigger(src, trig[1]))
        if not self.can_talk(src, dst) or self.net.random() < self.cfg.drop_p:
            self._log_msg(src, dst, msg, None)
            return
        copies = 2 if self.net.random() < self.cfg.dup_p else 1
        for _ in range(copies):
            delay = self.net.randint(*self.cfg.latency_ms)
            self._log_msg(src, dst, msg, self.now + delay)
            self.after(delay, lambda s=src, d=dst, m=msg: self._deliver(s, d, m))

    def _fire_trigger(self, node: str, down: int) -> None:
        """Crash `node` just after the protocol step that sent the message (BUGGIFY-style)."""
        from .nemesis import crash_for
        crash_for(self, node, down, "crash_on")

    def _deliver(self, src: str, dst: str, msg: dict) -> None:
        if not self.can_talk(src, dst):          # link cut while the packet was in flight
            return
        target = self.nodes.get(dst) or self.clients.get(dst)
        if target is not None:
            target.handle(msg)

    def _log_msg(self, src, dst, msg, deliver_at) -> None:
        if self.msg_count > self.cfg.max_trace_msgs:
            return
        self.trace.append({"t": self.now, "ev": "msg", "src": src, "dst": dst,
                           "kind": msg["type"], "at": deliver_at,
                           "n": len(msg.get("entries") or [])})

    # ---- bookkeeping ------------------------------------------------------
    def emit(self, ev: str, **kw) -> None:
        self.trace.append({"t": self.now, "ev": ev, **kw})

    def feature(self, *f) -> None:
        """Record an abstract state feature for coverage-guided search."""
        self.coverage.add(f)

    def violation(self, kind: str, **kw) -> None:
        if sum(v["kind"] == kind for v in self.violations) >= 3:     # a cascade, not news
            return
        self.violations.append({"t": self.now, "kind": kind, **kw})
        self.emit("violation", kind=kind, **kw)


def bucket(n: int) -> int:
    """AFL-style hit-count bucket."""
    for b in (0, 1, 2, 3, 4, 8, 16, 32, 128):
        if n <= b:
            return b
    return 999
