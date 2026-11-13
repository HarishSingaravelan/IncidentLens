/** Colour follows the entity, never its rank: each service keeps its colour everywhere. */
export const SERVICE_COLOR: Record<string, string> = {
  gateway: 'var(--svc-gateway)',
  orders: 'var(--svc-orders)',
  payments: 'var(--svc-payments)',
  inventory: 'var(--svc-inventory)',
}
export const serviceColor = (s: string) => SERVICE_COLOR[s] ?? 'var(--svc-other)'
