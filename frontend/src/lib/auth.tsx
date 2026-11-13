import { useCallback, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'

import { api, setToken, setUnauthorizedHandler } from './api'
import { AuthContext } from './authContext'
import type { Role, User } from './types'

const ORDER: Role[] = ['viewer', 'responder', 'admin']

export type AuthState = {
  user: User | null
  loading: boolean
  login: (username: string, password: string) => Promise<void>
  logout: () => void
  can: (minimum: Role) => boolean
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [loading, setLoading] = useState(true)

  const logout = useCallback(() => {
    setToken(null)
    setUser(null)
  }, [])

  useEffect(() => {
    setUnauthorizedHandler(logout)
    // With AUTH_ENABLED=false the backend answers /auth/me without a token (local admin).
    api<User>('/auth/me')
      .then(setUser)
      .catch(() => setUser(null))
      .finally(() => setLoading(false))
    return () => setUnauthorizedHandler(null)
  }, [logout])

  const login = useCallback(async (username: string, password: string) => {
    const res = await api<{ access_token: string; user: User }>('/auth/login', {
      method: 'POST',
      json: { username, password },
    })
    setToken(res.access_token)
    setUser(res.user)
  }, [])

  const can = useCallback(
    (minimum: Role) => !!user && ORDER.indexOf(user.role) >= ORDER.indexOf(minimum),
    [user],
  )

  const value = useMemo(
    () => ({ user, loading, login, logout, can }),
    [user, loading, login, logout, can],
  )
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
