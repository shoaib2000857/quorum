"""Clients (Jepsen-style history recording) and the nemesis (fault injector)."""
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

    def start(self) -> None:
        self.sim.after(self.sim.rng.randint(0, 50), self._next)

    def _next(self) -> None:
        if self.sim.now >= self.sim.cfg.duration_ms:
            return
        rng = self.sim.rng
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

    def _send(self) -> None:
        rec = self.cur
        nodes = list(self.sim.nodes)
        target = self.leader_guess if self.leader_guess in self.sim.nodes else self.sim.rng.choice(nodes)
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
        self.sim.after(self.sim.rng.randint(5, 40), self._next)

    def _resend(self, oid: int) -> None:
        if self.cur and self.cur["op_id"] == oid and self.cur["status"] == "pending":
            self._send()

    def _timeout(self, oid: int) -> None:
        rec = self.cur
        if rec and rec["op_id"] == oid and rec["status"] == "pending":
            rec["status"] = "info"            # indeterminate
            self.proc += 1
            self.leader_guess = None
            self._next()


class Nemesis:
    """Random but seeded fault schedule: partitions, leader isolation, crashes."""

    def __init__(self, sim: Sim) -> None:
        self.sim = sim

    def start(self) -> None:
        self._schedule()

    def _schedule(self) -> None:
        self.sim.after(self.sim.rng.randint(*self.sim.cfg.nemesis_every_ms), self._act)

    def _act(self) -> None:
        sim, rng = self.sim, self.sim.rng
        if sim.now >= sim.cfg.duration_ms:
            return self._heal_all()
        ids = list(sim.nodes)
        dead = [i for i in ids if not sim.nodes[i].alive]
        action = rng.choices(["partition", "isolate_leader", "crash", "restart", "heal"],
                             weights=[3, 3, 2, 3 if dead else 0, 2])[0]
        if action == "partition":
            rng.shuffle(ids)
            cut = rng.randint(1, len(ids) - 1)
            sim.group = {n: (0 if i < cut else 1) for i, n in enumerate(ids)}
            sim.emit("partition", groups=[ids[:cut], ids[cut:]])
        elif action == "isolate_leader":
            leaders = [i for i in ids if sim.nodes[i].alive and sim.nodes[i].role == "leader"]
            if leaders:
                sim.group = {n: (1 if n == leaders[0] else 0) for n in ids}
                sim.emit("partition", groups=[[leaders[0]], [n for n in ids if n != leaders[0]]])
        elif action == "crash":
            alive = [i for i in ids if sim.nodes[i].alive]
            if len(dead) + 1 <= (len(ids) - 1) // 2:     # keep a majority alive
                sim.nodes[rng.choice(alive)].crash()
        elif action == "restart":
            sim.nodes[rng.choice(dead)].restart()
        else:
            sim.group = {}
            sim.emit("heal")
        self._schedule()

    def _heal_all(self) -> None:
        self.sim.group = {}
        self.sim.emit("heal")
        for n in self.sim.nodes.values():
            if not n.alive:
                n.restart()
