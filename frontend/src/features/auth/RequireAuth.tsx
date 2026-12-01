import type { ReactNode } from 'react'
import { Navigate, useLocation } from 'react-router'

import { Loading } from '@/components/ui'

import { useAuth } from './context'

export function RequireAuth({ children }: { children: ReactNode }) {
  const { state } = useAuth()
  const location = useLocation()
  if (state.status === 'loading') {
    return (
      <div className="p-10">
        <Loading label="Restoring your session" />
      </div>
    )
  }
  if (state.status === 'signed-out') {
    const next = location.pathname + location.search
    return <Navigate to={`/login?next=${encodeURIComponent(next)}`} replace />
  }
  return children
}
