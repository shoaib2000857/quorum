"""Raft consensus (Ongaro & Ousterhout, 2014) with a replicated KV state machine.

Implements leader election, log replication, the Figure-8 commit rule,
leader no-op on election, client sessions for exactly-once semantics, and
crash/restart with persistent (term, votedFor, log). Three deliberately
injectable bugs exist so the test harness can prove it catches real faults:

  stale_reads       leader answers reads from local state without a quorum
  forget_vote       votedFor is not persisted across a crash
  commit_old_terms  leader counts replicas for entries from earlier terms
"""
from __future__ import annotations

from typing import Any

from .sim import Sim

FOLLOWER, CANDIDATE, LEADER = "follower", "candidate", "leader"
MAX_BATCH = 32


class Node:
    def __init__(self, nid: str, peers: list[str], sim: Sim) -> None:
        self.id, self.peers, self.sim, self.cfg = nid, peers, sim, sim.cfg
        # persistent state (survives crashes)
        self.term = 0
        self.voted_for: str | None = None
        self.log: list[dict] = []          # 1-indexed in Raft terms: log[i-1]
        # liveness
        self.alive = True
        self.epoch = 0                     # invalidates stale election timers
        self.hb_epoch = 0                  # invalidates stale heartbeat loops
        self._reset_volatile()

    # ------------------------------------------------------------------ util
    @property
    def n(self) -> int:
        return len(self.peers) + 1

    def last_index(self) -> int:
        return len(self.log)

    def term_at(self, i: int) -> int:
        return 0 if i <= 0 or i > len(self.log) else self.log[i - 1]["term"]

    def _reset_volatile(self) -> None:
        self.role = FOLLOWER
        self.leader: str | None = None
        self.commit = 0
        self.applied = 0
        self.kv: dict[str, Any] = {}
        self.sessions: dict[str, tuple[int, Any]] = {}
        self.votes: set[str] = set()
        self.next: dict[str, int] = {}
        self.match: dict[str, int] = {}
        self.pending: dict[int, tuple[str, int]] = {}
        self._arm_election_timer()

    def _set_role(self, role: str) -> None:
        if role != self.role:
            self.role = role
            self.sim.emit("role", node=self.id, role=role, term=self.term)
        if role != LEADER:
            self.pending.clear()

    def send(self, dst: str, **msg) -> None:
        msg.setdefault("term", self.term)
        msg["from"] = self.id
        self.sim.send(self.id, dst, msg)

    # ---------------------------------------------------------------- timers
    def _arm_election_timer(self) -> None:
        self.epoch += 1
        e = self.epoch
        self.sim.after(self.sim.rng.randint(*self.cfg.election_ms), lambda: self._election_timeout(e))

    def _election_timeout(self, e: int) -> None:
        if self.alive and e == self.epoch and self.role != LEADER:
            self._start_election()

    def _heartbeat(self, e: int) -> None:
        if not (self.alive and e == self.hb_epoch and self.role == LEADER):
            return
        for p in self.peers:
            self._send_append(p)
        self.sim.after(self.cfg.heartbeat_ms, lambda: self._heartbeat(e))

    # -------------------------------------------------------------- election
    def _step_down(self, term: int) -> None:
        if term > self.term:
            self.term, self.voted_for = term, None
        self._set_role(FOLLOWER)

    def _start_election(self) -> None:
        self.term += 1
        self.voted_for = self.id
        self.votes = {self.id}
        self.leader = None
        self.role = CANDIDATE
        self.pending.clear()
        self.sim.emit("role", node=self.id, role=CANDIDATE, term=self.term)
        self._arm_election_timer()
        for p in self.peers:
            self.send(p, type="vote_req", last_index=self.last_index(), last_term=self.term_at(self.last_index()))
        if self.n == 1:
            self._become_leader()

    def _become_leader(self) -> None:
        prev = self.sim.leader_of_term.get(self.term)
        if prev is not None and prev != self.id:
            self.sim.violation("election_safety", term=self.term, leaders=[prev, self.id])
        self.sim.leader_of_term[self.term] = self.id
        self._set_role(LEADER)
        self.leader = self.id
        self.next = {p: self.last_index() + 1 for p in self.peers}
        self.match = {p: 0 for p in self.peers}
        self.log.append({"term": self.term, "cmd": None})      # no-op commits prior entries
        self.hb_epoch += 1
        self._heartbeat(self.hb_epoch)

    # ------------------------------------------------------------ messaging
    def handle(self, msg: dict) -> None:
        if not self.alive:
            return
        kind = msg["type"]
        if kind == "client_req":
            return self._on_client(msg)
        if msg["term"] > self.term:
            self._step_down(msg["term"])
        getattr(self, "_on_" + kind)(msg)

    def _on_vote_req(self, m: dict) -> None:
        my_last = self.last_index()
        up_to_date = (m["last_term"], m["last_index"]) >= (self.term_at(my_last), my_last)
        grant = (m["term"] == self.term and self.voted_for in (None, m["from"]) and up_to_date)
        if grant:
            self.voted_for = m["from"]
            self._arm_election_timer()
        self.send(m["from"], type="vote_resp", granted=grant)

    def _on_vote_resp(self, m: dict) -> None:
        if self.role != CANDIDATE or m["term"] != self.term or not m["granted"]:
            return
        self.votes.add(m["from"])
        if len(self.votes) * 2 > self.n:
            self._become_leader()

    def _send_append(self, p: str) -> None:
        prev = self.next[p] - 1
        entries = [dict(e) for e in self.log[prev:prev + MAX_BATCH]]
        self.send(p, type="append", prev_index=prev, prev_term=self.term_at(prev),
                  entries=entries, leader_commit=self.commit)

    def _on_append(self, m: dict) -> None:
        if m["term"] < self.term:
            return self.send(m["from"], type="append_resp", success=False, match=0, hint=self.last_index())
        if self.role != FOLLOWER:
            self._set_role(FOLLOWER)
        self.leader = m["from"]
        self._arm_election_timer()
        prev = m["prev_index"]
        if prev > self.last_index() or self.term_at(prev) != m["prev_term"]:
            hint = min(prev - 1, self.last_index())
            return self.send(m["from"], type="append_resp", success=False, match=0, hint=max(hint, 0))
        for j, e in enumerate(m["entries"]):
            idx = prev + 1 + j
            if idx <= self.last_index():
                if self.term_at(idx) == e["term"]:
                    continue                      # never truncate on a reordered stale message
                del self.log[idx - 1:]
            self.log.append(e)
        match = prev + len(m["entries"])
        if m["leader_commit"] > self.commit:
            self.commit = min(m["leader_commit"], match)
            self._apply()
        self.send(m["from"], type="append_resp", success=True, match=match, hint=match)

    def _on_append_resp(self, m: dict) -> None:
        if self.role != LEADER or m["term"] != self.term:
            return
        p = m["from"]
        if m["success"]:
            self.match[p] = max(self.match[p], m["match"])
            self.next[p] = max(self.next[p], m["match"] + 1)
            self._advance_commit()
        else:
            self.next[p] = max(1, min(self.next[p] - 1, m["hint"] + 1))
            self._send_append(p)

    def _advance_commit(self) -> None:
        for idx in range(self.last_index(), self.commit, -1):
            if self.term_at(idx) != self.term and self.cfg.bug != "commit_old_terms":
                break                                 # Figure 8: only count current-term entries
            replicas = 1 + sum(1 for p in self.peers if self.match[p] >= idx)
            if replicas * 2 > self.n:
                self.commit = idx
                self._apply()
                return

    # --------------------------------------------------------- state machine
    def _apply(self) -> None:
        while self.applied < self.commit:
            self.applied += 1
            e = self.log[self.applied - 1]
            key = (e["term"], None if e["cmd"] is None else (e["cmd"]["client"], e["cmd"]["op_id"]))
            seen = self.sim.committed.setdefault(self.applied, key)
            if seen != key:
                self.sim.violation("state_machine_safety", index=self.applied, a=str(seen), b=str(key), node=self.id)
            result = self._sm_apply(e["cmd"])
            want = self.pending.pop(self.applied, None)
            if want and e["cmd"] and want == (e["cmd"]["client"], e["cmd"]["op_id"]):
                self.send(want[0], type="client_resp", op_id=want[1], ok=True, value=result)

    def _sm_apply(self, cmd: dict | None) -> Any:
        if cmd is None:
            return None
        last = self.sessions.get(cmd["client"])
        if last and last[0] >= cmd["op_id"]:
            return last[1]                            # exactly-once via client sessions
        f, k = cmd["f"], cmd["key"]
        if f == "write":
            self.kv[k] = cmd["value"]; res = "ok"
        elif f == "read":
            res = self.kv.get(k)
        else:  # cas
            old, new = cmd["value"]
            res = self.kv.get(k) == old
            if res:
                self.kv[k] = new
        self.sessions[cmd["client"]] = (cmd["op_id"], res)
        return res

    # ---------------------------------------------------------------- client
    def _on_client(self, m: dict) -> None:
        cmd = m["cmd"]
        if self.role != LEADER:
            return self.send(cmd["client"], type="client_resp", op_id=cmd["op_id"], ok=False, leader=self.leader)
        if cmd["f"] == "read" and self.cfg.bug == "stale_reads":
            return self.send(cmd["client"], type="client_resp", op_id=cmd["op_id"], ok=True, value=self.kv.get(cmd["key"]))
        self.log.append({"term": self.term, "cmd": cmd})
        self.pending[self.last_index()] = (cmd["client"], cmd["op_id"])
        for p in self.peers:
            self._send_append(p)
        if self.n == 1:
            self._advance_commit()

    # ---------------------------------------------------------------- faults
    def crash(self) -> None:
        self.alive = False
        self.epoch += 1
        self.hb_epoch += 1
        self.sim.emit("crash", node=self.id)

    def restart(self) -> None:
        if self.cfg.bug == "forget_vote":
            self.voted_for = None
        self.alive = True
        self._reset_volatile()
        self.sim.emit("restart", node=self.id)
        self.sim.emit("role", node=self.id, role=FOLLOWER, term=self.term)
