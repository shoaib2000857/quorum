import { Fragment, useMemo, useState } from "react"
import { AnimatePresence, motion } from "motion/react"
import { Area, AreaChart, Bar, BarChart, Cell, ResponsiveContainer, XAxis, YAxis } from "recharts"
import { createColumnHelper, flexRender, getCoreRowModel, getExpandedRowModel, useReactTable, type ExpandedState } from "@tanstack/react-table"
import { ChevronRight, CircleCheck, OctagonAlert, ShieldCheck } from "lucide-react"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { cn } from "@/lib/utils"
import type { Bug, KeyResult, RunResult, Sweep } from "@/lib/api"
import { fmtVal, messageRate } from "@/lib/derive"

export function Panel({ title, aside, children, className }: { title: string; aside?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <section className={cn("overflow-hidden rounded-lg border bg-card shadow-[0_1px_2px_oklch(0.2_0.02_258/0.05)]", className)}>
      <header className="flex min-h-11 flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b px-4 py-2">
        <h2 className="text-[13px] font-medium">{title}</h2>
        {aside}
      </header>
      {children}
    </section>
  )
}

export function Legend({ items }: { items: { label: string; swatch: React.ReactNode }[] }) {
  return (
    <div className="flex flex-wrap items-center gap-x-3.5 gap-y-1 text-[11px] text-muted-foreground">
      {items.map((i) => <span key={i.label} className="flex items-center gap-1.5">{i.swatch}{i.label}</span>)}
    </div>
  )
}
export const Sw = ({ c, hatch, dash }: { c: string; hatch?: boolean; dash?: boolean }) => (
  <i className={cn("inline-block size-2.5 rounded-[2px]", dash && "border border-dashed border-foreground/40")}
    style={{ background: hatch ? `repeating-linear-gradient(45deg, ${c} 0 1.5px, transparent 1.5px 4px)` : c }} />
)

// ------------------------------------------------------------------ verdict
export function Verdict({ run }: { run: RunResult }) {
  const nonLin = !run.linearizability.linearizable
  const n = run.violations.length
  return (
    <AnimatePresence mode="popLayout" initial={false}>
      <motion.div
        key={`${run.seed}-${run.config.bug}-${run.safe}`}
        initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }}
        transition={{ duration: 0.18, ease: "easeOut" }}
        data-testid="verdict"
        data-safe={run.safe}
        className={cn("flex items-center gap-3 rounded-lg border px-4 py-3",
          run.safe ? "border-ok/25 bg-ok/[.06]" : "border-bad/30 bg-bad/[.07]")}
      >
        {run.safe ? <ShieldCheck className="size-5 shrink-0 text-ok" /> : <OctagonAlert className="size-5 shrink-0 text-bad" />}
        <div className="min-w-0">
          <div className={cn("font-medium", run.safe ? "text-ok" : "text-bad")}>
            {run.safe ? "Linearizable. All Raft invariants held." : [nonLin && "Non-linearizable history", n > 0 && `${n} invariant violation${n > 1 ? "s" : ""}`].filter(Boolean).join(" · ")}
          </div>
          <div className="text-xs text-muted-foreground">
            seed <span className="font-mono text-foreground">{run.seed}</span> · {run.config.nodes} nodes · {run.config.reads} reads · bug <span className="font-mono">{run.config.bug ?? "none"}</span>{run.failure && <> · first failure <span className="font-mono text-bad">{run.failure}</span></>}
          </div>
        </div>
      </motion.div>
    </AnimatePresence>
  )
}

// --------------------------------------------------------------------- KPIs
function Kpi({ label, children, foot }: { label: string; children: React.ReactNode; foot?: React.ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-1 bg-card px-4 py-3">
      <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-muted-foreground">{label}</div>
      <div className="tnum font-mono text-[22px] font-medium leading-none tracking-tight">{children}</div>
      <div className="mt-auto min-h-4 text-[11px] text-muted-foreground">{foot}</div>
    </div>
  )
}

export function Kpis({ run }: { run: RunResult }) {
  const s = run.stats
  const T = run.config.duration_ms + run.config.settle_ms
  const rate = useMemo(() => messageRate(run.trace, T, 150), [run, T])
  const explored = Object.values(run.linearizability.keys).reduce((a, k) => a + k.explored, 0)
  return (
    <div className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border bg-border md:grid-cols-5 [&>:last-child]:col-span-2 md:[&>:last-child]:col-span-1" data-testid="kpis">
      <Kpi label="Operations" foot={
        <div className="flex items-center gap-2">
          <div className="flex h-1.5 w-14 shrink-0 overflow-hidden rounded-full bg-muted">
            <div className="bg-ok" style={{ width: `${(s.ok / Math.max(1, s.ops)) * 100}%` }} />
            <div className="bg-info/60" style={{ width: `${(s.indeterminate / Math.max(1, s.ops)) * 100}%` }} />
          </div>
          <span className="tnum font-mono">{s.ok} ok · {s.indeterminate} indet</span>
        </div>
      }>{s.ops}</Kpi>
      <Kpi label="Availability" foot="ops that got an answer">{(s.availability * 100).toFixed(1)}<span className="text-sm text-muted-foreground">%</span></Kpi>
      <Kpi label="Terms · leaders" foot="elections under chaos">{s.terms}<span className="text-muted-foreground"> · </span>{s.leaders}</Kpi>
      <Kpi label="Messages" foot={
        <div className="h-5 w-full max-w-40">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={rate} margin={{ top: 1, bottom: 0, left: 0, right: 0 }}>
              <Area dataKey="n" type="monotone" stroke="var(--chart-5)" strokeWidth={1.2} fill="var(--chart-5)" fillOpacity={0.15} isAnimationActive={false} />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      }>{s.messages.toLocaleString()}</Kpi>
      <Kpi label="Checker" foot={`${explored.toLocaleString()} states explored`}>{s.check_wall_ms}<span className="text-sm text-muted-foreground"> ms</span></Kpi>
    </div>
  )
}

// ---------------------------------------------------------- per-key table
type KeyRow = KeyResult & { key: string }
const col = createColumnHelper<KeyRow>()

export function KeyTable({ run }: { run: RunResult }) {
  const data = useMemo(() => Object.entries(run.linearizability.keys).map(([key, r]) => ({ key, ...r })), [run])
  const [expanded, setExpanded] = useState<ExpandedState>(true)
  const columns = useMemo(() => [
    col.accessor("key", {
      header: "Key",
      cell: (c) => (
        <span className="flex items-center gap-1.5 font-mono font-medium">
          <ChevronRight className={cn("size-3.5 text-muted-foreground transition-transform", !c.row.getCanExpand() && "invisible", c.row.getIsExpanded() && "rotate-90")} />
          {c.getValue()}
        </span>
      ),
    }),
    col.accessor("ops", { header: () => <span className="block text-right">Ops</span>, cell: (c) => <span className="tnum block text-right font-mono">{c.getValue()}</span> }),
    col.accessor("explored", { header: () => <span className="block text-right">States explored</span>, cell: (c) => <span className="tnum block text-right font-mono">{c.getValue().toLocaleString()}</span> }),
    col.accessor("ok", {
      header: "Verdict",
      cell: (c) => {
        const ok = c.getValue()
        return ok === null ? <span className="text-info">budget exceeded</span>
          : ok ? <span className="inline-flex items-center gap-1 text-ok"><CircleCheck className="size-3.5" />linearizable</span>
            : <span className="inline-flex items-center gap-1 font-medium text-bad"><OctagonAlert className="size-3.5" />{c.row.original.blame.length} blamed</span>
      },
    }),
  ], [])
  const table = useReactTable({
    data, columns, state: { expanded }, onExpandedChange: setExpanded,
    getRowCanExpand: (r) => r.original.blame.length > 0,
    getCoreRowModel: getCoreRowModel(), getExpandedRowModel: getExpandedRowModel(),
  })

  return (
    <Table className="text-[13px]">
      <TableHeader>
        {table.getHeaderGroups().map((hg) => (
          <TableRow key={hg.id} className="hover:bg-transparent">
            {hg.headers.map((h) => <TableHead key={h.id} className="h-9 px-4 text-[11px] font-medium uppercase tracking-[0.06em] text-muted-foreground">{flexRender(h.column.columnDef.header, h.getContext())}</TableHead>)}
          </TableRow>
        ))}
      </TableHeader>
      <TableBody>
        {table.getRowModel().rows.map((r) => (
          <Fragment key={r.id}>
            <TableRow className={cn(r.getCanExpand() && "cursor-pointer")} onClick={r.getToggleExpandedHandler()}>
              {r.getVisibleCells().map((c) => <TableCell key={c.id} className="px-4">{flexRender(c.column.columnDef.cell, c.getContext())}</TableCell>)}
            </TableRow>
            {r.getIsExpanded() && r.getCanExpand() && (
              <TableRow className="bg-bad/[.035] hover:bg-bad/[.035]">
                <TableCell colSpan={4} className="whitespace-normal px-4 py-2">
                  <div className="mb-1 text-[11px] text-muted-foreground">No linearization can place these operations:</div>
                  <div className="flex flex-wrap gap-1.5">
                    {r.original.blame.slice(0, 24).map((b) => (
                      <code key={b.proc + b.op_id} className="rounded border border-bad/25 bg-card px-1.5 py-0.5 font-mono text-[11px]">
                        {b.proc} {b.f}{b.value !== null ? `(${fmtVal(b.value)})` : ""}→{fmtVal(b.out)} <span className="text-muted-foreground">@{b.invoke}</span>
                      </code>
                    ))}
                    {r.original.blame.length > 24 && <span className="text-[11px] text-muted-foreground">+{r.original.blame.length - 24} more</span>}
                  </div>
                </TableCell>
              </TableRow>
            )}
          </Fragment>
        ))}
      </TableBody>
    </Table>
  )
}

// --------------------------------------------------------------- invariants
const INVARIANTS = ["election safety", "leader completeness", "state-machine safety", "committed entries never truncated"]
export function Invariants({ run }: { run: RunResult }) {
  if (!run.violations.length)
    return (
      <ul className="divide-y text-[13px]">
        {INVARIANTS.map((i) => (
          <li key={i} className="flex items-center gap-2 px-4 py-2.5"><CircleCheck className="size-4 text-ok" />{i}<span className="ml-auto text-xs text-muted-foreground">held</span></li>
        ))}
      </ul>
    )
  return (
    <ul className="divide-y text-[13px]">
      {run.violations.map((v, i) => (
        <li key={i} className="flex items-start gap-3 px-4 py-2.5">
          <span className="tnum w-14 shrink-0 font-mono text-xs text-muted-foreground">{v.t}ms</span>
          <span className="font-medium text-bad">{v.kind}</span>
          <code className="ml-auto truncate font-mono text-[11px] text-muted-foreground">{fmtVal(Object.fromEntries(Object.entries(v).filter(([k]) => k !== "t" && k !== "kind")))}</code>
        </li>
      ))}
    </ul>
  )
}

// --------------------------------------------------------------------- sweep
export function SweepChart({ rows, onPick }: { rows: (Sweep & { mode: Bug })[]; onPick: (mode: Bug, seed: number) => void }) {
  const data = rows.map((r) => ({ ...r, rest: r.seeds - r.failing }))
  const pick = (d: { payload?: unknown }) => { const r = d.payload as Sweep & { mode: Bug }; if (r?.first_failing_seed != null) onPick(r.mode, r.first_failing_seed) }
  return (
    <div className="h-[188px] px-2 pt-3" data-testid="sweep">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} layout="vertical" margin={{ left: 8, right: 8, top: 0, bottom: 0 }} barCategoryGap={10}>
          <XAxis type="number" domain={[0, rows[0]?.seeds ?? 100]} hide />
          <YAxis yAxisId="l" type="category" dataKey="mode" width={132} tickLine={false} axisLine={false}
            tick={{ fontSize: 12, fontFamily: "var(--font-mono)", fill: "var(--foreground)" }} />
          <YAxis yAxisId="r" orientation="right" type="category" dataKey="failing" width={64} tickLine={false} axisLine={false}
            tickFormatter={(v) => `${v} / ${rows[0]?.seeds}`} tick={{ fontSize: 11, fontFamily: "var(--font-mono)", fill: "var(--muted-foreground)" }} />
          <Bar yAxisId="l" dataKey="failing" stackId="s" onClick={pick} className="cursor-pointer">
            {data.map((r) => <Cell key={r.mode} fill={r.mode === "none" ? (r.failing ? "var(--bad)" : "var(--ok)") : "var(--primary)"} />)}
          </Bar>
          <Bar yAxisId="l" dataKey="rest" stackId="s" fill="var(--muted)" radius={[0, 3, 3, 0]} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}
