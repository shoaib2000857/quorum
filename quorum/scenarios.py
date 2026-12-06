"""Scripted scenarios: an adversary that reacts to live cluster state.

Some bugs need a choreography too precise for any fault schedule found by
search. The Figure 8 interleaving from the Raft paper needs seven steps, each
aimed at whichever node holds a role *at that moment*. A scenario is a
regression test for such a case: it shows the harness flags the bug when the
interleaving happens, and that correct Raft survives the same interleaving.

    python -m quorum.scenarios                 # Figure 8, buggy and correct
"""
from __future__ import annotations

import json

from .run import build, finish
from .sim import Sim, SimConfig


def _leader(sim: Sim, above: int = -1):
    ls = [n for n in sim.nodes.values() if n.alive and n.role == "leader" and n.term > above]
    return max(ls, key=lambda n: n.term) if ls else None


def _wait(sim: Sim, pred, limit: int, step: int = 1):
    end = sim.now + limit
    while sim.now < end:
        got = pred()
        if got:
            return got
        sim.run(sim.now + step)
    return pred()


def _isolate(sim: Sim, node: str) -> None:
    sim.blocked = {frozenset((node, o)) for o in sim.nodes if o != node}


def figure8(bug: bool = True, seed: int = 1) -> dict:
    """Raft paper, Figure 8, on three servers without a leader no-op:

    1. leader A is isolated and accepts writes it can never commit (term a)
    2. A crashes; B wins term b > a with C's vote, and is isolated before its
       own write (term b) can replicate; B crashes
    3. A restarts and wins term c > b with C's vote (A's log is longer)
    4. A replicates its term-a entries to C. Correct Raft will not count them
       toward commit (they are not from term c); the buggy leader does, and
       commits them. A crashes
    5. B restarts and wins term d with C's vote (B's last term b > a), then
       overwrites the "committed" term-a entries with its term-b entry
    """
    cfg = SimConfig(nodes=3, bug="commit_old_terms" if bug else None, leader_noop=False, nemesis=False,
                    drop_p=0.0, dup_p=0.0, duration_ms=3000, settle_ms=1000, snapshot_every=0)
    sim = build(seed, cfg, [])
    steps: list[dict] = []
    note = lambda what, **kw: steps.append({"t": sim.now, "step": what, **kw}) or sim.emit("scenario", step=what)

    sim.run(500)
    a = _leader(sim)
    if not a:
        return {"ok": False, "reason": "no initial leader"}
    note("isolate leader", node=a.id, term=a.term)
    _isolate(sim, a.id)
    sim.run(sim.now + 250)                          # clients keep writing to A
    a_term = a.term
    a.crash()
    note("crash", node=a.id)
    sim.blocked = set()

    b = _wait(sim, lambda: _leader(sim, a_term), 1500)
    if not b:
        return {"ok": False, "reason": "no second leader"}
    c = next(n for n in sim.nodes.values() if n.id not in (a.id, b.id))
    _isolate(sim, b.id)                              # B's writes stay on B
    sim.muted = {c.id}
    note("isolate new leader", node=b.id, term=b.term)
    _wait(sim, lambda: b.term_at(b.last_index()) == b.term, 600)
    b.crash()
    note("crash", node=b.id)

    sim.blocked = set()
    sim.muted = {a.id, b.id, c.id}                  # no new entries from here on
    a.restart()
    note("restart", node=a.id)
    _wait(sim, lambda: a.role == "leader", 1500)
    note("leader again", node=a.id, term=a.term)
    committed_before = max(sim.committed, default=0)
    old = _wait(sim, lambda: any(i > committed_before and t == a_term for i, (t, _) in sim.committed.items()), 300)
    note("old-term entries committed" if old else "old-term entries not committed (Figure 8 rule)")
    a.crash()
    note("crash", node=a.id)
    b.restart()
    note("restart", node=b.id)
    _wait(sim, lambda: b.role == "leader", 1500)
    note("leader again", node=b.id, term=b.term)
    sim.run(sim.now + 300)
    sim.muted = set()
    a.restart()
    sim.run(cfg.duration_ms + cfg.settle_ms)
    r = finish(sim, [])
    r["scenario"] = {"name": "figure8", "bug": bug, "steps": steps}
    return r


def main() -> None:
    for bug in (True, False):
        r = figure8(bug)
        print(json.dumps({"bug": bug, "safe": r.get("safe"), "failure": r.get("failure"),
                          "violations": [v["kind"] for v in r.get("violations", [])],
                          "steps": [f'{s["t"]}ms {s["step"]} {s.get("node", "")}' for s in r.get("scenario", {}).get("steps", [])]},
                         indent=1))


if __name__ == "__main__":
    main()
