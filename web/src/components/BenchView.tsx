/*
 * Benchmark: "does the harness catch each bug, and how fast?" Reads results/bench.json
 * (python -m quorum.bench). Leads with the four answers, then the random-vs-guided hunt,
 * the per-mode seed matrix (0 false positives on correct Raft), and the shrunk reproductions.
 * Every failing row opens its exact execution in the explorer.
 */
import { useMemo, useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { CartesianGrid, Legend as RLegend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"
import { ArrowUpRight, OctagonAlert } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { api, type Bench, type Bug, type Hunt, type Override, type RunParams, type Scenario, type Strategy } from "@/lib/api"
import { cn } from "@/lib/utils"
import { Panel } from "./Panels"

type Open = (p: Partial<RunParams>, o?: Override | null) => void
const th = "h-9 px-4 text-[11px] font-medium uppercase tracking-[0.06em] text-muted-foreground"

export function BenchView({ onOpen }: { onOpen: Open }) {
  const q = useQuery({ queryKey: ["bench"], queryFn: api.bench, retry: false, staleTime: Infinity })
  if (q.isLoading) return <div className="grid gap-4"><Skeleton className="h-24" /><Skeleton className="h-72" /><Skeleton className="h-64" /></div>
  if (!q.data)
    return (
      <div className="rounded-lg border border-dashed px-6 py-14 text-center text-[13px] text-muted-foreground">
        No benchmark yet. Run <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-foreground">python -m quorum.bench</code> and reload.
      </div>
    )
  return <BenchBody b={q.data} onOpen={onOpen} />
}

function BenchBody({ b, onOpen }: { b: Bench; onOpen: Open }) {
  const bugs = b.matrix.filter((m) => m.bug !== "none")
  const correct = b.matrix.filter((m) => m.bug === "none")
  const fp = correct.reduce((a, m) => a + m.failing, 0)
  const fpRuns = correct.reduce((a, m) => a + m.seeds, 0)
  const byRandom = b.hunts.filter((h) => h.strategies.random.found > 0).length
  const byGuided = b.hunts.filter((h) => h.strategies.guided.found > 0).length
  const fig8 = b.scenarios?.find((s) => s.bug)
  const seedCaught = bugs.filter((m) => m.failing > 0).length
  const shrinkPct = b.shrinks.length
    ? Math.round(100 * (1 - b.shrinks.reduce((a, s) => a + s.after.faults, 0) / Math.max(1, b.shrinks.reduce((a, s) => a + s.before.faults, 0))))
    : null

  return (
    <div className="grid gap-4" data-testid="bench">
      <div className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border bg-border md:grid-cols-4">
        <Tile label="Caught by random seeds" value={`${seedCaught} / ${bugs.length}`} foot={`${b.params.seeds} seeds per bug`} />
        <Tile label="Caught by guided search" value={`${byGuided} / ${b.hunts.length}`} foot={`random search: ${byRandom} / ${b.hunts.length}${fig8 && !fig8.safe ? " · Figure 8 by script" : ""}`} />
        <Tile label="False positives" value={`${fp}`} foot={`${fpRuns.toLocaleString()} runs of correct Raft`} good={fp === 0} bad={fp > 0} />
        <Tile label="Faults removed by shrinking" value={shrinkPct == null ? "—" : `${shrinkPct}%`} foot={`${b.shrinks.length} reproductions`} />
      </div>

      <Panel title="Bug hunt · random vs swarm vs coverage-guided" aside={
        <span className="text-[11px] text-muted-foreground">{b.params.trials} trials · budget {b.params.budget} runs · {b.params.nodes} nodes</span>
      }>
        <HuntTable hunts={b.hunts} onOpen={onOpen} />
      </Panel>

      <div className="grid gap-4 xl:grid-cols-[1.1fr_1fr]">
        <Panel title="State coverage reached"><CoverageChart hunts={b.hunts} /></Panel>
        <Panel title="Shrunk reproductions"><ShrinkTable b={b} onOpen={onOpen} /></Panel>
      </div>

      {!!b.scenarios?.length && (
        <Panel title="Scripted scenario · Raft Figure 8" aside={<span className="text-[11px] text-muted-foreground">3 nodes, no leader no-op, adversary reacts to live roles</span>}>
          <ScenarioRows rows={b.scenarios} onOpen={onOpen} />
        </Panel>
      )}

      <Panel title="Random seeds per mode" aside={<span className="text-[11px] text-muted-foreground">5 nodes · each bug on its own read path</span>}>
        <Table className="text-[13px]">
          <TableHeader><TableRow className="hover:bg-transparent">
            {["Mode", "Read path", "Failing", "First failing seed", "Failure kinds", "Check time"].map((h) => <TableHead key={h} className={th}>{h}</TableHead>)}
          </TableRow></TableHeader>
          <TableBody>
            {b.matrix.map((m, i) => (
              <TableRow key={i}>
                <TableCell className="px-4 font-mono">{m.bug}</TableCell>
                <TableCell className="px-4 text-muted-foreground">{m.reads}{m.leader_noop ? "" : ", no leader no-op"}</TableCell>
                <TableCell className="px-4">
                  <span className={cn("tnum font-mono", m.bug === "none" ? (m.failing ? "text-bad" : "text-ok") : m.failing ? "text-foreground" : "text-muted-foreground")}>
                    {m.failing} / {m.seeds}
                  </span>
                </TableCell>
                <TableCell className="px-4">
                  {m.first_failing_seed == null ? <span className="text-muted-foreground">—</span> : (
                    <Button variant="link" size="sm" className="h-auto p-0 font-mono" onClick={() => onOpen({ seed: m.first_failing_seed!, bug: m.bug as Bug, reads: m.reads, nodes: m.nodes, noop: m.leader_noop })}>
                      {m.first_failing_seed}<ArrowUpRight className="size-3" />
                    </Button>
                  )}
                </TableCell>
                <TableCell className="px-4 font-mono text-[12px] text-muted-foreground">{Object.entries(m.by_kind).map(([k, v]) => `${k} ×${v}`).join(", ") || "—"}</TableCell>
                <TableCell className="tnum px-4 font-mono text-[12px] text-muted-foreground">{m.mean_check_ms ?? "—"} ms</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Panel>
      <p className="text-[11px] text-muted-foreground">Generated {b.generated} in {Math.round(b.wall_s / 60)} min, single core.</p>
    </div>
  )
}

function Tile({ label, value, foot, good, bad }: { label: string; value: string; foot: string; good?: boolean; bad?: boolean }) {
  return (
    <div className="bg-card px-4 py-3">
      <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-muted-foreground">{label}</div>
      <div className={cn("tnum mt-1 font-mono text-[22px] font-medium leading-none", good && "text-ok", bad && "text-bad")}>{value}</div>
      <div className="mt-1.5 text-[11px] text-muted-foreground">{foot}</div>
    </div>
  )
}

function Runs({ s, budget }: { s: Strategy; budget: number }) {
  // one tick per trial along a 0..budget track; misses sit at the end, hollow
  return (
    <div className="grid gap-1">
      <div className="relative h-3 w-28 shrink-0">
        <div className="absolute inset-x-0 top-1/2 h-px bg-border" />
        {s.runs_to_failure.map((r, i) => (
          <span key={i} title={r ? `found at run ${r}` : "not found"}
            className={cn("absolute top-1/2 size-2 -translate-x-1/2 -translate-y-1/2 rounded-full", r ? "bg-foreground/80" : "border border-muted-foreground/50 bg-card")}
            style={{ left: `${((r ?? budget) / budget) * 100}%` }} />
        ))}
      </div>
      <span className="tnum whitespace-nowrap font-mono text-[12px]">
        {s.found}/{s.runs_to_failure.length}
        <span className="text-muted-foreground"> · {s.median_runs == null ? "—" : `median ${Math.round(s.median_runs)}`}</span>
      </span>
    </div>
  )
}

function HuntTable({ hunts, onOpen }: { hunts: Hunt[]; onOpen: Open }) {
  return (
    <Table className="text-[13px]">
      <TableHeader><TableRow className="hover:bg-transparent">
        {["Bug", "Random", "Swarm", "Coverage-guided", "Guided vs random", ""].map((h) => <TableHead key={h} className={th}>{h}</TableHead>)}
      </TableRow></TableHeader>
      <TableBody>
        {hunts.map((h) => {
          const r = h.strategies.random, w = h.strategies.swarm, g = h.strategies.guided
          const speed = g.median_runs && r.median_runs ? r.median_runs / g.median_runs : null
          const ex = g.example ?? w.example ?? r.example
          const by = g.example ? "guided" : w.example ? "swarm" : "random"
          return (
            <TableRow key={h.bug}>
              <TableCell className="px-4">
                <div className="font-mono">{h.bug}</div>
                <div className="text-[11px] text-muted-foreground">{h.config.reads}{h.config.leader_noop ? "" : ", no leader no-op"}</div>
              </TableCell>
              <TableCell className="px-4"><Runs s={r} budget={h.budget} /></TableCell>
              <TableCell className="px-4"><Runs s={w} budget={h.budget} /></TableCell>
              <TableCell className="px-4"><Runs s={g} budget={h.budget} /></TableCell>
              <TableCell className="tnum px-4 font-mono">
                {speed ? `${speed.toFixed(1)}×` : g.found > r.found ? <span className="text-ok">only guided</span> : <span className="text-muted-foreground">—</span>}
              </TableCell>
              <TableCell className="px-4 text-right">
                {ex && (
                  <Button variant="ghost" size="sm" onClick={() => onOpen(
                    { seed: ex.seed, bug: h.bug as Bug, reads: h.config.reads, nodes: h.config.nodes, noop: h.config.leader_noop },
                    { schedule: ex.schedule, duration_ms: h.config.duration_ms, clients: 4, label: `found by ${by} search` })}>
                    Open<ArrowUpRight />
                  </Button>
                )}
              </TableCell>
            </TableRow>
          )
        })}
      </TableBody>
    </Table>
  )
}

function CoverageChart({ hunts }: { hunts: Hunt[] }) {
  // open on the hunt where strategies differ most: the found bug that took random search longest
  const [bug, setBug] = useState(() => [...hunts].filter((x) => x.strategies.random.found || x.strategies.guided.found)
    .sort((a, b) => (b.strategies.random.median_runs ?? b.budget) - (a.strategies.random.median_runs ?? a.budget))[0]?.bug ?? hunts[0]?.bug ?? "")
  const h = hunts.find((x) => x.bug === bug) ?? hunts[0]
  const data = useMemo(() => h ? h.strategies.random.coverage_curve.map((p, i) => ({
    run: p.run, random: p.features, swarm: h.strategies.swarm.coverage_curve[i]?.features, guided: h.strategies.guided.coverage_curve[i]?.features,
  })) : [], [h])
  if (!h) return null
  return (
    <div>
      <div className="flex items-center gap-2 px-4 pt-3">
        <Select value={bug} onValueChange={(v) => v && setBug(v)} items={hunts.map((x) => ({ value: x.bug, label: x.bug }))}>
          <SelectTrigger size="sm" className="w-52 font-mono text-[12px]"><SelectValue /></SelectTrigger>
          <SelectContent>{hunts.map((x) => <SelectItem key={x.bug} value={x.bug} className="font-mono text-[12px]">{x.bug}</SelectItem>)}</SelectContent>
        </Select>
        <span className="text-[11px] text-muted-foreground">distinct protocol-state features, mean of {h.trials} trials</span>
      </div>
      <div className="h-60 px-2 pb-2 pt-3">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ left: 0, right: 16, top: 4, bottom: 0 }}>
            <CartesianGrid vertical={false} stroke="var(--grid)" />
            <XAxis dataKey="run" tickLine={false} axisLine={false} tick={{ fontSize: 11, fontFamily: "var(--font-mono)", fill: "var(--muted-foreground)" }} />
            <YAxis width={40} tickLine={false} axisLine={false} tick={{ fontSize: 11, fontFamily: "var(--font-mono)", fill: "var(--muted-foreground)" }} />
            <Tooltip contentStyle={{ background: "var(--popover)", border: "1px solid var(--border)", borderRadius: 8, fontSize: 12, fontFamily: "var(--font-mono)" }}
              labelFormatter={(v) => `run ${v}`} />
            <RLegend iconType="plainline" wrapperStyle={{ fontSize: 11 }} />
            <Line dataKey="random" stroke="var(--muted-foreground)" strokeDasharray="4 3" dot={false} strokeWidth={1.5} isAnimationActive={false} />
            <Line dataKey="swarm" stroke="var(--candidate)" dot={false} strokeWidth={1.5} isAnimationActive={false} />
            <Line dataKey="guided" stroke="var(--leader)" dot={false} strokeWidth={2} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  )
}

function ScenarioRows({ rows, onOpen }: { rows: Scenario[]; onOpen: Open }) {
  return (
    <div className="grid divide-y lg:grid-cols-2 lg:divide-x lg:divide-y-0">
      {rows.map((s) => (
        <div key={String(s.bug)} className="grid gap-2 px-4 py-3">
          <div className="flex items-center gap-2 text-[13px]">
            <span className="font-mono">{s.bug ? "commit_old_terms" : "correct Raft"}</span>
            {s.safe ? <span className="text-ok">safe</span>
              : <span className="inline-flex items-center gap-1 text-bad"><OctagonAlert className="size-3.5" />{s.violations.join(", ")}</span>}
            <Button variant="ghost" size="sm" className="ml-auto" onClick={() => onOpen(
              { seed: 1, nodes: 3, reads: "readindex", noop: false, nemesis: false, drop: 0, bug: s.bug ? "commit_old_terms" : "none" },
              { schedule: [], duration_ms: 3000, clients: 4, label: "scripted Figure 8", scenario: "figure8" })}>
              Open<ArrowUpRight />
            </Button>
          </div>
          <ol className="grid grid-cols-[52px_1fr] gap-x-2 gap-y-0.5 text-[12px]">
            {s.steps.map((st, i) => (
              <li key={i} className="contents">
                <span className="tnum text-right font-mono text-muted-foreground">{st.t}ms</span>
                <span className={cn(st.step.startsWith("old-term entries committed") && "font-medium text-bad")}>{st.step}{st.node ? <span className="font-mono text-muted-foreground"> {st.node}</span> : null}</span>
              </li>
            ))}
          </ol>
        </div>
      ))}
    </div>
  )
}

function ShrinkTable({ b, onOpen }: { b: Bench; onOpen: Open }) {
  if (!b.shrinks.length) return <p className="px-4 py-8 text-center text-[13px] text-muted-foreground">No failing schedule to shrink.</p>
  return (
    <Table className="text-[13px]">
      <TableHeader><TableRow className="hover:bg-transparent">
        {["Bug", "Failure", "Faults", "Ops", ""].map((h) => <TableHead key={h} className={th}>{h}</TableHead>)}
      </TableRow></TableHeader>
      <TableBody>
        {b.shrinks.map((s) => {
          const cfg = s.config_full as { nodes: number; reads: RunParams["reads"]; leader_noop: boolean }
          return (
            <TableRow key={s.bug}>
              <TableCell className="px-4 font-mono">{s.bug}</TableCell>
              <TableCell className="px-4">
                <span className="inline-flex items-center gap-1 text-bad"><OctagonAlert className="size-3.5" /><span className="font-mono text-[12px]">{s.failure}</span></span>
              </TableCell>
              <TableCell className="tnum px-4 font-mono"><span className="text-muted-foreground">{s.before.faults} →</span> {s.after.faults}</TableCell>
              <TableCell className="tnum px-4 font-mono"><span className="text-muted-foreground">{s.before.ops} →</span> {s.after.ops}</TableCell>
              <TableCell className="px-4 text-right">
                <Button variant="ghost" size="sm" onClick={() => onOpen(
                  { seed: s.seed, bug: s.bug as Bug, reads: cfg.reads, nodes: cfg.nodes, noop: cfg.leader_noop },
                  { schedule: s.schedule, duration_ms: s.after.duration_ms, clients: s.after.clients, label: `shrunk: ${s.after.faults} of ${s.before.faults} faults` })}>
                  Replay<ArrowUpRight />
                </Button>
              </TableCell>
            </TableRow>
          )
        })}
      </TableBody>
    </Table>
  )
}

