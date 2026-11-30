import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useParams } from 'react-router-dom'

import { RemediationPanel } from '../components/RemediationPanel'
import { TimelineChart } from '../components/TimelineChart'
import {
  Button,
  Card,
  ConfidenceBar,
  ErrorNote,
  EvidenceTag,
  ServiceChip,
  StatusBadge,
} from '../components/ui'
import { kindLabel } from '../lib/evidence'
import { ACTIVE, useRemediations } from '../lib/remediations'
import { api } from '../lib/api'
import { useAuth } from '../lib/authContext'
import { clock, duration, pct, seconds } from '../lib/format'
import { useIncidentEvents } from '../lib/sse'
import type {
  AskResponse,
  Evidence,
  EvidenceKind,
  Hypothesis,
  IncidentDetail as Detail,
  Timeline,
} from '../lib/types'

const KINDS: EvidenceKind[] = ['alert', 'log', 'metric', 'deploy', 'knowledge']

export function IncidentDetail() {
  const { id = '' } = useParams()
  const qc = useQueryClient()
  const { can } = useAuth()
  const [focused, setFocused] = useState<string | null>(null)

  const detail = useQuery({
    queryKey: ['incident', id],
    queryFn: () => api<Detail>(`/incidents/${id}`),
    refetchInterval: (q) => (q.state.data?.status === 'analyzing' ? 3000 : false),
  })
  const timeline = useQuery({
    queryKey: ['timeline', id],
    queryFn: () => api<Timeline>(`/incidents/${id}/timeline`),
    refetchInterval: detail.data && !detail.data.resolved_at ? 15000 : false, // live while ongoing
  })

  const remediations = useRemediations(id)
  const fixBusy = ACTIVE.includes(remediations.data?.[0]?.status ?? 'approved')

  const analyzing = detail.data?.status === 'analyzing'
  const events = useIncidentEvents(id, analyzing)
  const lastEvent = events[events.length - 1]
  useEffect(() => {
    if (lastEvent?.stage === 'done') void qc.invalidateQueries({ queryKey: ['incident', id] })
  }, [lastEvent, id, qc])

  const reanalyze = useMutation({
    mutationFn: () => api(`/incidents/${id}/reanalyze`, { method: 'POST' }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['incident', id] }),
  })

  function focus(evidenceId: string) {
    setFocused(evidenceId)
    document
      .getElementById(`ev-${evidenceId}`)
      ?.scrollIntoView({ behavior: 'smooth', block: 'center' })
    window.setTimeout(() => setFocused((cur) => (cur === evidenceId ? null : cur)), 2500)
  }

  if (detail.error) return <ErrorNote error={detail.error} />
  if (!detail.data) return <p className="text-sm text-slate-500">Loading…</p>
  const inc = detail.data
  const meta = inc.analysis_meta

  return (
    <div className="space-y-4">
      <div>
        <Link
          to="/incidents"
          className="text-sm text-indigo-600 hover:underline dark:text-indigo-400"
        >
          ← Incidents
        </Link>
        <div className="mt-2 flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="text-2xl font-semibold">{inc.title}</h1>
            <div className="mt-2 flex flex-wrap items-center gap-2 text-sm text-slate-600 dark:text-neutral-300">
              <StatusBadge status={inc.status} />
              {inc.resolved_at && <StatusBadge status="resolved" />}
              {inc.services.map((s) => (
                <ServiceChip key={s} service={s} />
              ))}
              <span>
                started {clock(inc.started_at)} · {inc.resolved_at ? 'lasted' : 'ongoing'}{' '}
                {duration(inc.started_at, inc.resolved_at)} · {inc.alert_count} alerts
              </span>
            </div>
          </div>
          {can('responder') && (
            <Button onClick={() => reanalyze.mutate()} disabled={analyzing || reanalyze.isPending}>
              ↻ Re-analyse
            </Button>
          )}
        </div>
      </div>

      {analyzing && <ProgressFeed events={events} />}

      {inc.summary && (
        <Card>
          <p className="text-slate-800 dark:text-neutral-100">{inc.summary}</p>
          {inc.status === 'degraded' && (
            <p className="mt-2 text-sm text-amber-700 dark:text-amber-400">
              ! The LLM was unavailable. These are rule-based suspects; the evidence below is
              complete.
            </p>
          )}
          {meta.cache?.hit && (
            <p className="mt-2 text-xs text-slate-500">
              Reused analysis of a matching recent failure (similarity{' '}
              {meta.cache.similarity?.toFixed(3)}).
            </p>
          )}
        </Card>
      )}

      <Card title="Timeline">
        {timeline.data ? (
          <TimelineChart data={timeline.data} incidentStart={inc.started_at} />
        ) : timeline.error ? (
          <ErrorNote error={timeline.error} />
        ) : (
          <div className="h-60" />
        )}
      </Card>

      <div className="grid gap-4 lg:grid-cols-5">
        <div className="space-y-4 lg:col-span-3">
          <Card title={`Root-cause hypotheses (${inc.hypotheses.length})`}>
            {inc.hypotheses.length === 0 ? (
              <p className="text-sm text-slate-500">
                {analyzing ? 'Waiting for analysis…' : 'No hypotheses.'}
              </p>
            ) : (
              <ol className="space-y-3">
                {inc.hypotheses.map((h) => (
                  <HypothesisCard
                    key={h.id}
                    incidentId={id}
                    h={h}
                    confirmed={inc.root_cause !== null && inc.root_cause === h.label}
                    verdict={inc.feedback.filter((f) => f.hypothesis_id === h.id).at(-1)?.verdict}
                    onCite={focus}
                    canGiveFeedback={can('responder')}
                    fixBusy={fixBusy}
                  />
                ))}
              </ol>
            )}
          </Card>
          <RemediationPanel incidentId={id} canAct={can('responder')} />
          {can('responder') && <AskPanel incidentId={id} onCite={focus} />}
        </div>

        <div className="space-y-4 lg:col-span-2">
          <EvidencePanel evidence={inc.evidence} focused={focused} />
          <AnalysisDetails meta={meta} latencyMs={inc.latency_ms} />
        </div>
      </div>
    </div>
  )
}

function ProgressFeed({ events }: { events: { stage: string; message: string; ts: string }[] }) {
  return (
    <Card title="Analysis in progress">
      <ol className="space-y-1 text-sm" aria-live="polite">
        {events.length === 0 && (
          <li className="text-slate-500">Waiting for related alerts to arrive…</li>
        )}
        {events.map((e, i) => (
          <li key={i} className="flex gap-3">
            <span className="tabular-nums text-xs text-slate-400">{clock(e.ts)}</span>
            <span
              className={
                i === events.length - 1 ? 'font-medium' : 'text-slate-600 dark:text-neutral-300'
              }
            >
              {e.message}
            </span>
          </li>
        ))}
      </ol>
    </Card>
  )
}

function HypothesisCard(props: {
  incidentId: string
  h: Hypothesis
  confirmed: boolean
  verdict?: string
  onCite: (id: string) => void
  canGiveFeedback: boolean
  fixBusy: boolean
}) {
  const { incidentId, h, confirmed, verdict, onCite, canGiveFeedback, fixBusy } = props
  const qc = useQueryClient()
  const feedback = useMutation({
    mutationFn: (v: 'correct' | 'wrong') =>
      api(`/incidents/${incidentId}/feedback`, {
        method: 'POST',
        json: { verdict: v, hypothesis_id: h.id },
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['incident', incidentId] }),
  })
  // gate 1: confirming the diagnosis starts the fix workflow
  const proposeFix = useMutation({
    mutationFn: () =>
      api(`/incidents/${incidentId}/remediations`, {
        method: 'POST',
        json: { hypothesis_id: h.id },
      }),
    onSuccess: () =>
      Promise.all([
        qc.invalidateQueries({ queryKey: ['incident', incidentId] }),
        qc.invalidateQueries({ queryKey: ['remediations', incidentId] }),
      ]),
  })

  return (
    <li className="rounded-md border border-slate-200 p-3 dark:border-neutral-800">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="flex h-6 w-6 items-center justify-center rounded-full bg-slate-100 text-xs font-semibold dark:bg-neutral-800">
            {h.rank}
          </span>
          {h.label && (
            <code className="text-xs text-slate-500 dark:text-neutral-400">{h.label}</code>
          )}
          {confirmed && (
            <span className="text-xs font-medium text-emerald-700 dark:text-emerald-400">
              ✓ confirmed root cause
            </span>
          )}
        </div>
        <ConfidenceBar value={h.confidence} />
      </div>
      <p className="mt-2 font-medium text-slate-900 dark:text-neutral-100">{h.cause}</p>
      {h.reasoning && (
        <p className="mt-1 text-sm text-slate-600 dark:text-neutral-300">{h.reasoning}</p>
      )}

      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        <span className="text-xs text-slate-500">Evidence:</span>
        {h.evidence.length === 0 && (
          <span className="text-xs text-amber-700">none cited (confidence reduced)</span>
        )}
        {h.evidence.map((e) => (
          <EvidenceTag key={e.id} id={e.id} kind={e.kind} onClick={() => onCite(e.id)} />
        ))}
      </div>

      {h.next_steps.length > 0 && (
        <div className="mt-2">
          <p className="text-xs font-medium text-slate-500">Next steps</p>
          <ul className="mt-1 list-disc space-y-0.5 pl-5 text-sm text-slate-700 dark:text-neutral-200">
            {h.next_steps.map((s, i) => (
              <li key={i}>{s}</li>
            ))}
          </ul>
        </div>
      )}

      {canGiveFeedback && (
        <div className="mt-3 flex items-center gap-2">
          <Button
            variant="ghost"
            onClick={() => feedback.mutate('correct')}
            disabled={feedback.isPending}
            aria-pressed={verdict === 'correct'}
          >
            👍 This is the cause
          </Button>
          <Button
            variant="ghost"
            onClick={() => feedback.mutate('wrong')}
            disabled={feedback.isPending}
            aria-pressed={verdict === 'wrong'}
          >
            👎 Wrong
          </Button>
          <Button
            variant="secondary"
            onClick={() => proposeFix.mutate()}
            disabled={proposeFix.isPending || fixBusy}
            title={fixBusy ? 'A fix for this incident is already in progress' : undefined}
          >
            ✅ Approve & propose fix
          </Button>
          {verdict && <span className="text-xs text-slate-500">You marked: {verdict}</span>}
        </div>
      )}
      {proposeFix.error && <ErrorNote error={proposeFix.error} />}
    </li>
  )
}

function EvidencePanel({ evidence, focused }: { evidence: Evidence[]; focused: string | null }) {
  const [tab, setTab] = useState<EvidenceKind | 'all'>('all')
  // jumping to a citation shows it even if another tab is selected
  const shown = evidence.filter((e) => tab === 'all' || e.kind === tab || e.id === focused)
  return (
    <Card title={`Evidence (${evidence.length})`}>
      <div className="mb-3 flex flex-wrap gap-1" role="tablist">
        {(['all', ...KINDS] as const).map((k) => {
          const n = k === 'all' ? evidence.length : evidence.filter((e) => e.kind === k).length
          return (
            <button
              key={k}
              role="tab"
              aria-selected={tab === k}
              onClick={() => setTab(k)}
              className={`rounded px-2 py-1 text-xs ${tab === k ? 'bg-indigo-50 font-medium text-indigo-700 dark:bg-indigo-950 dark:text-indigo-300' : 'text-slate-600 hover:bg-slate-100 dark:text-neutral-300 dark:hover:bg-neutral-800'}`}
            >
              {k === 'all' ? 'All' : kindLabel(k)} {n}
            </button>
          )
        })}
      </div>
      <ul className="max-h-[36rem] space-y-2 overflow-y-auto pr-1">
        {shown.map((e) => (
          <li
            key={e.id}
            id={`ev-${e.id}`}
            className={`rounded-md border p-2 text-xs transition ${focused === e.id ? 'border-indigo-400 ring-2 ring-indigo-300' : 'border-slate-200 dark:border-neutral-800'}`}
          >
            <div className="mb-1 flex items-center gap-2">
              <EvidenceTag id={e.id} kind={e.kind} />
              {typeof e.meta.uri === 'string' && (
                <span className="truncate text-slate-400">{e.meta.uri}</span>
              )}
            </div>
            <p className="whitespace-pre-wrap break-words text-slate-700 dark:text-neutral-200">
              {e.text}
            </p>
          </li>
        ))}
      </ul>
    </Card>
  )
}

function AskPanel({ incidentId, onCite }: { incidentId: string; onCite: (id: string) => void }) {
  const [question, setQuestion] = useState('')
  const [turns, setTurns] = useState<{ q: string; a?: AskResponse; error?: unknown }[]>([])
  const ask = useMutation({
    mutationFn: (q: string) =>
      api<AskResponse>(`/incidents/${incidentId}/ask`, { method: 'POST', json: { question: q } }),
  })

  async function submit(e: FormEvent) {
    e.preventDefault()
    const q = question.trim()
    if (!q) return
    setQuestion('')
    setTurns((t) => [...t, { q }])
    try {
      const a = await ask.mutateAsync(q)
      setTurns((t) => t.map((x, i) => (i === t.length - 1 ? { ...x, a } : x)))
    } catch (error) {
      setTurns((t) => t.map((x, i) => (i === t.length - 1 ? { ...x, error } : x)))
    }
  }

  return (
    <Card title="Ask about this incident">
      <div className="space-y-3">
        {turns.map((t, i) => (
          <div key={i} className="space-y-1 text-sm">
            <p className="font-medium text-slate-800 dark:text-neutral-100">{t.q}</p>
            {t.a && (
              <div className="rounded-md bg-slate-50 p-2 dark:bg-neutral-800/60">
                <p className="whitespace-pre-wrap text-slate-700 dark:text-neutral-200">
                  {t.a.answer}
                </p>
                {t.a.citations.length > 0 && (
                  <div className="mt-1 flex flex-wrap gap-1">
                    {t.a.citations.map((c) => (
                      <EvidenceTag
                        key={c.id}
                        id={c.id}
                        kind={c.kind}
                        onClick={c.id.startsWith('Q') ? undefined : () => onCite(c.id)}
                      />
                    ))}
                  </div>
                )}
              </div>
            )}
            {t.error != null && <ErrorNote error={t.error} />}
            {!t.a && t.error == null && <p className="text-slate-400">Thinking…</p>}
          </div>
        ))}
        <form onSubmit={submit} className="flex gap-2">
          <input
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="e.g. What should I check first?"
            maxLength={1000}
            className="flex-1 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm dark:border-neutral-700 dark:bg-neutral-900"
          />
          <Button variant="primary" type="submit" disabled={ask.isPending || !question.trim()}>
            Ask
          </Button>
        </form>
      </div>
    </Card>
  )
}

function AnalysisDetails({
  meta,
  latencyMs,
}: {
  meta: Detail['analysis_meta']
  latencyMs: number | null
}) {
  const llm = meta.llm
  const rows: [string, string][] = [
    [
      'Model',
      llm?.provider ? `${llm.provider} · ${llm.model}` : meta.cache?.hit ? 'semantic cache' : '–',
    ],
    [
      'Tokens in / out',
      llm?.prompt_tokens != null ? `${llm.prompt_tokens} / ${llm.output_tokens}` : '–',
    ],
    ['Total latency', seconds(latencyMs)],
    [
      'Citation validity',
      meta.citations?.citation_validity != null ? pct(meta.citations.citation_validity) : '–',
    ],
    ['Primary service', meta.primary_service ?? '–'],
    ['Prompt', meta.prompt_version ?? '–'],
  ]
  return (
    <Card title="How this was analysed">
      <dl className="grid grid-cols-2 gap-x-3 gap-y-1 text-xs">
        {rows.map(([k, v]) => (
          <div key={k} className="contents">
            <dt className="text-slate-500">{k}</dt>
            <dd className="text-right tabular-nums text-slate-800 dark:text-neutral-100">{v}</dd>
          </div>
        ))}
      </dl>
      {meta.timings_ms && (
        <p className="mt-2 text-xs text-slate-500">
          Stages:{' '}
          {Object.entries(meta.timings_ms)
            .filter(([k]) => k !== 'total')
            .map(([k, v]) => `${k} ${Math.round(v)}ms`)
            .join(' · ')}
        </p>
      )}
      {meta.collector_errors && Object.keys(meta.collector_errors).length > 0 && (
        <p className="mt-2 text-xs text-amber-700 dark:text-amber-400">
          ! Unavailable sources: {Object.keys(meta.collector_errors).join(', ')}
        </p>
      )}
      {llm?.attempts && llm.attempts.some((a) => a.status !== 'ok') && (
        <p className="mt-2 text-xs text-slate-500">
          Fallback chain: {llm.attempts.map((a) => `${a.provider} ${a.status}`).join(' → ')}
        </p>
      )}
      {meta.retrieval_query && (
        <details className="mt-2 text-xs">
          <summary className="cursor-pointer text-slate-500">Retrieval query</summary>
          <p className="mt-1 break-words text-slate-600 dark:text-neutral-300">
            {meta.retrieval_query}
          </p>
        </details>
      )}
    </Card>
  )
}
