"""Raft consensus (Ongaro & Ousterhout, 2014) with a replicated KV state machine.

Implemented:
  * leader election, with "leader stickiness" (dissertation 4.2.3): a server
    that heard from a live leader within the minimum election timeout ignores
    RequestVote, so partitioned servers cannot disrupt the cluster
  * log replication with conflict hints, and the Figure-8 commit rule
  * a leader no-op on election
  * client sessions, for exactly-once writes
  * snapshots / log compaction with InstallSnapshot
  * three read paths: through the log, ReadIndex (dissertation 6.4), and leader
    leases bounded by clock drift (6.4.1)
  * crash/restart with persistent (term, votedFor, log, snapshot)
  * online invariants: Election Safety, State Machine Safety, Leader
    Completeness, plus ghost-state checks an observer of the whole cluster can
    make: one vote per server per term, a committed entry is never truncated
    from any log, and no newer leader exists while a lease read is served

Five deliberately injectable bugs, each a real-world Raft pitfall:

  stale_reads        leader answers reads from local state with no quorum check
  forget_vote        votedFor is not persisted across a crash
  commit_old_terms   leader counts replicas for entries from earlier terms (Figure 8)
  lease_no_margin    lease length ignores clock drift
  readindex_no_noop  ReadIndex is served before the leader has committed an entry
                     in its own term, so its commit index may be stale
"""
from __future__ import annotations

from typing import Any

from .sim import Sim, bucket

FOLLOWER, CANDIDATE, LEADER = "follower", "candidate", "leader"
MAX_BATCH = 32


class Node:
    def __init__(self, nid: str, peers: list[str], sim: Sim) -> None:
        self.id, self.peers, self.sim, self.cfg = nid, peers, sim, sim.cfg
        # persistent state (survives crashes)
        self.term = 0
        self.voted_for: str | None = None
        self.log: list[dict] = []          # entries snap_index+1 .. last_index
        self.snap_index = 0
        self.snap_term = 0
        self.snap_kv: dict[str, Any] = {}
        self.snap_sessions: dict[str, tuple[int, Any]] = {}
        # liveness
        self.alive = True
        self.epoch = 0                     # invalidates stale election timers
        self.hb_epoch = 0                  # invalidates stale heartbeat loops
        self.restarted_term = -1           # term at last restart (coverage only)
        self._reset_volatile()

    # ------------------------------------------------------------------ util
    @property
    def n(self) -> int:
        return len(self.peers) + 1

    def last_index(self) -> int:
        return self.snap_index + len(self.log)

    def term_at(self, i: int) -> int | None:
        if i <= 0:
            return 0
        if i == self.snap_index:
            return self.snap_term
        if i < self.snap_index or i > self.last_index():
            return None
        return self.log[i - self.snap_index - 1]["term"]

    def entry(self, i: int) -> dict:
        return self.log[i - self.snap_index - 1]

    def local(self) -> float:
        return self.sim.local_now(self.id)

    def _reset_volatile(self) -> None:
        self.role = FOLLOWER
        self.leader: str | None = None
        self.commit = self.snap_index
        self.applied = self.snap_index
        self.kv: dict[str, Any] = dict(self.snap_kv)
        self.sessions: dict[str, tuple[int, Any]] = dict(self.snap_sessions)
        self.votes: set[str] = set()
        self.next: dict[str, int] = {}
        self.match: dict[str, int] = {}
        self.pending: dict[int, tuple[str, int]] = {}
        self.heard_local = -1e18           # local time we last heard from a leader
        # leader read state
        self.round = 0
        self.round_sent: dict[int, float] = {}
        self.acked: dict[str, int] = {}
        self.reads: list[dict] = []
        self.lease_until = -1e18
        self._arm_election_timer()

    def _set_role(self, role: str) -> None:
        if role != self.role:
            self.sim.feature("role", self.role, role, self.sim.last_fault)
            self.role = role
            self.sim.emit("role", node=self.id, role=role, term=self.term)
            leaders = {nd.term for nd in self.sim.nodes.values() if nd.alive and nd.role == LEADER}
            self.sim.feature("leaders", len(leaders))
        if role != LEADER:
            self.pending.clear()
            self.reads.clear()
            self.lease_until = -1e18

    def send(self, dst: str, **msg) -> None:
        msg.setdefault("term", self.term)
        msg["from"] = self.id
        self.sim.send(self.id, dst, msg)

    def reply(self, client: str, op_id: int, **kw) -> None:
        self.send(client, type="client_resp", op_id=op_id, **kw)

    # ---------------------------------------------------------------- timers
    def _arm_election_timer(self) -> None:
        self.epoch += 1
        e = self.epoch
        self.sim.after_local(self.id, self.sim.timers.randint(*self.cfg.election_ms),
                             lambda: self._election_timeout(e))

    def _election_timeout(self, e: int) -> None:
        if self.alive and e == self.epoch and self.role != LEADER:
            self._start_election()

    def _heartbeat(self, e: int) -> None:
        if not (self.alive and e == self.hb_epoch and self.role == LEADER):
            return
        self._broadcast()
        self.sim.after_local(self.id, self.cfg.heartbeat_ms, lambda: self._heartbeat(e))

    def _broadcast(self) -> None:
        self.round += 1
        self.round_sent[self.round] = self.local()
        self.round_sent.pop(self.round - 64, None)
        for p in self.peers:
            self._send_append(p)
        if self.n == 1:
            self._on_quorum_round()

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
        was = self.role
        self._set_role(CANDIDATE)
        if was == CANDIDATE:                   # re-election: record the new term
            self.sim.emit("role", node=self.id, role=CANDIDATE, term=self.term)
        self._arm_election_timer()
        for p in self.peers:
            self.send(p, type="vote_req", last_index=self.last_index(), last_term=self.term_at(self.last_index()))
        if self.n == 1:
            self._become_leader()

    def _become_leader(self) -> None:
        sim = self.sim
        prev = sim.leader_of_term.get(self.term)
        if prev is not None and prev != self.id:
            sim.violation("election_safety", term=self.term, leaders=[prev, self.id])
        sim.leader_of_term[self.term] = self.id
        # Leader Completeness: every committed entry must be in the new leader's log
        for idx, (t, _) in sim.committed.items():
            if idx > self.snap_index and self.term_at(idx) != t:
                sim.violation("leader_completeness", term=self.term, node=self.id, index=idx)
                break
        self._set_role(LEADER)
        self.leader = self.id
        self.next = {p: self.last_index() + 1 for p in self.peers}
        self.match = {p: 0 for p in self.peers}
        self.acked = {p: 0 for p in self.peers}
        sim.feature("elected", bucket(len(self.votes)), bucket(self.last_index() - self.commit))
        if self.cfg.leader_noop:
            self.log.append({"term": self.term, "cmd": None})  # no-op commits prior entries
        self.hb_epoch += 1
        self._heartbeat(self.hb_epoch)

    # ------------------------------------------------------------ messaging
    def handle(self, msg: dict) -> None:
        if not self.alive:
            return
        kind = msg["type"]
        if kind == "client_req":
            return self._on_client(msg)
        if kind == "vote_req" and self._sticky():
            self.sim.feature("vote_ignored_sticky")
            return                         # dissertation 4.2.3: don't even update term
        if msg["term"] > self.term:
            self._step_down(msg["term"])
        getattr(self, "_on_" + kind)(msg)

    def _sticky(self) -> bool:
        if self.role == LEADER:
            return False
        quiet = self.local() - self.heard_local < self.cfg.election_ms[0]
        return quiet and (self.leader is not None or self.cfg.reads == "lease")

    def _on_vote_req(self, m: dict) -> None:
        my_last = self.last_index()
        up_to_date = (m["last_term"], m["last_index"]) >= (self.term_at(my_last), my_last)
        grant = (m["term"] == self.term and self.voted_for in (None, m["from"]) and up_to_date)
        self.sim.feature("vote", grant, self.restarted_term == self.term,
                         (m["last_term"], m["last_index"]) > (self.term_at(my_last), my_last))
        if grant:
            # ghost invariant: one vote per server per term
            prev = self.sim.votes_cast.setdefault((self.id, self.term), m["from"])
            if prev != m["from"]:
                self.sim.violation("double_vote", node=self.id, term=self.term, candidates=[prev, m["from"]])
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
        if prev < self.snap_index:
            self.sim.feature("send_snapshot")
            return self.send(p, type="snapshot", index=self.snap_index, snap_term=self.snap_term,
                             kv=dict(self.snap_kv), sessions=dict(self.snap_sessions), round=self.round)
        lo = prev - self.snap_index
        entries = [dict(e) for e in self.log[lo:lo + MAX_BATCH]]
        self.send(p, type="append", prev_index=prev, prev_term=self.term_at(prev),
                  entries=entries, leader_commit=self.commit, round=self.round)

    def _heard_leader(self, m: dict) -> None:
        if self.role != FOLLOWER:
            self._set_role(FOLLOWER)
        self.leader = m["from"]
        self.heard_local = self.local()
        self._arm_election_timer()

    def _on_append(self, m: dict) -> None:
        if m["term"] < self.term:
            self.sim.feature("append_reject", "stale_term")
            return self.send(m["from"], type="append_resp", success=False, match=0,
                             hint=self.last_index(), round=m["round"])
        self._heard_leader(m)
        prev, prev_term, entries = m["prev_index"], m["prev_term"], m["entries"]
        if prev < self.snap_index:                     # prefix already compacted (committed)
            skip = self.snap_index - prev
            entries, prev, prev_term = entries[skip:], self.snap_index, self.snap_term
        if prev > self.last_index() or self.term_at(prev) != prev_term:
            self.sim.feature("append_reject", "missing" if prev > self.last_index() else "conflict")
            hint = max(min(prev - 1, self.last_index()), self.snap_index)
            return self.send(m["from"], type="append_resp", success=False, match=0, hint=hint, round=m["round"])
        for j, e in enumerate(entries):
            idx = prev + 1 + j
            if idx <= self.last_index():
                if self.term_at(idx) == e["term"]:
                    continue                      # never truncate on a reordered stale message
                gone = [i for i in range(idx, self.last_index() + 1)
                        if self.sim.committed.get(i, (None,))[0] == self.term_at(i)]
                if idx <= self.commit or gone:
                    # ghost invariant: an entry the cluster committed is never removed from a log
                    self.sim.violation("committed_truncated", node=self.id, index=gone[0] if gone else idx)
                self.sim.feature("truncate", bucket(self.last_index() - idx + 1), idx <= self.commit)
                del self.log[idx - self.snap_index - 1:]
            self.log.append(e)
        match = prev + len(entries)
        if m["leader_commit"] > self.commit:
            self.commit = max(self.commit, min(m["leader_commit"], match))
            self._apply()
        self.send(m["from"], type="append_resp", success=True, match=match, hint=match, round=m["round"])

    def _on_snapshot(self, m: dict) -> None:
        if m["term"] < self.term:
            return self.send(m["from"], type="append_resp", success=False, match=0,
                             hint=self.last_index(), round=m["round"])
        self._heard_leader(m)
        idx, t = m["index"], m["snap_term"]
        if idx > self.snap_index:
            self.sim.feature("install_snapshot", idx <= self.last_index())
            if self.term_at(idx) == t:
                self.log = self.log[idx - self.snap_index:]          # keep the matching suffix
            else:
                self.log = []
            self.snap_index, self.snap_term = idx, t
            self.snap_kv, self.snap_sessions = dict(m["kv"]), dict(m["sessions"])
            if idx > self.applied:
                self.kv, self.sessions = dict(m["kv"]), dict(m["sessions"])
                self.applied = idx
            self.commit = max(self.commit, idx)
            self.sim.emit("snapshot", node=self.id, index=idx, installed=True)
        self.send(m["from"], type="append_resp", success=True, match=idx, hint=idx, round=m["round"])

    def _on_append_resp(self, m: dict) -> None:
        if self.role != LEADER or m["term"] != self.term:
            return
        p = m["from"]
        if m.get("round", 0) > self.acked.get(p, 0):
            self.acked[p] = m["round"]
            self._on_quorum_round()
        if m["success"]:
            self.match[p] = max(self.match[p], m["match"])
            self.next[p] = max(self.next[p], m["match"] + 1)
            self._advance_commit()
        else:
            self.next[p] = max(1, min(self.next[p] - 1, m["hint"] + 1))
            self._send_append(p)

    def _advance_commit(self) -> None:
        for idx in range(self.last_index(), self.commit, -1):
            old_term = self.term_at(idx) != self.term
            if old_term and self.cfg.bug != "commit_old_terms":
                break                                 # Figure 8: only count current-term entries
            replicas = 1 + sum(1 for p in self.peers if self.match[p] >= idx)
            if replicas * 2 > self.n:
                self.sim.feature("commit", old_term, bucket(idx - self.commit))
                self.commit = idx
                self._apply()
                self._serve_reads()
                return

    # --------------------------------------------------------- state machine
    def _apply(self) -> None:
        while self.applied < self.commit:
            self.applied += 1
            e = self.entry(self.applied)
            key = (e["term"], None if e["cmd"] is None else (e["cmd"]["client"], e["cmd"]["op_id"]))
            seen = self.sim.committed.setdefault(self.applied, key)
            if seen != key:
                self.sim.violation("state_machine_safety", index=self.applied, a=str(seen), b=str(key), node=self.id)
            result = self._sm_apply(e["cmd"])
            want = self.pending.pop(self.applied, None)
            if want and e["cmd"] and want == (e["cmd"]["client"], e["cmd"]["op_id"]):
                self.reply(want[0], want[1], ok=True, value=result)
        if self.cfg.snapshot_every and self.applied - self.snap_index >= self.cfg.snapshot_every:
            self._compact()

    def _compact(self) -> None:
        upto = self.applied
        self.snap_term = self.term_at(upto)
        self.log = self.log[upto - self.snap_index:]
        self.snap_index = upto
        self.snap_kv, self.snap_sessions = dict(self.kv), dict(self.sessions)
        self.sim.emit("snapshot", node=self.id, index=upto, installed=False)

    def _sm_apply(self, cmd: dict | None) -> Any:
        if cmd is None:
            return None
        last = self.sessions.get(cmd["client"])
        if last and last[0] >= cmd["op_id"]:
            self.sim.feature("dedup")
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

    # ----------------------------------------------------------------- reads
    def _committed_in_term(self) -> bool:
        return self.term_at(self.commit) == self.term or self.cfg.bug == "readindex_no_noop"

    def _lease_ms(self) -> float:
        e = self.cfg.election_ms[0]
        if self.cfg.bug == "lease_no_margin":
            return e
        return e / (1 + self.cfg.max_drift) ** 2          # worst case: leader slow, follower fast

    def _quorum_round(self) -> int:
        if self.n == 1:
            return self.round
        need = self.n // 2                                  # peers needed besides ourselves
        return sorted(self.acked.values(), reverse=True)[need - 1]

    def _on_quorum_round(self) -> None:
        r = self._quorum_round()
        sent = self.round_sent.get(r)
        if sent is not None:
            self.lease_until = max(self.lease_until, sent + self._lease_ms())
        self._serve_reads()

    def _read(self, cmd: dict) -> None:
        if self.cfg.bug == "stale_reads":
            self.sim.feature("read", "local")
            return self.reply(cmd["client"], cmd["op_id"], ok=True, value=self.kv.get(cmd["key"]))
        if self.cfg.reads == "lease" and self._committed_in_term() and self.local() < self.lease_until:
            self.sim.feature("read", "lease", self._lease_slack())
            newer = [n.id for n in self.sim.nodes.values() if n.alive and n.role == LEADER and n.term > self.term]
            if newer:   # ghost invariant: a valid lease excludes every newer leader
                self.sim.violation("lease_overlap", node=self.id, term=self.term, newer=newer)
            return self.reply(cmd["client"], cmd["op_id"], ok=True, value=self.kv.get(cmd["key"]))
        # ReadIndex: remember the commit index, confirm leadership with a fresh heartbeat round
        self.sim.feature("read", "readindex", self._committed_in_term())
        self.reads.append({"cmd": cmd, "index": self.commit if self._committed_in_term() else None,
                           "round": self.round + 1})
        self._broadcast()

    def _lease_slack(self) -> int:
        """Distance feedback for search: how long (real ms) until a quorum of followers would
        grant votes again. Leases are only safe while this is positive. Bucketed, so schedules
        that squeeze it count as new coverage (directed greybox fuzzing, as in AFLGo)."""
        sim, e = self.sim, self.cfg.election_ms[0]
        slack = []
        for p in self.peers:
            n = sim.nodes[p]
            following = n.alive and n.leader == self.id
            slack.append((e - (sim.local_now(p) - n.heard_local)) / sim.rate(p) if following else -1e9)
        q = sorted(slack, reverse=True)[self.n // 2 - 1] if self.peers else 1e9
        for edge in (100, 50, 25, 10, 0, -10, -25, -50, -100):
            if q > edge:
                return edge
        return -999 if q > -1e8 else -1000          # -1000: a quorum stopped following us

    def _serve_reads(self) -> None:
        if not self.reads:
            return
        qr = self._quorum_round()
        keep = []
        for r in self.reads:
            if r["index"] is None and self._committed_in_term():
                r["index"] = self.commit
            if r["index"] is not None and qr >= r["round"] and self.applied >= r["index"]:
                c = r["cmd"]
                self.reply(c["client"], c["op_id"], ok=True, value=self.kv.get(c["key"]))
            else:
                keep.append(r)
        self.reads = keep

    # ---------------------------------------------------------------- client
    def _on_client(self, m: dict) -> None:
        cmd = m["cmd"]
        if self.role != LEADER:
            return self.reply(cmd["client"], cmd["op_id"], ok=False, leader=self.leader)
        if cmd["f"] == "read" and (self.cfg.reads != "log" or self.cfg.bug == "stale_reads"):
            return self._read(cmd)
        self.log.append({"term": self.term, "cmd": cmd})
        self.pending[self.last_index()] = (cmd["client"], cmd["op_id"])
        for p in self.peers:
            self._send_append(p)
        if self.n == 1:
            self._advance_commit()

    # ---------------------------------------------------------------- faults
    def crash(self) -> None:
        self.sim.feature("crash", self.role, self.voted_for is not None, self.last_index() > self.commit)
        self.alive = False
        self.epoch += 1
        self.hb_epoch += 1
        self.sim.emit("crash", node=self.id)

    def restart(self) -> None:
        if self.cfg.bug == "forget_vote":
            self.voted_for = None
        self.alive = True
        self.restarted_term = self.term
        self._reset_volatile()
        if self.cfg.reads == "lease":
            # A restarted server may have acked a lease it no longer remembers: wait out one
            # minimum election timeout before granting votes, or the lease is unsafe.
            self.heard_local = self.local()
        self.sim.emit("restart", node=self.id)
        self.sim.emit("role", node=self.id, role=FOLLOWER, term=self.term)
