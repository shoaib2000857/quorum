# Quorum

**Raft consensus, tested the way FoundationDB and TigerBeetle test their databases.** A deterministic simulator injects partitions, crashes, packet loss and duplication. A Jepsen-style workload records every client operation. A linearizability checker proves or refutes that the system behaved like a single register. Every run replays exactly from its seed.

> Status: **MVP code, not yet run**. Next step: run the test suite, record the real bug-detection numbers, then iterate (see Roadmap).

## Why this is interesting

Most Raft student projects stop at "leader election works". Quorum asks a harder question: *how would you know if it didn't?* It answers with the same three-part tooling production distributed databases use:

| Layer | What it does | File |
|---|---|---|
| Deterministic simulator | One seeded RNG drives latency, drops, duplication, timers, clients and faults, so any failure is replayable bit-for-bit | `quorum/sim.py` |
| Raft | Election, log replication, Figure-8 commit rule, leader no-op, client sessions (exactly-once), crash/restart with persistent state | `quorum/raft.py` |
| Nemesis + workload | Random partitions, leader isolation, minority crashes; clients do read/write/CAS and record timed-out ops as *indeterminate* | `quorum/workload.py` |
| Linearizability checker | Wing–Gong / Lowe backtracking with memoisation (Porcupine-style), P-compositional per-key split | `quorum/checker.py` |
| Online invariants | Election Safety, State Machine Safety checked at the moment they could break | `raft.py` |
| Console | React app: swimlane timeline of roles, terms, crashes and partitions; client history with the operations the checker blames; seed hunting, a bug-mode sweep and a ⌘K palette | `web/` |

### Injected-bug mode: proving the harness works
A checker that never fails proves nothing. Quorum has three deliberately injectable bugs so you can show it catching each one:

- `stale_reads`: the leader answers reads locally. A deposed leader in a minority partition returns stale data, and the checker catches it.
- `forget_vote`: `votedFor` isn't persisted across crashes. This can give two leaders in one term, caught by the Election Safety check.
- `commit_old_terms`: the Figure-8 rule is broken, so committed entries can be overwritten. This is caught by State Machine Safety and linearizability.

```
python -m quorum.run --matrix 500      # bug-detection matrix: mode × seeds × failing
```

## Quickstart
```bash
pip install -e ".[ui,dev]"
pytest -q
python -m quorum.run --seed 7
python -m quorum.run --sweep 500 --bug stale_reads
cd web && npm ci && npm run build && cd ..   # React console (a single-file fallback UI ships in ui/)
uvicorn server:app --reload            # http://localhost:8000
```

Dev mode: `uvicorn server:app --port 8000` plus `cd web && npm run dev` (Vite proxies `/api`).

![Quorum console: a stale_reads seed, with the deposed leader's minority partition and the reads the checker blames](docs/console.png)

## Console stack

| Concern | Library |
|---|---|
| App | React 19, TypeScript, Vite |
| Styling and components | Tailwind CSS v4, shadcn/ui (Base UI primitives), lucide icons |
| Data fetching and caching | TanStack Query (every seed is cached, so hunting and stepping back are instant) |
| Swimlane timelines | visx (scales, axes, tooltips, responsive sizing) |
| Charts | Recharts (bug sweep, message-rate sparkline) |
| Tables | TanStack Table (per-key linearizability with expandable blame) |
| Command palette | cmdk (⌘K) |
| Motion | Motion (verdict transitions) |
| Toasts | sonner |

The console is a static build served by `server.py` with an SPA fallback. The API is unchanged, and if `web/dist` is missing the server falls back to `ui/index.html`.

## Architecture
```
            seeded RNG ─────────────────────────────────────────┐
                │                                               │
  Clients ──► network model (latency/drop/dup/partition) ──► Raft nodes ──► KV state machine
     │                         ▲                                │
     │                      Nemesis (crash/restart/partition)   └─► online invariants
     ▼
  History (invoke, return | indeterminate) ──► per-key linearizability search ──► verdict + blame window
```

## Roadmap
**Phase 1, MVP (this repo)**
- [x] Raft core, simulator, nemesis, workload, checker, UI, tests
- [ ] Run the tests and fill in the real numbers for the results table below

**Phase 2, rigor**
- [ ] Seed *shrinking*: find the shortest fault schedule that still fails (delta debugging)
- [ ] Coverage-guided fault search (prefer schedules that reach new (role, term, commit) states), compared against random search
- [ ] Clock-skew nemesis and leader leases (correct lease-based reads vs. the stale-read bug)
- [ ] Membership changes (joint consensus) and snapshots / log compaction
- [ ] Model-check a small configuration with a TLA+ spec and cross-validate the traces

**Phase 3, real systems**
- [ ] Port the node to Rust/Tokio behind a `Transport` trait, so the same simulator drives the real binary (FoundationDB-style "simulation is the production code")
- [ ] Run the real binary under Jepsen-style network faults (tc/netem)
- [ ] Write-up: *"How many seeds does it take? Measuring random vs. coverage-guided fault search on Raft bugs"*

## Results (fill in after the first run)
| mode | seeds | failing | first failing seed | mean check time |
|---|---|---|---|---|
| correct | 500 | _ | _ | _ |
| stale_reads | 500 | _ | _ | _ |
| forget_vote | 500 | _ | _ | _ |
| commit_old_terms | 500 | _ | _ | _ |

## Resume bullets (draft; replace the X's with measured numbers)
- Built **Quorum**, a Raft consensus implementation with **deterministic simulation testing** (seeded network partitions, crashes, packet loss and duplication) and a **Porcupine-style linearizability checker** with P-compositional per-key decomposition.
- Validated the harness by injecting 3 classic consensus bugs (stale leader reads, unpersisted votes, Figure-8 commit violation). It detected each within X seeds, with 0 false positives across X fault-injected runs of the correct implementation.
- Built a timeline debugger that visualizes roles, terms, partitions and the exact non-linearizable operations, with bit-exact replay from a single seed.
