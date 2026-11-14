// 2,000 simulated on-call responders using the UI's API during an incident.
//   make loadtest-responders   (runs k6 in Docker on the stack network)
// Mix per iteration: list incidents, open one, sometimes search or ask; then "think" 3-8 s.
import http from 'k6/http'
import { check, sleep } from 'k6'
import { Trend } from 'k6/metrics'

const BASE = __ENV.BASE || 'http://traefik'
const PEAK = Number(__ENV.PEAK || 2000)
const askLatency = new Trend('ask_latency', true)

export const options = {
  stages: [
    { duration: '1m', target: Math.round(PEAK / 4) },
    { duration: '1m', target: PEAK },
    { duration: '2m', target: PEAK },
    { duration: '30s', target: 0 },
  ],
  thresholds: {
    'http_req_failed{expected:yes}': ['rate<0.01'],
    'http_req_duration{name:list}': ['p(95)<500'],
    'http_req_duration{name:detail}': ['p(95)<800'],
    'http_req_duration{name:search}': ['p(95)<1500'],
  },
  summaryTrendStats: ['avg', 'p(50)', 'p(95)', 'p(99)', 'max'],
}

const QUERIES = [
  'QueuePool limit reached',
  'payment provider timed out',
  'cache miss loading catalog',
  'memory usage high OOM',
  'cannot connect to upstream inventory',
]

export function setup() {
  const res = http.post(
    `${BASE}/api/auth/login`,
    JSON.stringify({ username: __ENV.USER || 'oncall', password: __ENV.PASS || 'change-me-oncall' }),
    { headers: { 'Content-Type': 'application/json' } },
  )
  check(res, { 'logged in': (r) => r.status === 200 })
  const token = res.json('access_token')
  const incidents = http.get(`${BASE}/api/incidents?limit=20`, {
    headers: { Authorization: `Bearer ${token}` },
  })
  return { token, ids: incidents.json().map((i) => i.id) }
}

export default function (data) {
  const h = { headers: { Authorization: `Bearer ${data.token}` }, tags: { expected: 'yes' } }
  const list = http.get(`${BASE}/api/incidents?limit=50`, { ...h, tags: { ...h.tags, name: 'list' } })
  check(list, { 'list 200': (r) => r.status === 200 })

  if (data.ids.length) {
    const id = data.ids[Math.floor(Math.random() * data.ids.length)]
    const d = http.get(`${BASE}/api/incidents/${id}`, { ...h, tags: { ...h.tags, name: 'detail' } })
    check(d, { 'detail 200': (r) => r.status === 200 })

    const roll = Math.random()
    if (roll < 0.15) {
      const q = QUERIES[Math.floor(Math.random() * QUERIES.length)]
      const s = http.get(`${BASE}/api/search?q=${encodeURIComponent(q)}&k=5`, {
        ...h,
        tags: { ...h.tags, name: 'search' },
      })
      check(s, { 'search 200': (r) => r.status === 200 })
    } else if (roll < 0.18) {
      const a = http.post(
        `${BASE}/api/incidents/${id}/ask`,
        JSON.stringify({ question: 'what should I check first?' }),
        { headers: { ...h.headers, 'Content-Type': 'application/json' }, tags: { ...h.tags, name: 'ask' } },
      )
      check(a, { 'ask 200': (r) => r.status === 200 })
      askLatency.add(a.timings.duration)
    }
  }
  sleep(3 + Math.random() * 5)
}
