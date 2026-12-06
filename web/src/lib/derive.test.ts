import { describe, expect, it } from "vitest"
import { blamedSet, deriveCluster, messageRate } from "./derive"
import type { TraceEvent } from "./api"

const trace: TraceEvent[] = [
  { t: 100, ev: "role", node: "n0", role: "candidate", term: 1 },
  { t: 120, ev: "role", node: "n0", role: "leader", term: 1 },
  { t: 300, ev: "partition", groups: [["n1"], ["n0", "n2"]] },
  { t: 400, ev: "crash", node: "n2" },
  { t: 500, ev: "heal" },
  { t: 600, ev: "restart", node: "n2" },
  { t: 650, ev: "msg", src: "n0", dst: "n1", kind: "append" },
  { t: 660, ev: "msg", src: "n0", dst: "n2", kind: "append" },
  { t: 700, ev: "crash", node: "n1" },
]

describe("deriveCluster", () => {
  const c = deriveCluster(trace, 3, 1000)

  it("splits each node's lifetime into role spans that end at the next change", () => {
    expect(c.lanes.map((l) => l.node)).toEqual(["n0", "n1", "n2"])
    expect(c.lanes[0].roles).toEqual([
      { t0: 0, t1: 100, role: "follower", term: 0 },
      { t0: 100, t1: 120, role: "candidate", term: 1 },
      { t0: 120, t1: 1000, role: "leader", term: 1 },
    ])
    expect(c.lanes[1].roles).toEqual([{ t0: 0, t1: 1000, role: "follower", term: 0 }])
  })

  it("closes crash windows at restart, or at the end of the run", () => {
    expect(c.lanes[2].down).toEqual([[400, 600]])
    expect(c.lanes[1].down).toEqual([[700, 1000]])
  })

  it("marks only the minority side of a partition, until the heal", () => {
    expect(c.lanes[1].isolated).toEqual([[300, 500]])
    expect(c.lanes[0].isolated).toEqual([])
  })
})

describe("messageRate", () => {
  it("buckets message sends", () => {
    const r = messageRate(trace, 1000, 500)
    expect(r).toEqual([{ t: 0, n: 0 }, { t: 500, n: 2 }])
  })
})

describe("blamedSet", () => {
  it("keys blamed operations by proc and op id", () => {
    const s = blamedSet({ linearizable: false, keys: { x: { ok: false, ops: 2, explored: 9, blame: [{ proc: "c1/0", op_id: 4, f: "read", value: null, invoke: 1, ret: 2, out: 3 }] } } })
    expect(s.has("c1/0:4")).toBe(true)
  })
})
