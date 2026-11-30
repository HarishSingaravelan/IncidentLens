import { useQuery } from '@tanstack/react-query'

import { api } from './api'
import type { Remediation, RemediationStatus } from './types'

export const ACTIVE: RemediationStatus[] = [
  'generating',
  'validating',
  'awaiting_approval',
  'processing',
]

export function useRemediations(incidentId: string) {
  return useQuery({
    queryKey: ['remediations', incidentId],
    queryFn: () => api<Remediation[]>(`/incidents/${incidentId}/remediations`),
    // poll only while the worker is busy; awaiting_approval is waiting on a human
    refetchInterval: (q) => {
      const s = q.state.data?.[0]?.status
      return s && s !== 'awaiting_approval' && ACTIVE.includes(s) ? 2000 : false
    },
  })
}
