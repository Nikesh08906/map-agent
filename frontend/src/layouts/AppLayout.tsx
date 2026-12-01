import { NavLink, Outlet } from 'react-router'

import { useQuery } from '@tanstack/react-query'

import { ServerStatus } from '@/components/ui/ServerStatus'
import { useAuth } from '@/features/auth/context'
import { listApprovals } from '@/services/api'

const NAV = [
  { to: '/', label: 'New task', end: true },
  { to: '/tasks', label: 'Tasks' },
  { to: '/approvals', label: 'Approvals' },
  { to: '/results', label: 'Results' },
  { to: '/agents', label: 'Agents' },
  { to: '/knowledge', label: 'Knowledge' },
  { to: '/settings', label: 'Settings' },
] as const

function PendingCount() {
  const pending = useQuery({
    queryKey: ['approvals', 'count'],
    queryFn: () => listApprovals({ status: 'PENDING' }),
    refetchInterval: 15_000,
  })
  const count = pending.data?.items.length ?? 0
  if (!count) return null
  const label = pending.data?.next_cursor ? `${String(count)}+` : String(count)
  return (
    <span className="ml-1 rounded-full bg-black px-1.5 text-xs text-white">
      {label}
      <span className="sr-only"> waiting</span>
    </span>
  )
}

export function AppLayout() {
  const { state, logout } = useAuth()
  return (
    <div className="flex min-h-dvh flex-col md:flex-row">
      <aside className="border-b border-line md:w-56 md:border-r md:border-b-0">
        <div className="px-5 py-5">
          <p className="text-lg font-semibold tracking-tight">MAP</p>
          <p className="text-xs text-muted">Multi-Agent Task Automation</p>
        </div>
        <nav aria-label="Main" className="flex gap-1 overflow-x-auto px-3 pb-3 md:flex-col">
          {NAV.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={'end' in item}
              className={({ isActive }) =>
                `rounded px-2 py-1.5 text-sm whitespace-nowrap hover:bg-hover ${
                  isActive ? 'font-semibold text-black' : 'text-muted'
                }`
              }
            >
              {item.label}
              {item.to === '/approvals' ? <PendingCount /> : null}
            </NavLink>
          ))}
        </nav>
        <div className="hidden space-y-3 px-5 py-4 md:block">
          {state.user ? (
            <div className="text-xs">
              <p className="truncate font-medium">{state.user.display_name}</p>
              <button
                type="button"
                className="text-muted underline-offset-4 hover:underline"
                onClick={() => void logout()}
              >
                Sign out
              </button>
            </div>
          ) : null}
          <ServerStatus />
        </div>
      </aside>
      <main className="flex-1 px-4 py-8 md:px-10">
        <Outlet />
      </main>
    </div>
  )
}
