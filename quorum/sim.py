"""Deterministic discrete-event simulator.

Every source of nondeterminism (network latency, drops, duplication, timers,
client think-time, fault injection) flows from one seeded RNG, so any run is
exactly reproducible from (seed, config). This is the FoundationDB / TigerBeetle
"deterministic simulation testing" idea at small scale.
"""
from __future__ import annotations

import heapq
import random
from dataclasses import dataclass, field
from typing import Any, Callable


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
    client_timeout_ms: int = 400
    keys: tuple[str, ...] = ("x", "y")
    nemesis: bool = True
    nemesis_every_ms: tuple[int, int] = (250, 700)
    bug: str | None = None         # None | "stale_reads" | "forget_vote" | "commit_old_terms"
    max_trace_msgs: int = 8000


@dataclass
class Sim:
    seed: int
    cfg: SimConfig = field(default_factory=SimConfig)

    def __post_init__(self) -> None:
        self.rng = random.Random(self.seed)
        self.now = 0
        self._q: list[tuple[int, int, Callable[[], None]]] = []
        self._seq = 0
        self.nodes: dict[str, Any] = {}
        self.clients: dict[str, Any] = {}
        self.group: dict[str, int] = {}          # partition group per node
        self.trace: list[dict] = []
        self.history: list[dict] = []
        self.violations: list[dict] = []
        self.leader_of_term: dict[int, str] = {}
        self.committed: dict[int, tuple[int, Any]] = {}
        self.msg_count = 0

    # ---- scheduling -------------------------------------------------------
    def after(self, dt: int, fn: Callable[[], None]) -> None:
        self._seq += 1
        heapq.heappush(self._q, (self.now + max(0, int(dt)), self._seq, fn))

    def run(self, until: int) -> None:
        while self._q and self._q[0][0] <= until:
            t, _, fn = heapq.heappop(self._q)
            self.now = t
            fn()
        self.now = until

    # ---- network ----------------------------------------------------------
    def can_talk(self, a: str, b: str) -> bool:
        if a in self.clients or b in self.clients:
            return True
        return self.group.get(a, 0) == self.group.get(b, 0)

    def send(self, src: str, dst: str, msg: dict) -> None:
        self.msg_count += 1
        if not self.can_talk(src, dst) or self.rng.random() < self.cfg.drop_p:
            self._log_msg(src, dst, msg, None)
            return
        copies = 2 if self.rng.random() < self.cfg.dup_p else 1
        for _ in range(copies):
            delay = self.rng.randint(*self.cfg.latency_ms)
            self._log_msg(src, dst, msg, self.now + delay)
            self.after(delay, lambda d=dst, m=msg: self._deliver(d, m))

    def _deliver(self, dst: str, msg: dict) -> None:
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

    def violation(self, kind: str, **kw) -> None:
        self.violations.append({"t": self.now, "kind": kind, **kw})
        self.emit("violation", kind=kind, **kw)
