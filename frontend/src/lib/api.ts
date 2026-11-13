export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

/** Typed fetch wrapper. All API routes live under /api (Traefik routes them to the backend). */
export async function apiGet<T>(path: string): Promise<T> {
  const res = await fetch(`/api${path}`, { headers: { Accept: 'application/json' } })
  const body: unknown = await res.json().catch(() => null)
  if (!res.ok && res.status !== 503) {
    throw new ApiError(res.status, `GET ${path} failed with ${res.status}`)
  }
  return body as T
}

export type Readiness = {
  status: 'ready' | 'not_ready'
  checks: Record<string, boolean>
}
