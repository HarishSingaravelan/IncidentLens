import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'

import { ConfidenceBar, Empty, ErrorNote, ServiceChip, StatusBadge } from '../components/ui'
import { api } from '../lib/api'
import { duration, seconds, timeAgo } from '../lib/format'
import type { IncidentSummary } from '../lib/types'

export function Incidents() {
  const { data, error, isLoading, isFetching } = useQuery({
    queryKey: ['incidents'],
    queryFn: () => api<IncidentSummary[]>('/incidents?limit=100'),
    refetchInterval: 5000, // new incidents appear within seconds of the first alert
  })

  return (
    <section>
      <div className="mb-4 flex items-end justify-between">
        <div>
          <h1 className="text-2xl font-semibold">Incidents</h1>
          <p className="text-sm text-slate-500 dark:text-neutral-400">
            Alerts grouped into incidents and analysed automatically.
          </p>
        </div>
        <span className="text-xs text-slate-400" aria-live="polite">
          {isFetching ? 'refreshing…' : 'live'}
        </span>
      </div>

      {error != null && <ErrorNote error={error} />}
      {isLoading && <p className="text-sm text-slate-500">Loading…</p>}
      {data && data.length === 0 && (
        <Empty title="No incidents yet">
          Break something to see one:{' '}
          <code className="rounded bg-slate-100 px-1 dark:bg-neutral-800">make chaos S=S1</code>
        </Empty>
      )}

      {data && data.length > 0 && (
        <div
          className={`overflow-x-auto rounded-lg border border-slate-200 bg-white transition-opacity dark:border-neutral-800 dark:bg-neutral-900 ${isFetching ? 'opacity-90' : ''}`}
        >
          <table className="w-full text-sm">
            <thead className="border-b border-slate-200 text-left text-xs uppercase tracking-wide text-slate-500 dark:border-neutral-800 dark:text-neutral-400">
              <tr>
                <th className="px-4 py-2 font-medium">Status</th>
                <th className="px-4 py-2 font-medium">Incident</th>
                <th className="px-4 py-2 font-medium">Most likely cause</th>
                <th className="px-4 py-2 font-medium">Started</th>
                <th className="px-4 py-2 text-right font-medium">Analysis</th>
              </tr>
            </thead>
            <tbody>
              {data.map((inc) => (
                <tr
                  key={inc.id}
                  className="border-b border-slate-100 last:border-0 hover:bg-slate-50 dark:border-neutral-800 dark:hover:bg-neutral-800/50"
                >
                  <td className="px-4 py-3 align-top">
                    <div className="flex flex-col items-start gap-1">
                      <StatusBadge status={inc.status} />
                      {inc.resolved_at && <StatusBadge status="resolved" />}
                    </div>
                  </td>
                  <td className="px-4 py-3 align-top">
                    <Link
                      to={`/incidents/${inc.id}`}
                      className="font-medium text-indigo-700 hover:underline dark:text-indigo-300"
                    >
                      {inc.title}
                    </Link>
                    <div className="mt-1 flex flex-wrap gap-1">
                      {inc.services.map((s) => (
                        <ServiceChip key={s} service={s} />
                      ))}
                      <span className="text-xs text-slate-500 dark:text-neutral-400">
                        {inc.alert_count} alert{inc.alert_count === 1 ? '' : 's'}
                      </span>
                    </div>
                  </td>
                  <td className="max-w-md px-4 py-3 align-top">
                    {inc.top_hypothesis ? (
                      <>
                        <div className="line-clamp-2 text-slate-700 dark:text-neutral-200">
                          {inc.top_hypothesis.cause}
                        </div>
                        <div className="mt-1 flex items-center gap-3">
                          {inc.top_hypothesis.label && (
                            <code className="text-xs text-slate-500 dark:text-neutral-400">
                              {inc.top_hypothesis.label}
                            </code>
                          )}
                          <ConfidenceBar value={inc.top_hypothesis.confidence} />
                        </div>
                        {inc.root_cause && (
                          <div className="mt-1 text-xs text-emerald-700 dark:text-emerald-400">
                            ✓ confirmed: {inc.root_cause}
                          </div>
                        )}
                      </>
                    ) : (
                      <span className="text-slate-400">
                        {inc.status === 'analyzing' ? 'analysing…' : '–'}
                      </span>
                    )}
                  </td>
                  <td className="whitespace-nowrap px-4 py-3 align-top text-slate-600 dark:text-neutral-300">
                    {timeAgo(inc.started_at)}
                    <div className="text-xs text-slate-400">
                      {inc.resolved_at
                        ? `lasted ${duration(inc.started_at, inc.resolved_at)}`
                        : `ongoing ${duration(inc.started_at, null)}`}
                    </div>
                  </td>
                  <td className="whitespace-nowrap px-4 py-3 text-right align-top tabular-nums text-slate-600 dark:text-neutral-300">
                    {seconds(inc.latency_ms)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
