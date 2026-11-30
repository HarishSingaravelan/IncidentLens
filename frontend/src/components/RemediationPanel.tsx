import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import { api, authHeaders } from '../lib/api'
import { useRemediations } from '../lib/remediations'
import type { Remediation, RemediationStatus } from '../lib/types'
import { Button, Card, ErrorNote } from './ui'

const STEPS = [
  'Diagnosis approved',
  'Fix proposed',
  'Compiled & checked',
  'Your approval',
  'Patch ready',
]

function stepOf(s: RemediationStatus): number {
  switch (s) {
    case 'generating':
      return 1
    case 'validating':
      return 2
    case 'awaiting_approval':
    case 'processing':
      return 3
    case 'approved':
      return 5
    default:
      return 0
  }
}

const RISK = {
  low: 'bg-emerald-50 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300',
  medium: 'bg-amber-50 text-amber-800 dark:bg-amber-950 dark:text-amber-300',
  high: 'bg-red-50 text-red-800 dark:bg-red-950 dark:text-red-300',
}

export function RemediationPanel({ incidentId, canAct }: { incidentId: string; canAct: boolean }) {
  const list = useRemediations(incidentId)
  const r = list.data?.[0]
  if (list.error) return <ErrorNote error={list.error} />
  if (!r) return null
  const step = stepOf(r.status)
  return (
    <Card
      title="Proposed fix"
      actions={
        r.service && (
          <span className="text-xs text-slate-500">
            {r.service} · requested by {r.requested_by}
            {(list.data?.length ?? 0) > 1 &&
              ` · ${list.data!.length} fix requests for this incident`}
          </span>
        )
      }
    >
      <ol className="mb-4 flex flex-wrap gap-x-4 gap-y-1 text-xs" aria-label="Remediation progress">
        {STEPS.map((label, i) => {
          const done = i < step || r.status === 'approved'
          const current = i === step && r.status !== 'approved'
          return (
            <li
              key={label}
              className={
                done
                  ? 'font-medium text-emerald-700 dark:text-emerald-400'
                  : current
                    ? 'font-semibold text-indigo-700 dark:text-indigo-300'
                    : 'text-slate-400'
              }
              aria-current={current ? 'step' : undefined}
            >
              {done ? '✓' : `${i + 1}.`} {label}
            </li>
          )
        })}
      </ol>

      {(r.status === 'generating' || r.status === 'validating' || r.status === 'processing') && (
        <p className="text-sm text-slate-600 dark:text-neutral-300" aria-live="polite">
          {r.status === 'generating' &&
            `Writing a fix${r.attempts > 1 ? ` (attempt ${r.attempts}, fixing failed checks)` : ''}${
              r.revisions ? ` with your requested changes` : ''
            }…`}
          {r.status === 'validating' && 'Applying the patch to a sandbox copy and compiling it…'}
          {r.status === 'processing' && 'Recording your decision…'}
        </p>
      )}

      {r.status === 'failed' && (
        <div className="space-y-2 text-sm">
          <p className="text-red-700 dark:text-red-400">
            Couldn't produce a patch that passes the checks: {r.error}
          </p>
          <p className="text-slate-500">
            Use “Approve & propose fix” on a hypothesis to try again.
          </p>
        </div>
      )}

      {r.proposal &&
        ['awaiting_approval', 'approved', 'rejected', 'processing'].includes(r.status) && (
          <Proposal r={r} />
        )}

      {r.status === 'awaiting_approval' && canAct && <Decision r={r} incidentId={incidentId} />}
      {r.status === 'awaiting_approval' && !canAct && (
        <p className="mt-3 text-sm text-slate-500">Waiting for a responder to approve.</p>
      )}

      {r.status === 'approved' && <Approved r={r} />}
      {r.status === 'rejected' && (
        <p className="mt-3 text-sm text-slate-600 dark:text-neutral-300">
          Rejected by {r.decisions.at(-1)?.user}
          {r.decisions.at(-1)?.comment ? `: “${r.decisions.at(-1)?.comment}”` : ''}. Nothing was
          changed.
        </p>
      )}
    </Card>
  )
}

function Proposal({ r }: { r: Remediation }) {
  const p = r.proposal ?? {}
  return (
    <div className="space-y-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <p className="font-medium text-slate-900 dark:text-neutral-100">{p.summary}</p>
        {p.risk && (
          <span className={`rounded px-1.5 py-0.5 text-xs font-medium ${RISK[p.risk]}`}>
            {p.risk} risk
          </span>
        )}
        {r.revisions > 0 && <span className="text-xs text-slate-500">revision {r.revisions}</span>}
      </div>
      {p.explanation && <p className="text-slate-600 dark:text-neutral-300">{p.explanation}</p>}

      <ul className="space-y-0.5" aria-label="Checks">
        {r.checks.map((c) => (
          <li
            key={c.name}
            className={
              c.ok
                ? 'text-emerald-700 dark:text-emerald-400'
                : c.warning
                  ? 'text-amber-700 dark:text-amber-400'
                  : 'text-red-700 dark:text-red-400'
            }
          >
            {c.ok ? '✓' : c.warning ? '⚠' : '✗'} {c.name}
            {c.detail && <span className="text-slate-500"> ({c.detail})</span>}
          </li>
        ))}
      </ul>

      {r.diff && <DiffView diff={r.diff} />}

      <dl className="grid gap-x-3 gap-y-1 sm:grid-cols-[auto_1fr]">
        {p.rollback && (
          <>
            <dt className="text-xs font-medium text-slate-500">Rollback</dt>
            <dd>{p.rollback}</dd>
          </>
        )}
        {p.tests && p.tests.length > 0 && (
          <>
            <dt className="text-xs font-medium text-slate-500">Verify by</dt>
            <dd>
              <ul className="list-disc pl-5">
                {p.tests.map((t, i) => (
                  <li key={i}>{t}</li>
                ))}
              </ul>
            </dd>
          </>
        )}
      </dl>
    </div>
  )
}

function DiffView({ diff }: { diff: string }) {
  return (
    <pre
      className="max-h-96 overflow-auto rounded-md border border-slate-200 bg-slate-50 py-2 text-xs leading-5 dark:border-neutral-800 dark:bg-neutral-950"
      aria-label="Patch diff"
    >
      {diff.split('\n').map((line, i) => {
        const cls =
          line.startsWith('+++') || line.startsWith('---')
            ? 'font-semibold text-slate-600 dark:text-neutral-400'
            : line.startsWith('+')
              ? 'bg-emerald-50 text-emerald-900 dark:bg-emerald-950/60 dark:text-emerald-200'
              : line.startsWith('-')
                ? 'bg-red-50 text-red-900 dark:bg-red-950/60 dark:text-red-200'
                : line.startsWith('@@')
                  ? 'text-indigo-700 dark:text-indigo-300'
                  : 'text-slate-700 dark:text-neutral-300'
        return (
          <div key={i} className={`px-3 ${cls}`}>
            {line || ' '}
          </div>
        )
      })}
    </pre>
  )
}

function Decision({ r, incidentId }: { r: Remediation; incidentId: string }) {
  const qc = useQueryClient()
  const [mode, setMode] = useState<'idle' | 'revise' | 'reject'>('idle')
  const [comment, setComment] = useState('')
  const decide = useMutation({
    mutationFn: (action: 'approve' | 'revise' | 'reject') =>
      api<Remediation>(`/remediations/${r.id}/decision`, {
        method: 'POST',
        json: { action, comment: comment.trim() || null },
      }),
    onSuccess: () => {
      setMode('idle')
      setComment('')
      return qc.invalidateQueries({ queryKey: ['remediations', incidentId] })
    },
  })
  return (
    <div className="mt-4 space-y-2 border-t border-slate-200 pt-3 dark:border-neutral-800">
      <p className="text-xs text-slate-500">
        Approving publishes this patch for your normal review and deploy process. Nothing is
        deployed automatically.
      </p>
      {mode === 'idle' ? (
        <div className="flex flex-wrap gap-2">
          <Button
            variant="primary"
            onClick={() => decide.mutate('approve')}
            disabled={decide.isPending}
          >
            ✓ Approve patch
          </Button>
          <Button onClick={() => setMode('revise')} disabled={decide.isPending}>
            Request changes
          </Button>
          <Button variant="ghost" onClick={() => setMode('reject')} disabled={decide.isPending}>
            Reject
          </Button>
        </div>
      ) : (
        <form
          className="space-y-2"
          onSubmit={(e) => {
            e.preventDefault()
            decide.mutate(mode)
          }}
        >
          <textarea
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            rows={2}
            required={mode === 'revise'}
            placeholder={
              mode === 'revise'
                ? 'What should change? e.g. “Don’t raise the pool size, add a timeout instead”'
                : 'Optional: why is it rejected?'
            }
            aria-label={mode === 'revise' ? 'Requested changes' : 'Rejection reason'}
            className="w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm dark:border-neutral-700 dark:bg-neutral-900"
          />
          <div className="flex gap-2">
            <Button variant="primary" type="submit" disabled={decide.isPending}>
              {mode === 'revise' ? 'Send back for changes' : 'Reject patch'}
            </Button>
            <Button variant="ghost" type="button" onClick={() => setMode('idle')}>
              Cancel
            </Button>
          </div>
        </form>
      )}
      {decide.error && <ErrorNote error={decide.error} />}
    </div>
  )
}

function Approved({ r }: { r: Remediation }) {
  const [error, setError] = useState<unknown>(null)
  const approval = r.decisions.filter((d) => d.action === 'approve').at(-1)
  async function download() {
    try {
      const res = await fetch(`/api/remediations/${r.id}/patch`, { headers: authHeaders() })
      if (!res.ok) throw new Error(`${res.status} ${res.statusText}`)
      const url = URL.createObjectURL(await res.blob())
      const a = Object.assign(document.createElement('a'), {
        href: url,
        download: `fix-${r.id.slice(0, 8)}.patch`,
      })
      a.click()
      URL.revokeObjectURL(url)
    } catch (e) {
      setError(e)
    }
  }
  return (
    <div className="mt-4 space-y-2 border-t border-slate-200 pt-3 text-sm dark:border-neutral-800">
      <p className="font-medium text-emerald-700 dark:text-emerald-400">
        ✓ Approved by {approval?.user}. The patch is ready.
      </p>
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="primary" onClick={() => void download()}>
          Download .patch
        </Button>
        <code className="text-xs text-slate-500">git apply fix-{r.id.slice(0, 8)}.patch</code>
      </div>
      <p className="text-xs text-slate-500">
        Open a pull request with it so CI and code review run as usual. IncidentLens never deploys
        changes itself.
      </p>
      {error != null && <ErrorNote error={error} />}
    </div>
  )
}
