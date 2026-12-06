/*
 * Swimlane timelines (visx). Content rank:
 *   primary   — who led when (leader spans + term), and where the checker blames operations
 *   secondary — crashes, minority partitions, candidates
 *   tertiary  — followers, the time axis
 * Both charts share one x-domain so a partition in the cluster lines up with the stalled
 * operations below it.
 */
import { useId, useMemo, type ReactNode } from "react"
import { scaleLinear } from "@visx/scale"
import { AxisTop } from "@visx/axis"
import { useParentSize } from "@visx/responsive"
import { useTooltip, TooltipWithBounds } from "@visx/tooltip"
import type { Op, RunResult } from "@/lib/api"
import { blamedSet, deriveCluster, fmtVal } from "@/lib/derive"

const M = { top: 30, left: 64, right: 14 }
export const fmtT = (v: number) => (v >= 1000 ? `${+(v / 1000).toFixed(2)}s` : `${Math.round(v)}ms`)

type Tip = { title: string; lines: string[]; tone?: "bad" | "ok" | "info" }

function Frame({ height, domain, children, tip }: {
  height: number
  domain: [number, number]
  tip: ReturnType<typeof useTooltip<Tip>>
  children: (x: (t: number) => number, w: number, clip: string) => ReactNode
}) {
  const { parentRef, width } = useParentSize({ debounceTime: 50 })
  const clip = useId().replace(/:/g, "")
  const x = useMemo(() => scaleLinear({ domain, range: [M.left, Math.max(M.left + 1, width - M.right)] }), [domain, width])
  return (
    <div ref={parentRef} className="trace-paper relative w-full" style={{ height }}>
      {width > 0 && (
        <svg width={width} height={height} className="block">
          <defs>
            <clipPath id={clip}><rect x={M.left} y={0} width={Math.max(0, width - M.left - M.right)} height={height} /></clipPath>
            <pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <rect width="6" height="6" fill="var(--isolated)" fillOpacity={0.1} />
              <line x1="0" y1="0" x2="0" y2="6" stroke="var(--isolated)" strokeWidth="2" strokeOpacity={0.55} />
            </pattern>
          </defs>
          <rect x={0} y={0} width={M.left - 8} height={height} fill="var(--card)" />
          <AxisTop
            top={M.top - 6}
            scale={x}
            numTicks={Math.max(2, Math.floor(width / 110))}
            tickFormat={(v) => fmtT(Number(v))}
            stroke="var(--border)"
            tickStroke="var(--border)"
            tickLabelProps={{ fill: "var(--muted-foreground)", fontSize: 10, fontFamily: "var(--font-mono)", textAnchor: "middle" }}
          />
          {children(x, width, `url(#${clip})`)}
        </svg>
      )}
      {tip.tooltipOpen && tip.tooltipData && (
        <TooltipWithBounds key={`${tip.tooltipLeft}-${tip.tooltipTop}`} left={tip.tooltipLeft} top={tip.tooltipTop} unstyled
          className="pointer-events-none absolute z-20 rounded-md bg-foreground px-2.5 py-1.5 font-mono text-[11px] leading-relaxed text-background shadow-lg">
          <div className="font-medium">{tip.tooltipData.title}</div>
          {tip.tooltipData.lines.map((l) => <div key={l} className="text-background/75">{l}</div>)}
        </TooltipWithBounds>
      )}
    </div>
  )
}

function useTip() { return useTooltip<Tip>() }
function show(tip: ReturnType<typeof useTip>, e: React.MouseEvent, data: Tip) {
  const r = (e.currentTarget as SVGElement).ownerSVGElement!.getBoundingClientRect()
  tip.showTooltip({ tooltipLeft: e.clientX - r.left, tooltipTop: e.clientY - r.top, tooltipData: data })
}

const ROLE_FILL = { follower: "var(--follower)", candidate: "var(--candidate)", leader: "var(--leader)" } as const

export function ClusterTimeline({ run, domain }: { run: RunResult; domain: [number, number] }) {
  const T = run.config.duration_ms + run.config.settle_ms
  const c = useMemo(() => deriveCluster(run.trace, run.config.nodes, T), [run, T])
  const LH = 30
  const H = M.top + c.lanes.length * LH + 8
  const tip = useTip()
  const label = (n: string) => <text x={14} dy="0.32em" fontSize={12} fontFamily="var(--font-mono)" fill="var(--muted-foreground)">{n}</text>

  return (
    <Frame height={H} domain={domain} tip={tip}>
      {(x, _w, clip) => (
        <>
          {c.lanes.map((lane, i) => {
            const y = M.top + i * LH
            return (
              <g key={lane.node} transform={`translate(0,${y})`}>
                <g transform={`translate(0,${LH / 2})`}>{label(lane.node)}</g>
                <g clipPath={clip}>
                  {lane.roles.map((s) => {
                    const x0 = x(s.t0), w = Math.max(1, x(s.t1) - x0)
                    return (
                      <g key={s.t0} onMouseMove={(e) => show(tip, e, { title: `${lane.node} · ${s.role}`, lines: [`term ${s.term}`, `${fmtT(s.t0)} → ${fmtT(s.t1)}`] })} onMouseLeave={tip.hideTooltip}>
                        <rect x={x0} y={7} width={w} height={LH - 14} fill={ROLE_FILL[s.role]} rx={1.5} />
                        {s.role === "leader" && w > 30 && (
                          <text x={x0 + 5} y={LH / 2} dy="0.34em" fontSize={10} fontWeight={500} fontFamily="var(--font-mono)" fill="white">T{s.term}</text>
                        )}
                      </g>
                    )
                  })}
                  {lane.isolated.map(([a, b]) => (
                    <rect key={`p${a}`} x={x(a)} y={3} width={Math.max(1, x(b) - x(a))} height={LH - 6} fill="url(#hatch)" pointerEvents="none" />
                  ))}
                  {lane.down.map(([a, b]) => (
                    <rect key={`d${a}`} x={x(a)} y={LH / 2 - 4} width={Math.max(2, x(b) - x(a))} height={8} rx={1} fill="var(--crash)"
                      onMouseMove={(e) => show(tip, e, { title: `${lane.node} crashed`, lines: [`${fmtT(a)} → ${b >= T ? "end" : fmtT(b)}`] })} onMouseLeave={tip.hideTooltip} />
                  ))}
                </g>
              </g>
            )
          })}
          <g clipPath={clip}>
            {c.violations.map((t) => <line key={t} x1={x(t)} x2={x(t)} y1={M.top - 4} y2={H} stroke="var(--bad)" strokeWidth={2} strokeDasharray="3 2" />)}
          </g>
        </>
      )}
    </Frame>
  )
}

export function HistoryLanes({ run, domain }: { run: RunResult; domain: [number, number] }) {
  const tip = useTip()
  const blamed = useMemo(() => blamedSet(run.linearizability), [run])
  const lanes = useMemo(() => {
    const clients = [...new Set(run.history.map((h) => h.client))].sort()
    const by = new Map<string, Op[]>()
    for (const h of run.history) { const k = `${h.key}·${h.client}`; by.set(k, [...(by.get(k) ?? []), h]) }
    return run.config.keys.flatMap((k) => clients.map((c) => ({ id: `${k}·${c}`, key: k, client: c, ops: by.get(`${k}·${c}`) ?? [] })))
  }, [run])
  const LH = 22
  const H = M.top + lanes.length * LH + 8

  return (
    <Frame height={H} domain={domain} tip={tip}>
      {(x, w, clip) => (
        <>
          {lanes.map((lane, i) => {
            const y = M.top + i * LH
            const firstOfKey = i === 0 || lanes[i - 1].key !== lane.key
            return (
              <g key={lane.id} transform={`translate(0,${y})`}>
                {firstOfKey && i > 0 && <line x1={0} x2={w} y1={0} y2={0} stroke="var(--border)" />}
                <text x={14} y={LH / 2} dy="0.32em" fontSize={11} fontFamily="var(--font-mono)" fill="var(--muted-foreground)">
                  <tspan fill="var(--foreground)" fontWeight={500}>{lane.key}</tspan> {lane.client}
                </text>
                <g clipPath={clip}>
                  {lane.ops.map((h) => {
                    const bad = blamed.has(`${h.proc}:${h.op_id}`)
                    const end = h.ret ?? h.invoke + run.config.client_timeout_ms
                    const x0 = x(h.invoke)
                    const fill = bad ? "var(--bad)" : h.status === "ok" ? "var(--ok)" : "var(--info)"
                    return (
                      <rect key={h.proc + h.op_id} x={x0} y={4} width={Math.max(2, x(end) - x0)} height={LH - 8} rx={1.5}
                        fill={fill} fillOpacity={bad ? 1 : h.status === "ok" ? 0.55 : 0.35}
                        stroke={bad ? "var(--foreground)" : "none"} strokeWidth={bad ? 1 : 0}
                        strokeDasharray={h.status === "ok" ? undefined : "2 2"}
                        onMouseMove={(e) => show(tip, e, {
                          title: `${h.proc}  ${h.f}(${h.key}${h.value !== null ? ", " + fmtVal(h.value) : ""})`,
                          lines: [`→ ${h.status === "ok" ? fmtVal(h.out) : "indeterminate"}`, `[${h.invoke}ms, ${h.ret ?? "∞"}ms]`, ...(bad ? ["blamed by checker"] : [])],
                        })}
                        onMouseLeave={tip.hideTooltip} />
                    )
                  })}
                </g>
              </g>
            )
          })}
        </>
      )}
    </Frame>
  )
}
