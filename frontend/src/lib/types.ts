// Mirrors the backend response models (backend/app/api/*.py).

export type Role = 'viewer' | 'responder' | 'admin'

export type User = { username: string; role: Role }

export type IncidentStatus = 'analyzing' | 'ready' | 'degraded'

export type TopHypothesis = { cause: string; label: string | null; confidence: number }

export type IncidentSummary = {
  id: string
  title: string
  status: IncidentStatus
  services: string[]
  alert_count: number
  started_at: string
  resolved_at: string | null
  latency_ms: number | null
  root_cause: string | null
  top_hypothesis: TopHypothesis | null
}

export type EvidenceKind = 'alert' | 'log' | 'metric' | 'deploy' | 'knowledge'

export type Evidence = {
  id: string
  kind: EvidenceKind
  text: string
  meta: Record<string, unknown>
}

export type Hypothesis = {
  id: string
  rank: number
  cause: string
  label: string | null
  category: string | null
  origin_service: string | null
  confidence: number
  reasoning: string | null
  next_steps: string[]
  evidence: Evidence[]
}

export type AlertBrief = {
  alertname: string
  service: string | null
  severity: string | null
  status: string
  starts_at: string
  summary: string | null
}

export type Feedback = {
  verdict: 'correct' | 'wrong' | 'partial'
  note: string | null
  user: string
  hypothesis_id: string | null
  created_at: string
}

export type LLMMeta = {
  provider: string | null
  model: string | null
  prompt_tokens: number | null
  output_tokens: number | null
  latency_ms: number | null
  attempts: { provider: string; status: string; latency_ms: number; error: string | null }[]
  error: string | null
}

export type AnalysisMeta = {
  prompt_version?: string
  analysed_at?: string
  retrieval_query?: string
  primary_service?: string
  timings_ms?: Record<string, number>
  citations?: {
    citations?: number
    invalid_citations?: number
    citation_validity?: number | null
    uncited_hypotheses?: number
  }
  collector_errors?: Record<string, string>
  llm?: LLMMeta
  insufficient_evidence?: boolean
  cache?: { hit: boolean; similarity?: number; source_incident?: string }
}

export type IncidentDetail = IncidentSummary & {
  summary: string | null
  alerts: AlertBrief[]
  hypotheses: Hypothesis[]
  evidence: Evidence[]
  analysis_meta: AnalysisMeta
  feedback: Feedback[]
}

export type Timeline = {
  start: string
  end: string
  step_s: number
  metric: string
  series: { service: string; points: [number, number][] }[]
  alerts: AlertBrief[]
  deploys: {
    service: string
    git_sha: string
    message: string
    author: string
    deployed_at: string
  }[]
  error: string | null
}

export type ProgressEvent = {
  stage: string
  message: string
  ts: string
  status?: string
}

export type AskResponse = { answer: string; citations: Evidence[]; provider: string | null }

export type DocumentRow = {
  id: string
  title: string
  uri: string
  source_type: string
  service: string | null
  version: number
  chunks: number
  created_at: string
}

export type SearchHit = {
  chunk_id: string
  title: string
  uri: string
  source_type: string
  score: number
  text: string
  section: string | null
  trace: Record<string, number>
}

export type SearchResponse = {
  query: string
  timings_ms: Record<string, number>
  hits: SearchHit[]
}

export type Job = { job_id: string; status: string; result?: Record<string, unknown> | null }

export type EvalRun = {
  id: string
  name: string
  git_sha: string | null
  config: Record<string, unknown>
  metrics: Record<string, unknown>
  created_at: string
}

export type RemediationStatus =
  | 'generating'
  | 'validating'
  | 'awaiting_approval'
  | 'processing'
  | 'approved'
  | 'rejected'
  | 'failed'

export type RemediationCheck = { name: string; ok: boolean; detail: string; warning?: boolean }

export type Remediation = {
  id: string
  incident_id: string
  hypothesis_id: string | null
  service: string | null
  status: RemediationStatus
  requested_by: string
  proposal: {
    summary?: string
    explanation?: string
    risk?: 'low' | 'medium' | 'high'
    rollback?: string
    tests?: string[]
  } | null
  diff: string | null
  checks: RemediationCheck[]
  attempts: number
  revisions: number
  error: string | null
  decisions: { action: string; comment?: string | null; user: string; at: string }[]
  created_at: string
  updated_at: string | null
}
