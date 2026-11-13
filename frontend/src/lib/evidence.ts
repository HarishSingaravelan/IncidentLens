import type { EvidenceKind } from './types'

export const KIND: Record<EvidenceKind, { label: string; cls: string }> = {
  alert: { label: 'Alert', cls: 'bg-rose-50 text-rose-700 dark:bg-rose-950 dark:text-rose-300' },
  log: { label: 'Log', cls: 'bg-amber-50 text-amber-800 dark:bg-amber-950 dark:text-amber-300' },
  metric: { label: 'Metric', cls: 'bg-sky-50 text-sky-700 dark:bg-sky-950 dark:text-sky-300' },
  deploy: {
    label: 'Deploy',
    cls: 'bg-violet-50 text-violet-700 dark:bg-violet-950 dark:text-violet-300',
  },
  knowledge: {
    label: 'Knowledge',
    cls: 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300',
  },
}

export const kindLabel = (k: EvidenceKind) => KIND[k].label
