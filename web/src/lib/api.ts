// Typed client for the Quorum API (server.py). The backend is unchanged by the console.

export type Role = "follower" | "candidate" | "leader"
export type Bug = "none" | "stale_reads" | "forget_vote" | "commit_old_terms"
export const BUGS: { value: Bug; label: string }[] = [
  { value: "none", label: "none (correct Raft)" },
  { value: "stale_reads", label: "stale_reads" },
  { value: "forget_vote", label: "forget_vote" },
  { value: "commit_old_terms", label: "commit_old_terms" },
]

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
  config: { nodes: number; clients: number; duration_ms: number; settle_ms: number; client_timeout_ms: number; keys: string[]; bug: string | null; drop_p: number; nemesis: boolean }
  linearizability: Linearizability
  violations: Violation[]
  stats: { ops: number; ok: number; indeterminate: number; availability: number; messages: number; terms: number; leaders: number; sim_wall_ms: number; check_wall_ms: number }
  trace: TraceEvent[]
  history: Op[]
}

export interface Sweep { bug: string; seeds: number; failing: number; first_failing_seed: number | null; by_kind: Record<string, number> }

export interface RunParams { seed: number; nodes: number; drop: number; bug: Bug; nemesis: boolean }

async function get<T>(url: string): Promise<T> {
  const r = await fetch(url)
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`)
  return r.json() as Promise<T>
}

const bugParam = (b: Bug) => (b === "none" ? "" : b)

export const api = {
  run: (p: RunParams) =>
    get<RunResult>(`/api/run?${new URLSearchParams({ seed: String(p.seed), nodes: String(p.nodes), drop: String(p.drop), bug: bugParam(p.bug), nemesis: String(p.nemesis) })}`),
  sweep: (n: number, bug: Bug) => get<Sweep>(`/api/sweep?n=${n}&bug=${bugParam(bug)}`),
}
