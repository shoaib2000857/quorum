"""Linearizability checker for KV histories.

Wing & Gong's backtracking search with Lowe's just-in-time linearization and
memoisation on (linearized-set, model-state), as in Porcupine. Histories are
first split per key (P-compositionality, Horn & Kroening 2015), which turns an
exponential search over the full history into many small ones.

Indeterminate ops (client timed out) may or may not have taken effect: they get
a return time of +inf and the search may finish without linearizing them.
Indeterminate reads have no effect on state and are dropped.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

UNKNOWN = object()


def step(state: Any, op: dict) -> tuple[bool, Any]:
    """Sequential spec of a single register. Returns (legal, next_state)."""
    f, out = op["f"], op["out"]
    if f == "write":
        return True, op["value"]
    if f == "read":
        return out == state, state
    old, new = op["value"]
    success = state == old
    if out is not UNKNOWN and out != success:
        return False, state
    return True, (new if success else state)


@dataclass
class _Entry:
    is_call: bool
    op_id: int
    t: float
    match: "_Entry | None" = None
    prev: "_Entry | None" = None
    next: "_Entry | None" = None


def _build(ops: list[dict]) -> _Entry:
    events: list[_Entry] = []
    for i, op in enumerate(ops):
        call = _Entry(True, i, op["invoke"])
        ret = _Entry(False, i, op["ret"])
        call.match = ret
        events += [call, ret]
    # returns sort after calls at equal timestamps -> treat as concurrent (permissive)
    events.sort(key=lambda e: (e.t, 0 if e.is_call else 1))
    head = _Entry(False, -1, -math.inf)
    cur = head
    for e in events:
        cur.next, e.prev, cur = e, cur, e
    return head


def _lift(e: _Entry) -> None:
    e.prev.next = e.next
    if e.next:
        e.next.prev = e.prev
    m = e.match
    m.prev.next = m.next
    if m.next:
        m.next.prev = m.prev


def _unlift(e: _Entry) -> None:
    m = e.match
    m.prev.next = m
    if m.next:
        m.next.prev = m
    e.prev.next = e
    if e.next:
        e.next.prev = e


def check_register(ops: list[dict], init: Any = None, budget: int = 2_000_000) -> dict:
    """Returns {'ok': bool|None, 'order': [...], 'explored': n}. ok=None if budget exhausted."""
    if not ops:
        return {"ok": True, "order": [], "explored": 0}
    head = _build(ops)
    must = sum(1 for o in ops if o["ret"] != math.inf)
    state, lin, done = init, 0, 0
    stack: list[tuple[_Entry, Any]] = []
    cache: set[tuple[int, Any]] = set()
    entry = head.next
    explored = 0
    best_order: list[int] = []
    while True:
        if done == must:
            return {"ok": True, "order": [e.op_id for e, _ in stack], "explored": explored}
        explored += 1
        if explored > budget:
            return {"ok": None, "order": [], "explored": explored}
        if entry is not None and entry.is_call:
            legal, nxt = step(state, ops[entry.op_id])
            new_lin = lin | (1 << entry.op_id)
            if legal and (new_lin, nxt) not in cache:
                cache.add((new_lin, nxt))
                stack.append((entry, state))
                if len(stack) > len(best_order):
                    best_order = [e.op_id for e, _ in stack]
                state, lin = nxt, new_lin
                if ops[entry.op_id]["ret"] != math.inf:
                    done += 1
                _lift(entry)
                entry = head.next
            else:
                entry = entry.next
        else:
            if not stack:
                return {"ok": False, "order": best_order, "explored": explored}
            entry, state = stack.pop()
            lin &= ~(1 << entry.op_id)
            if ops[entry.op_id]["ret"] != math.inf:
                done -= 1
            _unlift(entry)
            entry = entry.next


def prepare(history: list[dict]) -> dict[str, list[dict]]:
    by_key: dict[str, list[dict]] = {}
    for h in history:
        if h["status"] == "ok":
            op = dict(h)
        elif h["status"] in ("info", "pending") and h["f"] != "read":
            op = dict(h, ret=math.inf, out=UNKNOWN)
        else:
            continue
        by_key.setdefault(h["key"], []).append(op)
    return by_key


def check_history(history: list[dict]) -> dict:
    results = {}
    for key, ops in prepare(history).items():
        r = check_register(ops)
        bad = [] if r["ok"] else _blame(ops, r["order"])
        results[key] = {"ok": r["ok"], "ops": len(ops), "explored": r["explored"], "blame": bad}
    ok = all(r["ok"] for r in results.values())
    return {"linearizable": ok, "keys": results}


def _blame(ops: list[dict], order: list[int]) -> list[dict]:
    """Ops that could not be placed after the longest legal prefix: a small window to show in the UI."""
    placed = set(order)
    rest = sorted((o for i, o in enumerate(ops) if i not in placed), key=lambda o: o["invoke"])
    return [{k: o[k] for k in ("proc", "op_id", "f", "value", "invoke")} |
            {"ret": None if o["ret"] == math.inf else o["ret"],
             "out": None if o["out"] is UNKNOWN else o["out"]} for o in rest[:6]]
