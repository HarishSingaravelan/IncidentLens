import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import type { FormEvent } from 'react'

import { Button, Card, ErrorNote } from '../components/ui'
import { api } from '../lib/api'
import { useAuth } from '../lib/authContext'
import type { DocumentRow, Job, SearchResponse } from '../lib/types'

type Mode = 'dense' | 'sparse' | 'hybrid'
const MODES: { value: Mode; label: string; hint: string }[] = [
  { value: 'dense', label: 'Vector', hint: 'bge-small embeddings, pgvector HNSW' },
  { value: 'sparse', label: 'BM25', hint: 'Postgres full-text candidates, BM25 rescoring' },
  { value: 'hybrid', label: 'Hybrid', hint: 'both, merged with reciprocal rank fusion' },
]

export function Knowledge() {
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">Knowledge base</h1>
        <p className="text-sm text-slate-500 dark:text-neutral-400">
          Runbooks and postmortems the copilot retrieves from. Try the same query in each mode.
        </p>
      </div>
      <SearchPlayground />
      <Documents />
    </div>
  )
}

function SearchPlayground() {
  const [q, setQ] = useState('QueuePool limit of size 8 overflow 0 reached')
  const [mode, setMode] = useState<Mode>('hybrid')
  const [rerank, setRerank] = useState(false)
  const [perDoc, setPerDoc] = useState(2)
  const search = useMutation({
    mutationFn: () =>
      api<SearchResponse>(
        `/search?${new URLSearchParams({ q, mode, rerank: String(rerank), max_per_doc: String(perDoc), k: '8' })}`,
      ),
  })

  function submit(e: FormEvent) {
    e.preventDefault()
    if (q.trim().length >= 2) search.mutate()
  }

  const res = search.data
  return (
    <Card title="Search playground">
      <form onSubmit={submit} className="space-y-3">
        <textarea
          value={q}
          onChange={(e) => setQ(e.target.value)}
          rows={2}
          className="w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm dark:border-neutral-700 dark:bg-neutral-900"
          aria-label="Search query"
        />
        <div className="flex flex-wrap items-center gap-3">
          <div
            className="inline-flex rounded-md border border-slate-300 p-0.5 dark:border-neutral-700"
            role="radiogroup"
            aria-label="Retrieval mode"
          >
            {MODES.map((m) => (
              <button
                key={m.value}
                type="button"
                role="radio"
                aria-checked={mode === m.value}
                title={m.hint}
                onClick={() => setMode(m.value)}
                className={`rounded px-3 py-1 text-sm ${mode === m.value ? 'bg-indigo-600 text-white' : 'text-slate-600 hover:bg-slate-100 dark:text-neutral-300 dark:hover:bg-neutral-800'}`}
              >
                {m.label}
              </button>
            ))}
          </div>
          <label className="inline-flex items-center gap-1.5 text-sm">
            <input type="checkbox" checked={rerank} onChange={(e) => setRerank(e.target.checked)} />
            Cross-encoder rerank
          </label>
          <label className="inline-flex items-center gap-1.5 text-sm">
            Max chunks per doc
            <select
              value={perDoc}
              onChange={(e) => setPerDoc(Number(e.target.value))}
              className="rounded border border-slate-300 bg-white px-1 py-0.5 dark:border-neutral-700 dark:bg-neutral-900"
            >
              <option value={0}>no limit</option>
              <option value={1}>1</option>
              <option value={2}>2</option>
            </select>
          </label>
          <Button variant="primary" type="submit" disabled={search.isPending}>
            {search.isPending ? 'Searching…' : 'Search'}
          </Button>
        </div>
      </form>

      {search.error != null && (
        <div className="mt-3">
          <ErrorNote error={search.error} />
        </div>
      )}
      {res && (
        <div className={`mt-4 ${search.isPending ? 'opacity-60' : ''}`}>
          <p className="mb-2 text-xs text-slate-500">
            {Object.entries(res.timings_ms)
              .map(([k, v]) => `${k} ${Math.round(v)}ms`)
              .join(' · ')}
          </p>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-left text-xs text-slate-500">
                <tr>
                  <th className="py-1 pr-2 font-medium">#</th>
                  <th className="py-1 pr-2 font-medium">Document · section</th>
                  <th className="py-1 pr-2 text-right font-medium" title="rank in vector results">
                    vector
                  </th>
                  <th className="py-1 pr-2 text-right font-medium" title="rank in BM25 results">
                    BM25
                  </th>
                  <th
                    className="py-1 pr-2 text-right font-medium"
                    title="reciprocal rank fusion score"
                  >
                    RRF
                  </th>
                  <th className="py-1 text-right font-medium" title="cross-encoder score">
                    rerank
                  </th>
                </tr>
              </thead>
              <tbody className="tabular-nums">
                {res.hits.map((h, i) => (
                  <tr
                    key={h.chunk_id}
                    className="border-t border-slate-100 align-top dark:border-neutral-800"
                  >
                    <td className="py-2 pr-2 text-slate-400">{i + 1}</td>
                    <td className="py-2 pr-2">
                      <div className="font-medium">{h.title}</div>
                      <div className="text-xs text-slate-500">
                        {h.source_type}
                        {h.section ? ` · ${h.section}` : ''}
                      </div>
                      <details className="mt-1 text-xs">
                        <summary className="cursor-pointer text-slate-400">chunk text</summary>
                        <p className="mt-1 whitespace-pre-wrap text-slate-600 dark:text-neutral-300">
                          {h.text}
                        </p>
                      </details>
                    </td>
                    <td className="py-2 pr-2 text-right">{h.trace.dense_rank ?? '–'}</td>
                    <td className="py-2 pr-2 text-right">{h.trace.sparse_rank ?? '–'}</td>
                    <td className="py-2 pr-2 text-right">{h.trace.rrf_score?.toFixed(4) ?? '–'}</td>
                    <td className="py-2 text-right">{h.trace.rerank_score?.toFixed(2) ?? '–'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </Card>
  )
}

function Documents() {
  const { can } = useAuth()
  const qc = useQueryClient()
  const [type, setType] = useState<'all' | 'runbook' | 'postmortem'>('all')
  const [jobId, setJobId] = useState<string | null>(null)
  const docs = useQuery({
    queryKey: ['documents'],
    queryFn: () => api<DocumentRow[]>('/documents?limit=1000'),
  })
  const job = useQuery({
    queryKey: ['job', jobId],
    queryFn: () => api<Job>(`/ingest/jobs/${jobId}`),
    enabled: jobId !== null,
    refetchInterval: (q) => (q.state.data?.status === 'complete' ? false : 1000),
  })
  useEffect(() => {
    if (job.data?.status === 'complete') void qc.invalidateQueries({ queryKey: ['documents'] })
  }, [job.data?.status, qc])

  const reindex = useMutation({
    mutationFn: () => api<Job>('/ingest/reindex', { method: 'POST' }),
    onSuccess: (j) => setJobId(j.job_id),
  })
  const upload = useMutation({
    mutationFn: (args: { file: File; kind: string }) => {
      const body = new FormData()
      body.append('file', args.file)
      return api<Job>(`/documents?kind=${args.kind}`, { method: 'POST', body })
    },
    onSuccess: (j) => setJobId(j.job_id),
  })

  const rows = useMemo(
    () => (docs.data ?? []).filter((d) => type === 'all' || d.source_type === type),
    [docs.data, type],
  )
  const counts = useMemo(() => {
    const c = { all: 0, runbook: 0, postmortem: 0 } as Record<string, number>
    for (const d of docs.data ?? []) {
      c.all++
      c[d.source_type] = (c[d.source_type] ?? 0) + 1
    }
    return c
  }, [docs.data])

  return (
    <Card
      title="Documents"
      actions={
        can('admin') && (
          <div className="flex items-center gap-2">
            <UploadButton
              onUpload={(file, kind) => upload.mutate({ file, kind })}
              disabled={upload.isPending}
            />
            <Button onClick={() => reindex.mutate()} disabled={reindex.isPending}>
              ↻ Re-index
            </Button>
          </div>
        )
      }
    >
      {(upload.error ?? reindex.error) != null && (
        <ErrorNote error={upload.error ?? reindex.error} />
      )}
      {job.data && (
        <p className="mb-3 text-xs text-slate-500" aria-live="polite">
          Ingestion job {job.data.status}
          {job.data.result &&
            `: ${['created', 'updated', 'unchanged', 'pruned', 'failed'].map((k) => `${job.data?.result?.[k] ?? 0} ${k}`).join(', ')}`}
        </p>
      )}
      <div className="mb-3 flex gap-1">
        {(['all', 'runbook', 'postmortem'] as const).map((t) => (
          <button
            key={t}
            onClick={() => setType(t)}
            className={`rounded px-2 py-1 text-xs ${type === t ? 'bg-indigo-50 font-medium text-indigo-700 dark:bg-indigo-950 dark:text-indigo-300' : 'text-slate-600 hover:bg-slate-100 dark:text-neutral-300 dark:hover:bg-neutral-800'}`}
          >
            {t === 'all' ? 'All' : t === 'runbook' ? 'Runbooks' : 'Postmortems'} {counts[t] ?? 0}
          </button>
        ))}
      </div>
      {docs.error != null && <ErrorNote error={docs.error} />}
      <div className="max-h-96 overflow-auto">
        <table className="w-full text-sm">
          <thead className="sticky top-0 bg-white text-left text-xs text-slate-500 dark:bg-neutral-900">
            <tr>
              <th className="py-1 pr-2 font-medium">Title</th>
              <th className="py-1 pr-2 font-medium">Type</th>
              <th className="py-1 pr-2 font-medium">Path</th>
              <th className="py-1 pr-2 text-right font-medium">Chunks</th>
              <th className="py-1 text-right font-medium">Version</th>
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {rows.map((d) => (
              <tr key={d.id} className="border-t border-slate-100 dark:border-neutral-800">
                <td className="py-1.5 pr-2">{d.title}</td>
                <td className="py-1.5 pr-2 text-slate-500">{d.source_type}</td>
                <td className="max-w-xs truncate py-1.5 pr-2 font-mono text-xs text-slate-500">
                  {d.uri}
                </td>
                <td className="py-1.5 pr-2 text-right">{d.chunks}</td>
                <td className="py-1.5 text-right">v{d.version}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  )
}

function UploadButton({
  onUpload,
  disabled,
}: {
  onUpload: (f: File, kind: string) => void
  disabled: boolean
}) {
  const [kind, setKind] = useState('runbook')
  return (
    <div className="flex items-center gap-1">
      <select
        value={kind}
        onChange={(e) => setKind(e.target.value)}
        className="rounded border border-slate-300 bg-white px-1 py-1 text-xs dark:border-neutral-700 dark:bg-neutral-900"
        aria-label="Document type"
      >
        <option value="runbook">runbook</option>
        <option value="postmortem">postmortem</option>
      </select>
      <label
        className={`inline-flex cursor-pointer items-center rounded-md border border-slate-300 px-3 py-1.5 text-sm font-medium dark:border-neutral-700 ${disabled ? 'opacity-60' : 'hover:bg-slate-50 dark:hover:bg-neutral-800'}`}
      >
        ⇪ Upload .md
        <input
          type="file"
          accept=".md,text/markdown"
          className="sr-only"
          disabled={disabled}
          onChange={(e) => {
            const f = e.target.files?.[0]
            if (f) onUpload(f, kind)
            e.target.value = ''
          }}
        />
      </label>
    </div>
  )
}
