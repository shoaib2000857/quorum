// The fault schedule as data: every partition, crash and skew the nemesis applies, in order.
// Unsafe runs offer Shrink (delta debugging to a 1-minimal schedule that fails the same way).
import { Fragment } from "react"
import { Clock, Scissors, Unplug, Power, RotateCcw, Zap, Waypoints, Split, Undo2, Loader2 } from "lucide-react"
import { Button } from "@/components/ui/button"
import { ScrollArea } from "@/components/ui/scroll-area"
import type { Fault, Override, ShrinkResult } from "@/lib/api"
import { fmtT } from "./Timelines"

const ICON: Record<string, typeof Clock> = {
  partition: Split, isolate: Unplug, bridge: Waypoints, crash: Power, restart: RotateCcw,
  bounce: RotateCcw, crash_on: Zap, skew: Clock, heal: Undo2,
}

export function describe(e: Fault): string {
  switch (e.f) {
    case "partition": return e.groups!.map((g) => g.join(" ")).join("  |  ")
    case "bridge": return `${e.sides![0].join(" ")}  ↔ ${e.bridge} ↔  ${e.sides![1].join(" ")}`
    case "isolate": return `cut off ${e.node}`
    case "crash": return `${e.node}`
    case "restart": return e.node === "any" ? "first crashed node" : `${e.node}`
    case "bounce": return `${e.node}, back after ${e.down} ms`
    case "crash_on": return `${e.node} right after it sends ${e.msg}, back after ${e.down} ms`
    case "skew": return `${e.node} clock ×${e.rate}`
    default: return "all links restored"
  }
}

export function SchedulePanel({ schedule, unsafe, override, shrinking, shrunk, onShrink, onReset }: {
  schedule: Fault[]
  unsafe: boolean
  override: Override | null
  shrinking: boolean
  shrunk: ShrinkResult | null
  onShrink: () => void
  onReset: () => void
}) {
  return (
    <div className="flex h-full flex-col" data-testid="schedule">
      <div className="flex flex-wrap items-center gap-2 border-b px-4 py-2.5">
        <span className="text-[13px]"><span className="tnum font-mono font-medium">{schedule.length}</span> <span className="text-muted-foreground">faults</span></span>
        {override && <span className="rounded border bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground">{override.label}</span>}
        <div className="ml-auto flex gap-1.5">
          {override && <Button variant="ghost" size="sm" onClick={onReset}><Undo2 />Seed schedule</Button>}
          {unsafe && !override && (
            <Button size="sm" variant="outline" onClick={onShrink} disabled={shrinking} data-testid="shrink">
              {shrinking ? <Loader2 className="animate-spin" /> : <Scissors />}Shrink
            </Button>
          )}
        </div>
      </div>
      {shrunk?.ok && override && (
        <div className="grid grid-cols-3 gap-px border-b bg-border text-center">
          {([["faults", "faults"], ["ops", "operations"], ["duration_ms", "duration"]] as const).map(([k, label]) => (
            <div key={k} className="bg-card px-2 py-2">
              <div className="tnum font-mono text-[13px]">
                <span className="text-muted-foreground line-through decoration-1">{k === "duration_ms" ? fmtT(shrunk.before[k]) : shrunk.before[k]}</span>
                {" → "}<span className="font-medium">{k === "duration_ms" ? fmtT(shrunk.after[k]) : shrunk.after[k]}</span>
              </div>
              <div className="text-[11px] text-muted-foreground">{label}</div>
            </div>
          ))}
        </div>
      )}
      <ScrollArea className="max-h-[260px] min-h-0 flex-1">
        {schedule.length === 0 ? (
          <p className="px-4 py-6 text-center text-[13px] text-muted-foreground">
            {override?.scenario ? "Faults come from a script that reacts to live roles (quorum/scenarios.py)." : "No faults. The network and every node stay healthy."}
          </p>
        ) : (
          <ol className="grid grid-cols-[56px_18px_76px_1fr] items-center gap-x-2 gap-y-1.5 px-4 py-3 text-[12.5px]">
            {schedule.map((e, i) => {
              const Icon = ICON[e.f] ?? Clock
              return (
                <Fragment key={i}>
                  <span className="tnum text-right font-mono text-[11px] text-muted-foreground">{fmtT(e.t)}</span>
                  <Icon className="size-3.5 text-muted-foreground" />
                  <span className="font-mono text-[12px]">{e.f}</span>
                  <span className="truncate text-muted-foreground" title={describe(e)}>{describe(e)}</span>
                </Fragment>
              )
            })}
          </ol>
        )}
      </ScrollArea>
    </div>
  )
}
