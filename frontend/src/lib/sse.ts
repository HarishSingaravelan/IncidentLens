import { useEffect, useState } from 'react'

import { authHeaders } from './api'
import type { ProgressEvent } from './types'

/**
 * Live analysis progress over Server-Sent Events.
 *
 * Uses fetch + a stream reader instead of EventSource, because EventSource can't send an
 * Authorization header (the token would otherwise have to go in the URL, i.e. into logs).
 */
export function useIncidentEvents(incidentId: string, enabled: boolean): ProgressEvent[] {
  // events are tagged with their incident, so switching incidents needs no reset in the effect
  const [state, setState] = useState<{ id: string; events: ProgressEvent[] }>({
    id: incidentId,
    events: [],
  })

  useEffect(() => {
    if (!enabled) return
    const ctrl = new AbortController()

    void (async () => {
      try {
        const res = await fetch(`/api/incidents/${incidentId}/events`, {
          headers: { Accept: 'text/event-stream', ...authHeaders() },
          signal: ctrl.signal,
        })
        if (!res.ok || !res.body) return
        const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
        let buffer = ''
        for (;;) {
          const { value, done } = await reader.read()
          if (done) break
          buffer += value
          let sep: number
          while ((sep = buffer.indexOf('\n\n')) >= 0) {
            const frame = buffer.slice(0, sep)
            buffer = buffer.slice(sep + 2)
            const data = frame
              .split('\n')
              .filter((line) => line.startsWith('data:'))
              .map((line) => line.slice(5).trim())
              .join('\n')
            if (data) {
              const event = JSON.parse(data) as ProgressEvent
              setState((prev) => ({
                id: incidentId,
                events: prev.id === incidentId ? [...prev.events, event] : [event],
              }))
            }
          }
        }
      } catch {
        /* aborted on unmount, or connection dropped: the page also polls */
      }
    })()

    return () => ctrl.abort()
  }, [incidentId, enabled])

  return state.id === incidentId ? state.events : []
}
