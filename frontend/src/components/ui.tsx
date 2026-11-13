import type { ButtonHTMLAttributes, ReactNode } from 'react'

import { serviceColor } from '../lib/colors'
import { KIND } from '../lib/evidence'
import type { IncidentStatus } from '../lib/types'
import type { EvidenceKind } from '../lib/types'

export function Card({
  title,
  actions,
  children,
  className = '',
}: {
  title?: ReactNode
  actions?: ReactNode
  children: ReactNode
  className?: string
}) {
  return (
    <section
      className={`rounded-lg border border-slate-200 bg-white p-4 dark:border-neutral-800 dark:bg-neutral-900 ${className}`}
    >
      {(title || actions) && (
        <header className="mb-3 flex items-center justify-between gap-3">
          <h2 className="text-sm font-semibold text-slate-700 dark:text-neutral-200">{title}</h2>
          {actions}
        </header>
      )}
      {children}
    </section>
  )
}

export function Button({
  variant = 'secondary',
  className = '',
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: 'primary' | 'secondary' | 'ghost' }) {
  const styles = {
    primary: 'bg-indigo-600 text-white hover:bg-indigo-500 disabled:bg-indigo-300',
    secondary:
      'border border-slate-300 bg-white text-slate-700 hover:bg-slate-50 dark:border-neutral-700 dark:bg-neutral-900 dark:text-neutral-200 dark:hover:bg-neutral-800',
    ghost: 'text-slate-600 hover:bg-slate-100 dark:text-neutral-300 dark:hover:bg-neutral-800',
  }[variant]
  return (
    <button
      type="button"
      className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm font-medium transition disabled:cursor-not-allowed disabled:opacity-60 ${styles} ${className}`}
      {...props}
    />
  )
}

const STATUS: Record<IncidentStatus | 'resolved', { icon: string; label: string; color: string }> =
  {
    analyzing: { icon: '◌', label: 'Analysing', color: 'var(--svc-gateway)' },
    ready: { icon: '✓', label: 'Analysed', color: 'var(--status-good)' },
    degraded: { icon: '!', label: 'Degraded', color: 'var(--status-warning)' },
    resolved: { icon: '●', label: 'Resolved', color: 'var(--svc-other)' },
  }

/** Status is never colour alone: icon + label + colour. */
export function StatusBadge({ status }: { status: IncidentStatus | 'resolved' }) {
  const s = STATUS[status]
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 px-2 py-0.5 text-xs font-medium text-slate-700 dark:border-neutral-700 dark:text-neutral-200">
      <span
        aria-hidden
        className={`flex h-4 w-4 items-center justify-center rounded-full text-[10px] font-bold text-white ${status === 'analyzing' ? 'animate-pulse' : ''}`}
        style={{ background: s.color, color: status === 'degraded' ? '#0b0b0b' : '#fff' }}
      >
        {s.icon}
      </span>
      {s.label}
    </span>
  )
}

export function ServiceChip({ service }: { service: string }) {
  return (
    <span className="inline-flex items-center gap-1.5 rounded-md bg-slate-100 px-1.5 py-0.5 text-xs text-slate-700 dark:bg-neutral-800 dark:text-neutral-200">
      <span
        aria-hidden
        className="h-2 w-2 rounded-full"
        style={{ background: serviceColor(service) }}
      />
      {service}
    </span>
  )
}

export function ConfidenceBar({ value }: { value: number }) {
  const pct = Math.round(value * 100)
  return (
    <div className="flex items-center gap-2" title={`confidence ${pct}%`}>
      <div className="h-1.5 w-24 overflow-hidden rounded-full bg-slate-200 dark:bg-neutral-800">
        <div className="h-full rounded-full bg-indigo-500" style={{ width: `${pct}%` }} />
      </div>
      <span className="text-xs tabular-nums text-slate-600 dark:text-neutral-300">{pct}%</span>
    </div>
  )
}

export function EvidenceTag({
  id,
  kind,
  onClick,
}: {
  id: string
  kind: EvidenceKind
  onClick?: () => void
}) {
  const k = KIND[kind]
  return (
    <button
      type="button"
      onClick={onClick}
      className={`rounded px-1.5 py-0.5 font-mono text-xs ${k.cls} ${onClick ? 'hover:ring-1 hover:ring-current' : ''}`}
      title={`${k.label} evidence ${id}`}
    >
      {id}
    </button>
  )
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="rounded-lg border border-dashed border-slate-300 p-8 text-center dark:border-neutral-700">
      <p className="font-medium text-slate-700 dark:text-neutral-200">{title}</p>
      {children && (
        <div className="mt-2 text-sm text-slate-500 dark:text-neutral-400">{children}</div>
      )}
    </div>
  )
}

export function ErrorNote({ error }: { error: unknown }) {
  return (
    <p className="rounded-md bg-rose-50 px-3 py-2 text-sm text-rose-700 dark:bg-rose-950 dark:text-rose-300">
      {error instanceof Error ? error.message : 'Something went wrong'}
    </p>
  )
}
