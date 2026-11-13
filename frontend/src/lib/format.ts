export function timeAgo(iso: string, now = Date.now()): string {
  const s = Math.round((now - new Date(iso).getTime()) / 1000)
  if (s < 60) return `${s}s ago`
  if (s < 3600) return `${Math.floor(s / 60)}m ago`
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`
  return `${Math.floor(s / 86400)}d ago`
}

export function duration(fromIso: string, toIso: string | null, now = Date.now()): string {
  const ms = (toIso ? new Date(toIso).getTime() : now) - new Date(fromIso).getTime()
  const m = Math.floor(ms / 60000)
  if (m < 1) return `${Math.max(0, Math.round(ms / 1000))}s`
  if (m < 60) return `${m}m`
  return `${Math.floor(m / 60)}h ${m % 60}m`
}

const asDate = (v: string | number) => (typeof v === 'number' ? new Date(v * 1000) : new Date(v))

/** 24-hour local time everywhere (axis, tooltips, feeds), so "03:15" is never ambiguous. */
export function clock(v: string | number): string {
  return asDate(v).toLocaleTimeString([], {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  })
}

export function clockShort(v: string | number): string {
  return asDate(v).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false })
}

export function seconds(ms: number | null | undefined): string {
  return ms == null ? '–' : `${(ms / 1000).toFixed(1)}s`
}

export function pct(x: number): string {
  return `${Math.round(x * 100)}%`
}
