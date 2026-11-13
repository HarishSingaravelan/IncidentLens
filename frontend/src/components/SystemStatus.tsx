import { useQuery } from '@tanstack/react-query'

type Readiness = { status: 'ready' | 'not_ready'; checks: Record<string, boolean> }

/** Polls /api/readyz (public, 503 when degraded) and shows dependency health. */
export function SystemStatus() {
  const { data, isError } = useQuery({
    queryKey: ['readyz'],
    queryFn: async () => (await (await fetch('/api/readyz')).json()) as Readiness,
    refetchInterval: 10_000,
  })
  const ready = data?.status === 'ready' && !isError
  const failing = data
    ? Object.entries(data.checks)
        .filter(([, ok]) => !ok)
        .map(([k]) => k)
    : []
  const label = isError
    ? 'API unreachable'
    : ready
      ? 'All systems ready'
      : `${failing.join(', ')} down`
  return (
    <span className="hidden items-center gap-2 text-xs text-slate-600 sm:flex dark:text-neutral-300">
      <span
        aria-hidden
        className="flex h-3.5 w-3.5 items-center justify-center rounded-full text-[9px] font-bold text-white"
        style={{ background: ready ? 'var(--status-good)' : 'var(--status-critical)' }}
      >
        {ready ? '✓' : '!'}
      </span>
      {label}
    </span>
  )
}
