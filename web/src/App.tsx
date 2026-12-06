/*
 * Quorum console. One question per screen: "is this seed's execution safe, and if not, where
 * does it break?"
 *   primary action   — Hunt the next failing seed
 *   secondary        — step seed, change bug / nodes / drop / nemesis (each re-runs instantly;
 *                      the simulation is deterministic and ~30 ms)
 *   tertiary         — sweep every bug mode, ⌘K palette, zoom the time window
 * Tokens: src/index.css (light instrument palette). Numbers are tabular mono; status colour is
 * always paired with an icon or a word.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import { ChevronLeft, ChevronRight, Command as CommandIcon, Crosshair, FlaskConical, Layers, Loader2, Microscope, Scissors, Search, Square } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Slider } from "@/components/ui/slider"
import { Switch } from "@/components/ui/switch"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { Kbd } from "@/components/ui/kbd"
import { CommandDialog, Command, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList, CommandShortcut } from "@/components/ui/command"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { api, BUGS, READS, readsFor, type Bug, type Override, type ReadPath, type RunParams, type ShrinkResult, type Sweep } from "@/lib/api"
import { SchedulePanel } from "@/components/Schedule"
import { BenchView } from "@/components/BenchView"
import { ClusterTimeline, HistoryLanes, fmtT } from "@/components/Timelines"
import { Invariants, KeyTable, Kpis, Legend, Panel, Sw, SweepChart, Verdict } from "@/components/Panels"

const DEFAULTS: RunParams = { seed: 7, nodes: 5, drop: 0.02, bug: "none", nemesis: true, reads: "readindex", noop: true }
type View = "explore" | "bench"

function readUrl(): RunParams {
  const q = new URLSearchParams(location.search)
  const n = (k: string, d: number) => (q.has(k) && !Number.isNaN(+q.get(k)!) ? +q.get(k)! : d)
  const bug = (q.get("bug") ?? "none") as Bug
  return {
    seed: n("seed", DEFAULTS.seed), nodes: Math.min(9, Math.max(1, n("nodes", DEFAULTS.nodes))), drop: n("drop", DEFAULTS.drop),
    bug: BUGS.some((b) => b.value === bug) ? bug : "none", nemesis: q.get("nemesis") !== "false",
    reads: READS.some((r) => r.value === q.get("reads")) ? (q.get("reads") as ReadPath) : DEFAULTS.reads,
    noop: q.get("noop") !== "false",
  }
}

const runKey = (p: RunParams, o?: Override | null) => ["run", p, o ?? null] as const
const same = (a: RunParams, b: RunParams) => (Object.keys(a) as (keyof RunParams)[]).every((k) => a[k] === b[k])

export default function App() {
  const qc = useQueryClient()
  const [p, setP] = useState<RunParams>(readUrl)
  const set = useCallback((patch: Partial<RunParams>) => setP((o) => ({ ...o, ...patch })), [])
  const [palette, setPalette] = useState(false)
  const [hunting, setHunting] = useState(false)
  const stopHunt = useRef(false)
  const [view, setView] = useState<View>(() => (new URLSearchParams(location.search).get("view") === "bench" ? "bench" : "explore"))
  // an explicit schedule (shrunk, or found by a search) applies only to the params it was made for
  const [pinned, setPinned] = useState<{ p: RunParams; o: Override; shrunk?: ShrinkResult } | null>(null)
  const override = pinned && same(pinned.p, p) ? pinned.o : null

  useEffect(() => {
    const q = new URLSearchParams({ seed: String(p.seed), nodes: String(p.nodes), drop: String(p.drop), bug: p.bug, nemesis: String(p.nemesis), reads: p.reads, noop: String(p.noop) })
    if (view === "bench") q.set("view", "bench")
    history.replaceState(null, "", `?${q}`)
  }, [p, view])

  const run = useQuery({ queryKey: runKey(p, override), queryFn: () => api.run(p, override), placeholderData: keepPreviousData, staleTime: Infinity, enabled: view === "explore" })

  const open = useCallback((patch: Partial<RunParams>, o?: Override | null) => {
    const next = { ...p, ...patch }
    setP(next)
    setPinned(o ? { p: next, o } : null)
    setView("explore")
  }, [p])

  const shrink = useMutation({
    mutationFn: () => api.shrink(p, override),
    onSuccess: (r) => {
      if (!r.ok) return toast.info("Nothing to shrink", { description: r.reason })
      if (r.result) qc.setQueryData(runKey(p, { schedule: r.schedule, duration_ms: r.after.duration_ms, clients: r.after.clients, label: "" }), r.result)
      setPinned({ p, o: { schedule: r.schedule, duration_ms: r.after.duration_ms, clients: r.after.clients, label: `shrunk: ${r.after.faults} of ${r.before.faults} faults` }, shrunk: r })
      toast.success(`Shrunk to ${r.after.faults} fault${r.after.faults === 1 ? "" : "s"}`, { description: `${r.before.ops} → ${r.after.ops} operations, ${r.runs} replays, still ${r.failure}` })
    },
    onError: (e) => toast.error("Shrink failed", { description: String(e) }),
  })
  const data = run.data
  const T = data ? data.config.duration_ms + data.config.settle_ms : 7500
  const [win, setWin] = useState<[number, number] | null>(null)
  const domain: [number, number] = win && win[1] <= T ? win : [0, T]

  const hunt = useCallback(async () => {
    if (hunting) { stopHunt.current = true; return }
    stopHunt.current = false
    setHunting(true)
    const id = toast.loading("Hunting for a failing seed…")
    try {
      for (let s = p.seed + 1, i = 0; i < 200; i++, s++) {
        if (stopHunt.current) { toast.info("Hunt stopped", { id }); return }
        const q = { ...p, seed: s }
        const d = await qc.fetchQuery({ queryKey: runKey(q), queryFn: () => api.run(q), staleTime: Infinity })
        if (i % 5 === 0) toast.loading(`Hunting… seed ${s}`, { id })
        if (!d.safe) { setP(q); toast.error(`Seed ${s} fails`, { id, description: `${i + 1} seed${i ? "s" : ""} searched` }); return }
      }
      toast.success("No failing seed in the next 200", { id })
    } catch (e) {
      toast.error("Hunt failed", { id, description: String(e) })
    } finally { setHunting(false) }
  }, [hunting, p, qc])

  const sweep = useMutation({
    mutationFn: async () => {
      const out: (Sweep & { mode: Bug })[] = []
      for (const b of BUGS) out.push({ ...(await api.sweep(100, b.value, readsFor(b.value, p.reads))), mode: b.value })
      return out
    },
    onError: (e) => toast.error("Sweep failed", { description: String(e) }),
  })

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setPalette((o) => !o); return }
      const t = e.target as HTMLElement
      if (t.closest("input, textarea, [role=combobox], [role=slider]") || e.metaKey || e.ctrlKey || e.altKey) return
      if (e.key === "ArrowRight") set({ seed: p.seed + 1 })
      else if (e.key === "ArrowLeft") set({ seed: Math.max(0, p.seed - 1) })
      else if (e.key.toLowerCase() === "h") hunt()
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [p.seed, set, hunt])

  const act = (f: () => void) => () => { f(); setPalette(false) }

  return (
    <div className="min-h-svh">
      <header className="border-b bg-card">
        <div className="flex h-14 items-center gap-4 px-6">
          <div className="flex items-center gap-2.5">
            <Glyph />
            <span className="text-[17px] font-semibold tracking-[-0.02em]">quorum</span>
          </div>
          <span className="hidden text-[13px] text-muted-foreground lg:block">Raft under deterministic chaos</span>
          <Tabs value={view} onValueChange={(v) => setView(v as View)} className="ml-4">
            <TabsList>
              <TabsTrigger value="explore"><Microscope />Explorer</TabsTrigger>
              <TabsTrigger value="bench" data-testid="tab-bench"><FlaskConical />Benchmark</TabsTrigger>
            </TabsList>
          </Tabs>
          <Button variant="outline" size="sm" className="ml-auto gap-2 text-muted-foreground" onClick={() => setPalette(true)}>
            <Search className="size-3.5" />Commands<Kbd className="ml-1"><CommandIcon className="size-3" />K</Kbd>
          </Button>
        </div>
        {view === "explore" && <div className="flex flex-wrap items-end gap-x-5 gap-y-3 border-t bg-background/60 px-6 py-3">
          <Field label="Seed">
            <div className="flex">
              <Button variant="outline" size="icon" className="rounded-r-none" aria-label="Previous seed" onClick={() => set({ seed: Math.max(0, p.seed - 1) })}><ChevronLeft /></Button>
              <Input aria-label="Seed" type="number" min={0} value={p.seed} onChange={(e) => e.target.value !== "" && set({ seed: Math.max(0, +e.target.value) })}
                className="tnum w-20 rounded-none border-x-0 text-center font-mono" />
              <Button variant="outline" size="icon" className="rounded-l-none" aria-label="Next seed" onClick={() => set({ seed: p.seed + 1 })}><ChevronRight /></Button>
            </div>
          </Field>
          <Field label="Nodes">
            <Select value={String(p.nodes)} onValueChange={(v) => v && set({ nodes: +v })} items={Array.from({ length: 9 }, (_, i) => ({ value: String(i + 1), label: String(i + 1) }))}>
              <SelectTrigger aria-label="Nodes" className="w-[72px] font-mono"><SelectValue /></SelectTrigger>
              <SelectContent>{Array.from({ length: 9 }, (_, i) => <SelectItem key={i} value={String(i + 1)} className="font-mono">{i + 1}</SelectItem>)}</SelectContent>
            </Select>
          </Field>
          <Field label={<>Packet drop <span className="tnum font-mono normal-case tracking-normal text-foreground">{p.drop.toFixed(2)}</span></>}>
            <Slider aria-label="Packet drop probability" className="w-36 py-3" min={0} max={0.5} step={0.01} value={[p.drop]}
              onValueChange={(v) => set({ drop: Array.isArray(v) ? v[0] : v })} />
          </Field>
          <Field label="Injected bug">
            <Select value={p.bug} onValueChange={(v) => v && set({ bug: v as Bug, reads: readsFor(v as Bug, p.reads) })} items={BUGS}>
              <SelectTrigger aria-label="Injected bug" className="w-[190px] font-mono text-[13px]"><SelectValue /></SelectTrigger>
              <SelectContent>{BUGS.map((b) => <SelectItem key={b.value} value={b.value} className="font-mono text-[13px]" title={b.hint}>{b.label}</SelectItem>)}</SelectContent>
            </Select>
          </Field>
          <Field label="Reads">
            <Select value={p.reads} onValueChange={(v) => v && set({ reads: v as ReadPath })} items={READS}>
              <SelectTrigger aria-label="Read path" className="w-[150px] text-[13px]"><SelectValue /></SelectTrigger>
              <SelectContent>{READS.map((r) => <SelectItem key={r.value} value={r.value} className="text-[13px]">{r.label}</SelectItem>)}</SelectContent>
            </Select>
          </Field>
          <div className="flex h-9 items-center gap-2">
            <Switch id="nemesis" checked={p.nemesis} onCheckedChange={(c) => set({ nemesis: c })} />
            <Label htmlFor="nemesis" className="text-[13px]">Nemesis</Label>
          </div>
          <div className="flex h-9 items-center gap-2" title="New leaders append a no-op entry. It masks the Figure-8 bug.">
            <Switch id="noop" checked={p.noop} onCheckedChange={(c) => set({ noop: c })} />
            <Label htmlFor="noop" className="text-[13px]">Leader no-op</Label>
          </div>
          <div className="ml-auto flex items-center gap-2">
            <Button variant="outline" onClick={() => sweep.mutate()} disabled={sweep.isPending}>
              {sweep.isPending ? <Loader2 className="animate-spin" /> : <Layers />}Sweep all modes
            </Button>
            <Button onClick={hunt} className="min-w-44" data-testid="hunt">
              {hunting ? <><Square className="fill-current" />Stop hunting</> : <><Crosshair />Hunt failing seed<Kbd className="ml-1 bg-primary-foreground/15 text-primary-foreground">H</Kbd></>}
            </Button>
          </div>
        </div>}
      </header>

      <main className="grid gap-4 px-6 py-5">
        {view === "bench" ? <BenchView onOpen={open} /> : <>
        {run.isError && !data && <div className="rounded-lg border border-bad/30 bg-bad/5 px-4 py-3 text-sm text-bad">Could not reach the API: {String(run.error)}</div>}
        {!data ? <Loading /> : (
          <>
            <div className={run.isFetching ? "opacity-70 transition-opacity" : "transition-opacity"}><Verdict run={data} /></div>
            <Kpis run={data} />

            <Panel title="Cluster timeline" aside={
              <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
                <Legend items={[
                  { label: "follower", swatch: <Sw c="var(--follower)" /> }, { label: "candidate", swatch: <Sw c="var(--candidate)" /> },
                  { label: "leader", swatch: <Sw c="var(--leader)" /> }, { label: "crashed", swatch: <Sw c="var(--crash)" /> },
                  { label: "minority partition", swatch: <Sw c="var(--isolated)" hatch /> },
                ]} />
                <Zoom T={T} domain={domain} onChange={setWin} />
              </div>
            }>
              <ClusterTimeline run={data} domain={domain} />
            </Panel>

            <Panel title="Client history" aside={
              <Legend items={[
                { label: "ok", swatch: <Sw c="color-mix(in oklch, var(--ok) 55%, transparent)" /> },
                { label: "indeterminate", swatch: <Sw c="color-mix(in oklch, var(--info) 35%, transparent)" dash /> },
                { label: "blamed by checker", swatch: <Sw c="var(--bad)" /> },
              ]} />
            }>
              <HistoryLanes run={data} domain={domain} />
            </Panel>

            <div className="grid gap-4 lg:grid-cols-2">
              <Panel title="Fault schedule">
                <SchedulePanel schedule={data.schedule} unsafe={!data.safe} override={override} shrinking={shrink.isPending}
                  shrunk={pinned?.shrunk ?? null} onShrink={() => shrink.mutate()} onReset={() => setPinned(null)} />
              </Panel>
              <Panel title="Linearizability per key"><KeyTable run={data} /></Panel>
              <Panel title="Safety invariants"><Invariants run={data} /></Panel>
              <Panel title="Bug sweep · 100 seeds per mode" aside={
                sweep.data && <span className="text-[11px] text-muted-foreground">click a bar to open its first failing seed</span>
              }>
                {sweep.data ? <SweepChart rows={sweep.data} onPick={(bug, seed) => set({ bug, seed })} />
                  : sweep.isPending ? <div className="grid gap-2 p-4">{BUGS.map((b) => <Skeleton key={b.value} className="h-8" />)}</div>
                    : (
                      <div className="flex h-[188px] flex-col items-center justify-center gap-3 px-6 text-center">
                        <p className="max-w-xs text-[13px] text-muted-foreground">Run 100 seeds under each injected bug and under correct Raft to compare how often the harness catches it.</p>
                        <Button variant="outline" size="sm" onClick={() => sweep.mutate()}><Layers />Sweep all modes</Button>
                      </div>
                    )}
              </Panel>
            </div>
          </>
        )}
        </>}
      </main>

      <CommandDialog open={palette} onOpenChange={setPalette} title="Commands" description="Run Quorum actions">
        <Command>
          <CommandInput placeholder="Type a command…" />
          <CommandList>
            <CommandEmpty>No command.</CommandEmpty>
            <CommandGroup heading="Run">
              <CommandItem onSelect={act(hunt)}><Crosshair />Hunt next failing seed<CommandShortcut>H</CommandShortcut></CommandItem>
              <CommandItem onSelect={act(() => set({ seed: p.seed + 1 }))}><ChevronRight />Next seed<CommandShortcut>→</CommandShortcut></CommandItem>
              <CommandItem onSelect={act(() => set({ seed: Math.max(0, p.seed - 1) }))}><ChevronLeft />Previous seed<CommandShortcut>←</CommandShortcut></CommandItem>
              <CommandItem onSelect={act(() => sweep.mutate())}><Layers />Sweep all bug modes</CommandItem>
              <CommandItem onSelect={act(() => set({ nemesis: !p.nemesis }))}>Turn nemesis {p.nemesis ? "off" : "on"}</CommandItem>
              <CommandItem onSelect={act(() => setWin(null))}>Reset zoom</CommandItem>
              {data && !data.safe && !override && <CommandItem onSelect={act(() => shrink.mutate())}><Scissors />Shrink this failure</CommandItem>}
              <CommandItem onSelect={act(() => setView(view === "bench" ? "explore" : "bench"))}><FlaskConical />Open {view === "bench" ? "explorer" : "benchmark"}</CommandItem>
            </CommandGroup>
            <CommandGroup heading="Injected bug">
              {BUGS.map((b) => <CommandItem key={b.value} value={`bug ${b.label}`} onSelect={act(() => set({ bug: b.value }))} className="font-mono">{b.label}{p.bug === b.value && <CommandShortcut>current</CommandShortcut>}</CommandItem>)}
            </CommandGroup>
          </CommandList>
        </Command>
      </CommandDialog>
    </div>
  )
}

function Field({ label, children }: { label: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="grid gap-1.5">
      <span className="text-[11px] font-medium uppercase tracking-[0.06em] text-muted-foreground">{label}</span>
      {children}
    </div>
  )
}

function Zoom({ T, domain, onChange }: { T: number; domain: [number, number]; onChange: (d: [number, number] | null) => void }) {
  return (
    <div className="flex items-center gap-2.5">
      <span className="tnum w-32 whitespace-nowrap text-right font-mono text-[11px] text-muted-foreground">{fmtT(domain[0])} – {fmtT(domain[1])}</span>
      <Slider aria-label="Time window" className="w-40" min={0} max={T} step={50} minStepsBetweenValues={4} value={domain}
        onValueChange={(v) => Array.isArray(v) && onChange(v[0] === 0 && v[1] === T ? null : [v[0], v[1]])} />
    </div>
  )
}

function Glyph() {
  // five nodes, one leader: the brand mark is the cluster itself
  const pts = useMemo(() => Array.from({ length: 5 }, (_, i) => { const a = -Math.PI / 2 + (i * 2 * Math.PI) / 5; return [10 + 7 * Math.cos(a), 10 + 7 * Math.sin(a)] }), [])
  return (
    <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden>
      {pts.map(([x, y], i) => <circle key={i} cx={x} cy={y} r={i === 0 ? 2.6 : 2} fill={i === 0 ? "var(--leader)" : "var(--foreground)"} opacity={i === 0 ? 1 : 0.35} />)}
    </svg>
  )
}

function Loading() {
  return (
    <div className="grid gap-4">
      <Skeleton className="h-14" />
      <Skeleton className="h-24" />
      <Skeleton className="h-56" />
      <Skeleton className="h-52" />
    </div>
  )
}
