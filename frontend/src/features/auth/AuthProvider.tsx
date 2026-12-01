import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'

import * as auth from '@/services/auth'
import type { User } from '@/services/auth'
import { session } from '@/services/session'

import { AuthContext, type AuthState } from './context'

/**
 * Holds the signed-in user. On load it tries the refresh cookie once, so a reload keeps the
 * session without the access token ever touching storage. When a refresh later fails (the
 * session was revoked or expired) the token store empties and this signs the user out.
 */
export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [state, setState] = useState<AuthState>({ status: 'loading', user: null })

  useEffect(() => {
    const run = { cancelled: false }
    void (async () => {
      const ok = await auth.refresh()
      const user = ok ? await auth.fetchMe().catch(() => null) : null
      if (run.cancelled) return
      setState(user ? { status: 'signed-in', user } : { status: 'signed-out', user: null })
    })()
    return () => {
      run.cancelled = true
    }
  }, [])

  useEffect(
    () =>
      session.subscribe(() => {
        if (session.token() === null) {
          setState((current) =>
            current.status === 'signed-in' ? { status: 'signed-out', user: null } : current,
          )
        }
      }),
    [],
  )

  const login = useCallback(async (email: string, password: string) => {
    const user = await auth.login(email, password)
    setState({ status: 'signed-in', user })
  }, [])

  const logout = useCallback(async () => {
    await auth.logout()
    queryClient.clear()
    setState({ status: 'signed-out', user: null })
  }, [queryClient])

  const setUser = useCallback((user: User) => {
    setState({ status: 'signed-in', user })
  }, [])

  const value = useMemo(() => ({ state, login, logout, setUser }), [state, login, logout, setUser])
  return <AuthContext value={value}>{children}</AuthContext>
}
