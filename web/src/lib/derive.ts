// Pure transforms from the raw simulation trace to what the timelines draw.
import type { Linearizability, Role, TraceEvent } from "./api"

export interface RoleSpan { t0: number; t1: number; role: Role; term: number }
export interface Lane { node: string; roles: RoleSpan[]; down: [number, number][]; isolated: [number, number][] }
export interface Cluster { lanes: Lane[]; violations: number[] }

export function deriveCluster(trace: TraceEvent[], nodes: number, T: number): Cluster {
  const names = Array.from({ length: nodes }, (_, i) => `n${i}`)
  const changes = new Map<string, { t: number; role: Role; term: number }[]>(names.map((n) => [n, [{ t: 0, role: "follower", term: 0 }]]))
  const down = new Map<string, [number, number][]>(names.map((n) => [n, []]))
  const parts: { t: number; groups: string[][] | null; bridge?: string }[] = []
  const violations: number[] = []

  for (const e of trace) {
    if (e.ev === "role" && e.node) changes.get(e.node)?.push({ t: e.t, role: e.role!, term: e.term ?? 0 })
    else if (e.ev === "crash" && e.node) down.get(e.node)?.push([e.t, T])
    else if (e.ev === "restart" && e.node) { const d = down.get(e.node); if (d?.length) d[d.length - 1][1] = e.t }
    else if (e.ev === "partition") parts.push({ t: e.t, groups: e.groups ?? null, bridge: e.bridge as string | undefined })
    else if (e.ev === "heal") parts.push({ t: e.t, groups: null })
    else if (e.ev === "violation") violations.push(e.t)
  }

  const lanes = names.map((node): Lane => {
    const c = changes.get(node)!
    const roles = c.map((p, j) => ({ t0: p.t, t1: j + 1 < c.length ? c[j + 1].t : T, role: p.role, term: p.term }))
    const isolated: [number, number][] = []
    parts.forEach((p, j) => {
      if (!p.groups?.length || p.bridge === node) return   // a bridge node reaches both sides
      const minority = p.groups.reduce((a, b) => (a.length <= b.length ? a : b))
      if (minority.includes(node)) isolated.push([p.t, parts[j + 1]?.t ?? T])
    })
    return { node, roles, down: down.get(node)!, isolated }
  })
  return { lanes, violations }
}

export function messageRate(trace: TraceEvent[], T: number, bucket = 100) {
  const n = Math.ceil(T / bucket)
  const out = Array.from({ length: n }, (_, i) => ({ t: i * bucket, n: 0 }))
  for (const e of trace) if (e.ev === "msg") { const i = Math.min(n - 1, Math.floor(e.t / bucket)); out[i].n++ }
  return out
}

export const blamedSet = (lin: Linearizability) =>
  new Set(Object.values(lin.keys).flatMap((k) => k.blame.map((b) => `${b.proc}:${b.op_id}`)))

export const fmtVal = (v: unknown) => (v === null || v === undefined ? "" : JSON.stringify(v))
