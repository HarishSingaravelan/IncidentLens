import { useQuery } from '@tanstack/react-query'

import { Card, Empty, ErrorNote } from '../components/ui'
import { api } from '../lib/api'
import type { EvalRun } from '../lib/types'

/** Headline metrics, in the order they are reported in the README. */
const HEADLINE: { key: string; label: string; pct?: boolean }[] = [
  { key: 'top3_accuracy', label: 'Root cause in top 3', pct: true },
  { key: 'top1_accuracy', label: 'Top-1', pct: true },
  { key: 'recall_at_5', label: 'Recall@5', pct: true },
  { key: 'mrr', label: 'MRR' },
  { key: 'faithfulness', label: 'Faithfulness', pct: true },
  { key: 'citation_validity', label: 'Citation validity', pct: true },
  { key: 'latency_p95_ms', label: 'p95 latency (ms)' },
]

function fmt(v: unknown, pct?: boolean): string {
  if (typeof v !== 'number') return '–'
  return pct ? `${(v * 100).toFixed(1)}%` : v >= 100 ? v.toFixed(0) : v.toFixed(3)
}

export function Evals() {
  const runs = useQuery({ queryKey: ['evals'], queryFn: () => api<EvalRun[]>('/evals') })

  return (
    <section className="space-y-4">
      <div>
        <h1 className="text-2xl font-semibold">Evals</h1>
        <p className="text-sm text-slate-500 dark:text-neutral-400">
          Every retrieval and prompt change is scored against replayed incidents with known root
          causes.
        </p>
      </div>
      {runs.error != null && <ErrorNote error={runs.error} />}
      {runs.data && runs.data.length === 0 && (
        <Empty title="No eval runs yet">
          The evaluation harness arrives in Phase 7:{' '}
          <code className="rounded bg-slate-100 px-1 dark:bg-neutral-800">make eval</code>
        </Empty>
      )}
      {runs.data && runs.data.length > 0 && (
        <Card>
          <div className="overflow-x-auto">
            <table className="w-full text-sm tabular-nums">
              <thead className="text-left text-xs text-slate-500">
                <tr>
                  <th className="py-1 pr-3 font-medium">Run</th>
                  <th className="py-1 pr-3 font-medium">Commit</th>
                  {HEADLINE.map((h) => (
                    <th key={h.key} className="py-1 pr-3 text-right font-medium">
                      {h.label}
                    </th>
                  ))}
                  <th className="py-1 text-right font-medium">When</th>
                </tr>
              </thead>
              <tbody>
                {runs.data.map((r) => (
                  <tr key={r.id} className="border-t border-slate-100 dark:border-neutral-800">
                    <td className="py-1.5 pr-3 font-medium">{r.name}</td>
                    <td className="py-1.5 pr-3 font-mono text-xs text-slate-500">
                      {r.git_sha?.slice(0, 7) ?? '–'}
                    </td>
                    {HEADLINE.map((h) => (
                      <td key={h.key} className="py-1.5 pr-3 text-right">
                        {fmt(r.metrics[h.key], h.pct)}
                      </td>
                    ))}
                    <td className="py-1.5 text-right text-slate-500">
                      {new Date(r.created_at).toLocaleString()}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </section>
  )
}
