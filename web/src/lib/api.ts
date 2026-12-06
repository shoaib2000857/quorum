// Typed client for the Quorum API (server.py).

export type Role = "follower" | "candidate" | "leader"
export type Bug = "none" | "stale_reads" | "forget_vote" | "commit_old_terms" | "lease_no_margin" | "readindex_no_noop"
export const BUGS: { value: Bug; label: string; hint: string }[] = [
  { value: "none", label: "none (correct Raft)", hint: "" },
  { value: "stale_reads", label: "stale_reads", hint: "leader answers reads locally, no quorum check" },
  { value: "forget_vote", label: "forget_vote", hint: "votedFor is not persisted across a crash" },
  { value: "commit_old_terms", label: "commit_old_terms", hint: "Figure 8: counts replicas of old-term entries" },
  { value: "lease_no_margin", label: "lease_no_margin", hint: "lease ignores clock drift (lease reads)" },
  { value: "readindex_no_noop", label: "readindex_no_noop", hint: "ReadIndex before committing in the new term" },
]
export type ReadPath = "log" | "readindex" | "lease"
export const READS: { value: ReadPath; label: string }[] = [
  { value: "readindex", label: "ReadIndex" },
  { value: "lease", label: "Leader lease" },
  { value: "log", label: "Through the log" },
]

export interface Fault { t: number; f: string; node?: string; groups?: string[][]; sides?: string[][]; bridge?: string; down?: number; rate?: number; msg?: string }

export interface TraceEvent {
  t: number
  ev: "role" | "crash" | "restart" | "partition" | "heal" | "msg" | "violation" | string
  node?: string
  role?: Role
  term?: number
  groups?: string[][]
  [k: string]: unknown
}

export interface Op {
  proc: string
  client: string
  op_id: number
  f: "read" | "write" | "cas"
  key: string
  value: unknown
  invoke: number
  ret: number | null
  out: unknown
  status: "ok" | "info"
}

export interface Blame { proc: string; op_id: number; f: string; value: unknown; invoke: number; ret: number | null; out: unknown }
export interface KeyResult { ok: boolean | null; ops: number; explored: number; blame: Blame[] }
export interface Linearizability { linearizable: boolean; keys: Record<string, KeyResult> }
export interface Violation { t: number; kind: string; [k: string]: unknown }

export interface RunResult {
  seed: number
  safe: boolean
  config: { nodes: number; clients: number; duration_ms: number; settle_ms: number; client_timeout_ms: number; keys: string[]; bug: string | null; drop_p: number; nemesis: boolean; reads: ReadPath; leader_noop: boolean }
  schedule: Fault[]
  failure: string | null
  linearizability: Linearizability
  violations: Violation[]
  stats: { ops: number; ok: number; indeterminate: number; availability: number; messages: number; terms: number; leaders: number; faults: number; snapshots: number; coverage: number; sim_wall_ms: number; check_wall_ms: number }
  trace: TraceEvent[]
  history: Op[]
}

export interface Sweep { bug: string; seeds: number; failing: number; first_failing_seed: number | null; by_kind: Record<string, number>; mean_check_ms?: number }

export interface RunParams { seed: number; nodes: number; drop: number; bug: Bug; nemesis: boolean; reads: ReadPath; noop: boolean }

/** An explicit replay: a fault schedule (edited or shrunk) plus the run shape it needs. */
export interface Override { schedule: Fault[]; duration_ms: number; clients: number; label: string; scenario?: "figure8" }

export interface ShrinkResult {
  ok: boolean; reason?: string; seed: number; failure: string; runs: number
  before: { faults: number; ops: number; duration_ms: number; clients: number }
  after: { faults: number; ops: number; duration_ms: number; clients: number }
  schedule: Fault[]; config: { duration_ms: number; clients: number }; result?: RunResult
}

export interface Strategy { found: number; runs_to_failure: (number | null)[]; median_runs: number | null; failures: string[]; wall_s: number; coverage_curve: { run: number; features: number }[]; example: { seed: number; schedule: Fault[]; failure: string } | null }
export interface Hunt { bug: string; reads: ReadPath; budget: number; trials: number; config: { nodes: number; reads: ReadPath; leader_noop: boolean; duration_ms: number }; strategies: { random: Strategy; swarm: Strategy; guided: Strategy } }
export interface Scenario { name: string; bug: boolean; safe: boolean; failure: string | null; violations: string[]; steps: { t: number; step: string; node?: string; term?: number }[] }
export interface Bench {
  generated: string; wall_s: number; params: { seeds: number; budget: number; trials: number; nodes: number }
  matrix: (Sweep & { reads: ReadPath; nodes: number; leader_noop: boolean })[]
  hunts: Hunt[]
  shrinks: (ShrinkResult & { bug: string; config_full: Record<string, unknown> })[]
  scenarios: Scenario[]
}

async function get<T>(url: string): Promise<T> {
  const r = await fetch(url)
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`)
  return r.json() as Promise<T>
}

async function post<T>(url: string, body: unknown): Promise<T> {
  const r = await fetch(url, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) })
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`)
  return r.json() as Promise<T>
}

const bugParam = (b: Bug) => (b === "none" ? "" : b)

const body = (p: RunParams, o?: Override | null) => ({
  seed: p.seed, nodes: p.nodes, drop: p.drop, bug: bugParam(p.bug) || null, nemesis: p.nemesis, reads: p.reads, leader_noop: p.noop,
  ...(o ? { schedule: o.schedule, duration_ms: o.duration_ms, clients: o.clients } : {}),
})

export const api = {
  run: (p: RunParams, o?: Override | null) => (o?.scenario ? get<RunResult>(`/api/scenario/${o.scenario}?bug=${p.bug !== "none"}`) : o ? post<RunResult>("/api/run", body(p, o)) :
    get<RunResult>(`/api/run?${new URLSearchParams({ seed: String(p.seed), nodes: String(p.nodes), drop: String(p.drop), bug: bugParam(p.bug), nemesis: String(p.nemesis), reads: p.reads, leader_noop: String(p.noop) })}`)),
  shrink: (p: RunParams, o?: Override | null) => post<ShrinkResult>("/api/shrink", body(p, o)),
  sweep: (n: number, bug: Bug, reads: ReadPath) => get<Sweep>(`/api/sweep?n=${n}&bug=${bugParam(bug)}&reads=${reads}`),
  bench: () => get<Bench>("/api/bench"),
}

/** The read path a bug lives on (the others never exercise it). */
export const readsFor = (bug: Bug, current: ReadPath): ReadPath =>
  bug === "lease_no_margin" ? "lease" : bug === "readindex_no_noop" && current === "log" ? "readindex" : current
