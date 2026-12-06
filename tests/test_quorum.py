import math
import random

from quorum.checker import check_register, UNKNOWN
from quorum.nemesis import mutate, schedule_for_seed
from quorum.run import simulate, sweep
from quorum.scenarios import figure8
from quorum.shrink import shrink
from quorum.sim import SimConfig


def op(f, value, out, invoke, ret, proc="p"):
    return {"proc": proc, "op_id": 0, "f": f, "key": "x", "value": value, "out": out, "invoke": invoke, "ret": ret}


# ------------------------------------------------------------------ checker
def test_checker_accepts_sequential():
    h = [op("write", 1, "ok", 0, 1), op("read", None, 1, 2, 3), op("cas", (1, 2), True, 4, 5), op("read", None, 2, 6, 7)]
    assert check_register(h)["ok"]


def test_checker_accepts_concurrent_reordering():
    h = [op("write", 1, "ok", 0, 10), op("read", None, 1, 2, 3)]
    assert check_register(h)["ok"]


def test_checker_rejects_stale_read():
    h = [op("write", 1, "ok", 0, 1), op("write", 2, "ok", 2, 3), op("read", None, 1, 4, 5)]
    assert check_register(h)["ok"] is False


def test_indeterminate_write_may_or_may_not_happen():
    assert check_register([op("write", 1, UNKNOWN, 0, math.inf), op("read", None, None, 5, 6)])["ok"]
    assert check_register([op("write", 1, UNKNOWN, 0, math.inf), op("read", None, 1, 5, 6)])["ok"]


# ---------------------------------------------------------------- simulator
FAST = dict(duration_ms=3000, settle_ms=1000)


def test_determinism_same_seed_same_execution():
    a, b = simulate(3), simulate(3)
    assert a["history"] == b["history"] and a["trace"] == b["trace"]


def test_schedule_mutation_is_deterministic_data():
    cfg = SimConfig()
    s = schedule_for_seed(4, cfg)
    assert s == schedule_for_seed(4, cfg)
    m = mutate(random.Random(0), s, cfg)
    assert all(m[i]["t"] <= m[i + 1]["t"] for i in range(len(m) - 1))


def test_correct_raft_is_safe_on_every_read_path():
    for reads in ("log", "readindex", "lease"):
        r = sweep(12, None, cfg=SimConfig(reads=reads, **FAST))
        assert r["failing"] == 0, (reads, r)


def test_correct_raft_without_noop_is_safe():
    assert sweep(12, None, cfg=SimConfig(leader_noop=False, **FAST))["failing"] == 0


def test_snapshots_compact_and_install():
    r = simulate(2, SimConfig(snapshot_every=8, **FAST))
    snaps = [e for e in r["trace"] if e["ev"] == "snapshot"]
    assert r["safe"] and snaps and any(e["installed"] for e in snaps)


def test_fault_free_cluster_is_available():
    r = simulate(1, SimConfig(nemesis=False, drop_p=0.0, dup_p=0.0))
    assert r["safe"] and r["stats"]["availability"] > 0.95


# --------------------------------------------------------------- bug finding
def test_stale_reads_bug_is_detected():
    assert sweep(60, "stale_reads")["failing"] > 0


def _vote_storm(seed, cfg):
    r = random.Random(seed)
    ids = [f"n{i}" for i in range(cfg.nodes)]
    return [{"t": t, "f": "crash_on", "node": r.choice(ids), "msg": "vote_resp", "down": 1} if r.random() < 0.7
            else {"t": t, "f": "isolate", "node": "leader"} for t in range(100, cfg.duration_ms, 40)]


def test_forget_vote_caught_by_vote_once_invariant():
    cfg = SimConfig(bug="forget_vote", **FAST)
    assert any(simulate(s, cfg, _vote_storm(s, cfg))["failure"] == "double_vote" for s in range(10))
    ok = SimConfig(**FAST)
    assert all(simulate(s, ok, _vote_storm(s, ok))["safe"] for s in range(5))


def test_figure8_scenario():
    bad, good = figure8(bug=True), figure8(bug=False)
    assert not bad["safe"] and {"leader_completeness", "committed_truncated"} <= {v["kind"] for v in bad["violations"]}
    assert good["safe"]


def test_shrink_keeps_failure_and_removes_faults():
    cfg = SimConfig(bug="stale_reads")
    seed = next(s for s in range(60) if simulate(s, cfg)["failure"])
    r = shrink(seed, cfg, schedule_for_seed(seed, cfg), max_runs=150)
    assert r["ok"] and r["after"]["faults"] < r["before"]["faults"]
    assert r["result"]["failure"] == r["failure"]
