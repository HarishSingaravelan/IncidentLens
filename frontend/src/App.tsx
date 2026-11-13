import { NavLink, Navigate, Route, Routes } from 'react-router-dom'

import { SystemStatus } from './components/SystemStatus'
import { Placeholder } from './pages/Placeholder'

const NAV = [
  { to: '/incidents', label: 'Incidents' },
  { to: '/knowledge', label: 'Knowledge base' },
  { to: '/evals', label: 'Evals' },
]

export default function App() {
  return (
    <div className="min-h-screen bg-slate-50">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-4 px-4 py-3">
          <div className="flex items-center gap-8">
            <span className="text-lg font-semibold tracking-tight text-slate-900">
              Incident<span className="text-indigo-600">Lens</span>
            </span>
            <nav className="flex gap-1">
              {NAV.map((item) => (
                <NavLink
                  key={item.to}
                  to={item.to}
                  className={({ isActive }) =>
                    `rounded-md px-3 py-1.5 text-sm font-medium ${
                      isActive
                        ? 'bg-indigo-50 text-indigo-700'
                        : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                    }`
                  }
                >
                  {item.label}
                </NavLink>
              ))}
            </nav>
          </div>
          <SystemStatus />
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-4 py-8">
        <Routes>
          <Route path="/" element={<Navigate to="/incidents" replace />} />
          <Route
            path="/incidents"
            element={
              <Placeholder
                title="Incidents"
                description="Live incidents with ranked root-cause hypotheses, evidence and a timeline of alerts, deploys and log spikes."
                phase="Phase 5–6"
              />
            }
          />
          <Route
            path="/knowledge"
            element={
              <Placeholder
                title="Knowledge base"
                description="Upload runbooks and postmortems, watch ingestion, and compare dense, keyword and hybrid retrieval side by side."
                phase="Phase 3–6"
              />
            }
          />
          <Route
            path="/evals"
            element={
              <Placeholder
                title="Evals"
                description="Retrieval and root-cause accuracy across commits and experiment configs."
                phase="Phase 7–8"
              />
            }
          />
          <Route path="*" element={<Navigate to="/incidents" replace />} />
        </Routes>
      </main>
    </div>
  )
}
