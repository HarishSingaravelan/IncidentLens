import { useQuery } from '@tanstack/react-query'

import { apiGet, type Readiness } from '../lib/api'

/** Polls /api/readyz and shows whether the backend and its dependencies are reachable. */
export function SystemStatus() {
  const { data, isError } = useQuery({
    queryKey: ['readyz'],
    queryFn: () => apiGet<Readiness>('/readyz'),
    refetchInterval: 10_000,
  })

  const ready = data?.status === 'ready' && !isError
  const label = isError ? 'API unreachable' : ready ? 'All systems ready' : 'Degraded'
  const failing = data ? Object.entries(data.checks).filter(([, ok]) => !ok) : []

  return (
    <div className="flex items-center gap-2 text-sm" title={failing.map(([k]) => k).join(', ')}>
      <span
        className={`h-2.5 w-2.5 rounded-full ${ready ? 'bg-emerald-500' : 'bg-rose-500'}`}
        aria-hidden
      />
      <span className="text-slate-600">{label}</span>
      {failing.length > 0 && (
        <span className="text-rose-600">({failing.map(([k]) => k).join(', ')} down)</span>
      )}
    </div>
  )
}
