"""Clients: Jepsen-style history recording. Faults live in nemesis.py."""
from __future__ import annotations

from .sim import Sim


class Client:
    """One outstanding op at a time. A timed-out op is recorded as *indeterminate*
    (it may or may not have taken effect) and the client continues as a fresh
    logical process, exactly as Jepsen does."""

    def __init__(self, cid: str, sim: Sim) -> None:
        self.id, self.sim = cid, sim
        self.op_id = 0
        self.proc = 0
        self.leader_guess: str | None = None
        self.cur: dict | None = None
        self.target: str | None = None

    def start(self) -> None:
        self.sim.after(self.sim.workload.randint(0, 50), self._next)

    def _next(self) -> None:
        if self.sim.now >= self.sim.cfg.duration_ms:
            return
        rng = self.sim.workload
        self.op_id += 1
        f = rng.choices(["read", "write", "cas"], weights=[4, 4, 2])[0]
        key = rng.choice(self.sim.cfg.keys)
        if f == "write":
            value = rng.randint(0, 4)
        elif f == "cas":
            value = (rng.randint(0, 4), rng.randint(0, 4))
        else:
            value = None
        rec = {"proc": f"{self.id}/{self.proc}", "client": self.id, "op_id": self.op_id, "f": f,
               "key": key, "value": value, "invoke": self.sim.now, "ret": None, "out": None, "status": "pending"}
        self.sim.history.append(rec)
        self.cur = rec
        self._send()
        oid = self.op_id
        self.sim.after(self.sim.cfg.client_timeout_ms, lambda: self._timeout(oid))
        if self.sim.cfg.client_retry_ms:
            self.sim.after(self.sim.cfg.client_retry_ms, lambda: self._failover(oid))

    def _send(self) -> None:
        rec = self.cur
        nodes = list(self.sim.nodes)
        target = self.leader_guess if self.leader_guess in self.sim.nodes else self.sim.workload.choice(nodes)
        self.target = target
        cmd = {"client": self.id, "op_id": rec["op_id"], "f": rec["f"], "key": rec["key"], "value": rec["value"]}
        self.sim.send(self.id, target, {"type": "client_req", "cmd": cmd, "term": 0})

    def handle(self, m: dict) -> None:
        rec = self.cur
        if rec is None or m["op_id"] != rec["op_id"] or rec["status"] != "pending":
            return
        if not m["ok"]:
            self.leader_guess = m.get("leader") or None
            self.sim.after(10, lambda oid=rec["op_id"]: self._resend(oid))
            return
        rec.update(ret=self.sim.now, out=m["value"], status="ok")
        self.leader_guess = m["from"]
        self.sim.after(self.sim.workload.randint(5, 40), self._next)

    def _resend(self, oid: int) -> None:
        if self.cur and self.cur["op_id"] == oid and self.cur["status"] == "pending":
            self._send()

    def _failover(self, oid: int) -> None:
        """No answer yet: try another node with the same op id (sessions keep writes exactly-once)."""
        rec = self.cur
        if not (rec and rec["op_id"] == oid and rec["status"] == "pending"):
            return
        others = [n for n in self.sim.nodes if n != self.target]
        self.leader_guess = self.sim.workload.choice(others) if others else None
        self._send()
        self.sim.after(self.sim.cfg.client_retry_ms, lambda: self._failover(oid))

    def _timeout(self, oid: int) -> None:
        rec = self.cur
        if rec and rec["op_id"] == oid and rec["status"] == "pending":
            rec["status"] = "info"            # indeterminate
            self.proc += 1
            self.leader_guess = None
            self._next()
