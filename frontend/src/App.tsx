import { NavLink, Navigate, Route, Routes } from 'react-router-dom'

import { SystemStatus } from './components/SystemStatus'
import { Button } from './components/ui'
import { useAuth } from './lib/authContext'
import { Evals } from './pages/Evals'
import { IncidentDetail } from './pages/IncidentDetail'
import { Incidents } from './pages/Incidents'
import { Knowledge } from './pages/Knowledge'
import { Login } from './pages/Login'

const NAV = [
  { to: '/incidents', label: 'Incidents' },
  { to: '/knowledge', label: 'Knowledge base' },
  { to: '/evals', label: 'Evals' },
]

export default function App() {
  const { user, loading, logout } = useAuth()

  if (loading) return <div className="p-8 text-sm text-slate-500">Loading…</div>
  if (!user) return <Login />

  return (
    <div className="min-h-screen">
      <header className="border-b border-slate-200 bg-white dark:border-neutral-800 dark:bg-neutral-900">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          <div className="flex items-center gap-6">
            <span className="text-lg font-semibold tracking-tight">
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
                        ? 'bg-indigo-50 text-indigo-700 dark:bg-indigo-950 dark:text-indigo-300'
                        : 'text-slate-600 hover:bg-slate-100 dark:text-neutral-300 dark:hover:bg-neutral-800'
                    }`
                  }
                >
                  {item.label}
                </NavLink>
              ))}
            </nav>
          </div>
          <div className="flex items-center gap-4">
            <SystemStatus />
            <span className="text-sm text-slate-600 dark:text-neutral-300">
              {user.username} <span className="text-xs text-slate-400">({user.role})</span>
            </span>
            {user.username !== 'local' && (
              <Button variant="ghost" onClick={logout}>
                Sign out
              </Button>
            )}
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-4 py-6">
        <Routes>
          <Route path="/" element={<Navigate to="/incidents" replace />} />
          <Route path="/incidents" element={<Incidents />} />
          <Route path="/incidents/:id" element={<IncidentDetail />} />
          <Route path="/knowledge" element={<Knowledge />} />
          <Route path="/evals" element={<Evals />} />
          <Route path="*" element={<Navigate to="/incidents" replace />} />
        </Routes>
      </main>
    </div>
  )
}
