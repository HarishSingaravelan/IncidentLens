import { useEffect, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent, PointerEvent } from 'react'

import { clock, clockShort } from '../lib/format'
import type { Timeline } from '../lib/types'
import { serviceColor } from '../lib/colors'

const H = 240
const M = { top: 30, right: 92, bottom: 44, left: 44 }
const SEVERITY_COLOR: Record<string, string> = {
  critical: 'var(--status-critical)',
  warning: 'var(--status-warning)',
}

/** Round tick step (1, 2 or 5 x 10^n) giving ~4-6 ticks, and the axis max it implies. */
function niceScale(max: number): { step: number; top: number } {
  const target = Math.max(max, 1) / 5
  const exp = Math.pow(10, Math.floor(Math.log10(target)))
  const f = target / exp
  const step = (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * exp
  return { step, top: Math.max(step, Math.ceil(Math.max(max, 1) / step) * step) }
}

type Hover =
  | { kind: 'x'; index: number }
  | { kind: 'deploy'; index: number }
  | { kind: 'alert'; index: number }
  | null

/**
 * Errors/s per service across the incident, with deploy (◆) and alert (▲) markers.
 * One y-axis; direct labels at line ends + legend (identity never by colour alone);
 * crosshair tooltip lists every service at the hovered time; table view for exact values.
 */
export function TimelineChart({ data, incidentStart }: { data: Timeline; incidentStart: string }) {
  const wrapRef = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(720)
  const [hover, setHover] = useState<Hover>(null)
  const [showTable, setShowTable] = useState(false)

  useEffect(() => {
    const el = wrapRef.current
    if (!el) return
    const ro = new ResizeObserver(([e]) => setWidth(Math.max(320, e.contentRect.width)))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const t0 = new Date(data.start).getTime() / 1000
  const t1 = new Date(data.end).getTime() / 1000
  const plotW = width - M.left - M.right
  const plotH = H - M.top - M.bottom
  const x = (t: number) => M.left + ((t - t0) / (t1 - t0)) * plotW
  const scale = niceScale(Math.max(0, ...data.series.flatMap((s) => s.points.map((p) => p[1]))))
  const yMax = scale.top
  const y = (v: number) => M.top + plotH - (v / yMax) * plotH

  // shared time axis: union of sample timestamps (Prometheus aligns them to the step)
  const times = useMemo(
    () => [...new Set(data.series.flatMap((s) => s.points.map((p) => p[0])))].sort((a, b) => a - b),
    [data.series],
  )
  const valueAt = (svc: string, t: number) =>
    data.series.find((s) => s.service === svc)?.points.find((p) => p[0] === t)?.[1]

  // direct labels at the last point, nudged apart so they never overlap
  const labels = useMemo(() => {
    const raw = data.series
      .filter((s) => s.points.length)
      .map((s) => ({ service: s.service, y: y(s.points[s.points.length - 1][1]) }))
      .sort((a, b) => a.y - b.y)
    // two passes: push down to keep 14px apart, then pull back up from the plot bottom,
    // so labels never overlap and never leave the plot area (e.g. several series ending at 0)
    const GAP = 14
    const bottom = M.top + plotH
    for (let i = 1; i < raw.length; i++) raw[i].y = Math.max(raw[i].y, raw[i - 1].y + GAP)
    if (raw.length) raw[raw.length - 1].y = Math.min(raw[raw.length - 1].y, bottom)
    for (let i = raw.length - 2; i >= 0; i--) raw[i].y = Math.min(raw[i].y, raw[i + 1].y - GAP)
    return raw
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data.series, yMax, width])

  const yTicks = Array.from({ length: Math.round(yMax / scale.step) + 1 }, (_, i) => i * scale.step)
  const xTicks = Array.from({ length: 6 }, (_, i) => t0 + ((t1 - t0) * i) / 5)
  const startT = new Date(incidentStart).getTime() / 1000

  function onMove(e: PointerEvent<SVGRectElement>) {
    if (!times.length) return
    const rect = e.currentTarget.getBoundingClientRect()
    const t = t0 + ((e.clientX - rect.left) / rect.width) * (t1 - t0)
    let best = 0
    for (let i = 1; i < times.length; i++)
      if (Math.abs(times[i] - t) < Math.abs(times[best] - t)) best = i
    setHover({ kind: 'x', index: best })
  }

  function onKey(e: KeyboardEvent<SVGSVGElement>) {
    if (!times.length) return
    const cur = hover?.kind === 'x' ? hover.index : times.length - 1
    if (e.key === 'ArrowLeft') setHover({ kind: 'x', index: Math.max(0, cur - 1) })
    else if (e.key === 'ArrowRight')
      setHover({ kind: 'x', index: Math.min(times.length - 1, cur + 1) })
    else if (e.key === 'Escape') setHover(null)
    else return
    e.preventDefault()
  }

  const fmt = (v: number | undefined) =>
    v === undefined ? '–' : v < 10 ? v.toFixed(2) : v.toFixed(1)

  // tooltip content + anchor
  let tip: { x: number; y: number; body: React.ReactNode } | null = null
  if (hover?.kind === 'x') {
    const t = times[hover.index]
    tip = {
      x: x(t),
      y: M.top,
      body: (
        <>
          <div className="mb-1 text-[11px] text-[var(--ink-muted)]">{clock(t)}</div>
          {data.series.map((s) => (
            <div key={s.service} className="flex items-center gap-2 text-xs">
              <span className="h-0.5 w-3 rounded" style={{ background: serviceColor(s.service) }} />
              <span className="font-semibold tabular-nums text-[var(--ink-1)]">
                {fmt(valueAt(s.service, t))}
              </span>
              <span className="text-[var(--ink-2)]">{s.service}</span>
            </div>
          ))}
        </>
      ),
    }
  } else if (hover?.kind === 'deploy') {
    const d = data.deploys[hover.index]
    tip = {
      x: x(new Date(d.deployed_at).getTime() / 1000),
      y: M.top,
      body: (
        <div className="max-w-64 text-xs">
          <div className="font-semibold text-[var(--ink-1)]">Deploy · {d.service}</div>
          <div className="text-[var(--ink-2)]">{d.message}</div>
          <div className="mt-1 text-[11px] text-[var(--ink-muted)]">
            {clock(d.deployed_at)} · {d.git_sha.slice(0, 7)} · {d.author}
          </div>
        </div>
      ),
    }
  } else if (hover?.kind === 'alert') {
    const a = data.alerts[hover.index]
    tip = {
      x: x(new Date(a.starts_at).getTime() / 1000),
      y: H - M.bottom,
      body: (
        <div className="max-w-64 text-xs">
          <div className="font-semibold text-[var(--ink-1)]">
            {a.alertname} · {a.service}
          </div>
          <div className="text-[var(--ink-2)]">{a.summary}</div>
          <div className="mt-1 text-[11px] text-[var(--ink-muted)]">
            {a.severity} · {clock(a.starts_at)}
          </div>
        </div>
      ),
    }
  }

  return (
    <div>
      {/* legend: always present for ≥2 series; marker shapes explained */}
      <div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-[var(--ink-2)]">
        {data.series.map((s) => (
          <span key={s.service} className="inline-flex items-center gap-1.5">
            <span className="h-0.5 w-4 rounded" style={{ background: serviceColor(s.service) }} />
            {s.service}
          </span>
        ))}
        <span className="inline-flex items-center gap-1">◆ deploy</span>
        <span className="inline-flex items-center gap-1">▲ alert</span>
        <span className="inline-flex items-center gap-1">┆ incident start</span>
        <button
          type="button"
          onClick={() => setShowTable((v) => !v)}
          className="ml-auto rounded px-2 py-0.5 text-xs text-indigo-600 hover:bg-indigo-50 dark:text-indigo-400 dark:hover:bg-neutral-800"
        >
          {showTable ? 'Show chart' : 'Show table'}
        </button>
      </div>

      {data.error && (
        <p className="mb-2 text-xs text-[var(--ink-muted)]">{data.error}: markers only</p>
      )}

      <div ref={wrapRef} className={`relative ${showTable ? 'hidden' : ''}`}>
        <svg
          width={width}
          height={H}
          role="img"
          aria-label={`${data.metric} per service over the incident window`}
          tabIndex={0}
          onKeyDown={onKey}
          onBlur={() => setHover(null)}
          className="rounded-md bg-[var(--surface-chart)] outline-none focus-visible:ring-2 focus-visible:ring-indigo-400"
        >
          {/* recessive grid + y axis labels */}
          {yTicks.map((v) => (
            <g key={v}>
              <line
                x1={M.left}
                x2={M.left + plotW}
                y1={y(v)}
                y2={y(v)}
                stroke="var(--grid)"
                strokeWidth={1}
              />
              <text
                x={M.left - 6}
                y={y(v)}
                dy="0.32em"
                textAnchor="end"
                fontSize={10}
                fill="var(--ink-muted)"
                className="tabular-nums"
              >
                {Number(v.toFixed(2))}
              </text>
            </g>
          ))}
          <text x={M.left} y={14} fontSize={10} fill="var(--ink-muted)">
            {data.metric}
          </text>
          <line
            x1={M.left}
            x2={M.left + plotW}
            y1={M.top + plotH}
            y2={M.top + plotH}
            stroke="var(--axis)"
          />
          {xTicks.map((t, i) => (
            <text
              key={t}
              x={x(t)}
              y={H - 6}
              // end ticks anchor inward so they never spill into the label column or off-canvas
              textAnchor={i === 0 ? 'start' : i === xTicks.length - 1 ? 'end' : 'middle'}
              fontSize={10}
              fill="var(--ink-muted)"
              className="tabular-nums"
            >
              {clockShort(t)}
            </text>
          ))}

          {/* incident start */}
          {startT >= t0 && startT <= t1 && (
            <g>
              <line
                x1={x(startT)}
                x2={x(startT)}
                y1={M.top}
                y2={M.top + plotH}
                stroke="var(--ink-muted)"
                strokeDasharray="2 3"
              />
              <text x={x(startT) + 4} y={M.top + 10} fontSize={10} fill="var(--ink-muted)">
                incident start
              </text>
            </g>
          )}

          {/* series lines, 2px */}
          {data.series.map((s) => (
            <polyline
              key={s.service}
              fill="none"
              stroke={serviceColor(s.service)}
              strokeWidth={2}
              strokeLinejoin="round"
              strokeLinecap="round"
              points={s.points.map(([t, v]) => `${x(t)},${y(v)}`).join(' ')}
            />
          ))}

          {/* direct labels (text in ink, colour carried by a short key stroke) */}
          {labels.map((l) => (
            <g key={l.service}>
              <line
                x1={M.left + plotW + 6}
                x2={M.left + plotW + 14}
                y1={l.y}
                y2={l.y}
                stroke={serviceColor(l.service)}
                strokeWidth={2}
              />
              <text x={M.left + plotW + 18} y={l.y} dy="0.32em" fontSize={11} fill="var(--ink-2)">
                {l.service}
              </text>
            </g>
          ))}

          {/* crosshair */}
          {hover?.kind === 'x' && (
            <g pointerEvents="none">
              <line
                x1={x(times[hover.index])}
                x2={x(times[hover.index])}
                y1={M.top}
                y2={M.top + plotH}
                stroke="var(--ink-muted)"
              />
              {data.series.map((s) => {
                const v = valueAt(s.service, times[hover.index])
                return v === undefined ? null : (
                  <circle
                    key={s.service}
                    cx={x(times[hover.index])}
                    cy={y(v)}
                    r={4}
                    fill={serviceColor(s.service)}
                    stroke="var(--surface-chart)"
                    strokeWidth={2}
                  />
                )
              })}
            </g>
          )}

          {/* crosshair hit area (whole plot) */}
          <rect
            x={M.left}
            y={M.top}
            width={plotW}
            height={plotH}
            fill="transparent"
            onPointerMove={onMove}
            onPointerLeave={() => setHover(null)}
          />

          {/* deploy markers: dashed rule + diamond, own hit target (24px) */}
          {data.deploys.map((d, i) => {
            const dx = x(new Date(d.deployed_at).getTime() / 1000)
            if (dx < M.left || dx > M.left + plotW) return null
            return (
              <g
                key={d.git_sha + i}
                onPointerEnter={() => setHover({ kind: 'deploy', index: i })}
                onPointerLeave={() => setHover(null)}
              >
                <line
                  x1={dx}
                  x2={dx}
                  y1={M.top - 4}
                  y2={M.top + plotH}
                  stroke="var(--ink-2)"
                  strokeDasharray="4 3"
                  strokeWidth={1}
                />
                <path
                  d={`M${dx} ${M.top - 12} l5 5 l-5 5 l-5 -5 z`}
                  fill="var(--ink-2)"
                  stroke="var(--surface-chart)"
                  strokeWidth={2}
                />
                <rect
                  x={dx - 12}
                  y={M.top - 18}
                  width={24}
                  height={plotH + 18}
                  fill="transparent"
                />
              </g>
            )
          })}

          {/* alert markers in a band under the axis */}
          {data.alerts.map((a, i) => {
            const ax = x(new Date(a.starts_at).getTime() / 1000)
            if (ax < M.left || ax > M.left + plotW) return null
            const ay = M.top + plotH + 12
            return (
              <g
                key={a.alertname + a.service + i}
                onPointerEnter={() => setHover({ kind: 'alert', index: i })}
                onPointerLeave={() => setHover(null)}
              >
                <path
                  d={`M${ax} ${ay - 5} l5 9 h-10 z`}
                  fill={SEVERITY_COLOR[a.severity ?? ''] ?? 'var(--ink-muted)'}
                  stroke="var(--surface-chart)"
                  strokeWidth={1.5}
                />
                <rect x={ax - 12} y={ay - 12} width={24} height={24} fill="transparent" />
              </g>
            )
          })}
        </svg>

        {tip && (
          <div
            className="pointer-events-none absolute z-10 rounded-md border border-slate-200 bg-white px-2.5 py-2 shadow-lg dark:border-neutral-700 dark:bg-neutral-900"
            style={{
              left: Math.min(Math.max(tip.x + 12, 0), width - 200),
              top: tip.y,
            }}
          >
            {tip.body}
          </div>
        )}
      </div>

      {showTable && (
        <div className="max-h-72 overflow-auto rounded-md border border-slate-200 dark:border-neutral-800">
          <table className="w-full text-xs tabular-nums">
            <caption className="sr-only">{data.metric} per service</caption>
            <thead className="sticky top-0 bg-slate-50 text-left text-slate-600 dark:bg-neutral-900 dark:text-neutral-300">
              <tr>
                <th className="px-2 py-1 font-medium">time</th>
                {data.series.map((s) => (
                  <th key={s.service} className="px-2 py-1 text-right font-medium">
                    {s.service}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {times.map((t) => (
                <tr key={t} className="border-t border-slate-100 dark:border-neutral-800">
                  <td className="px-2 py-1">{clock(t)}</td>
                  {data.series.map((s) => (
                    <td key={s.service} className="px-2 py-1 text-right">
                      {fmt(valueAt(s.service, t))}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
