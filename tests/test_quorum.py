import math

from quorum.checker import check_register, UNKNOWN
from quorum.run import simulate, sweep
from quorum.sim import SimConfig


def op(f, value, out, invoke, ret, proc="p"):
    return {"proc": proc, "op_id": 0, "f": f, "key": "x", "value": value, "out": out, "invoke": invoke, "ret": ret}


def test_checker_accepts_sequential():
    h = [op("write", 1, "ok", 0, 1), op("read", None, 1, 2, 3), op("cas", (1, 2), True, 4, 5), op("read", None, 2, 6, 7)]
    assert check_register(h)["ok"]


def test_checker_accepts_concurrent_reordering():
    # read overlaps the write, so it may observe either value
    h = [op("write", 1, "ok", 0, 10), op("read", None, 1, 2, 3)]
    assert check_register(h)["ok"]


def test_checker_rejects_stale_read():
    h = [op("write", 1, "ok", 0, 1), op("write", 2, "ok", 2, 3), op("read", None, 1, 4, 5)]
    assert check_register(h)["ok"] is False


def test_indeterminate_write_may_or_may_not_happen():
    h = [op("write", 1, UNKNOWN, 0, math.inf), op("read", None, None, 5, 6)]
    assert check_register(h)["ok"]
    h = [op("write", 1, UNKNOWN, 0, math.inf), op("read", None, 1, 5, 6)]
    assert check_register(h)["ok"]


def test_determinism_same_seed_same_execution():
    a, b = simulate(3), simulate(3)
    assert a["history"] == b["history"] and a["trace"] == b["trace"]


def test_correct_raft_is_safe_across_seeds():
    r = sweep(25, None)
    assert r["failing"] == 0, r


def test_fault_free_cluster_is_available():
    r = simulate(1, SimConfig(nemesis=False, drop_p=0.0, dup_p=0.0))
    assert r["safe"] and r["stats"]["availability"] > 0.95


def test_stale_reads_bug_is_detected():
    r = sweep(60, "stale_reads")
    assert r["failing"] > 0, "harness should catch the stale-read bug within 60 seeds"
