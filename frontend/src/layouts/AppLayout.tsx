import { NavLink, Outlet } from 'react-router'

import { ServerStatus } from '@/components/ui/ServerStatus'

const NAV = [
  { to: '/', label: 'New task', end: true },
  { to: '/tasks', label: 'Tasks' },
  { to: '/approvals', label: 'Approvals' },
  { to: '/results', label: 'Results' },
  { to: '/agents', label: 'Agents' },
  { to: '/knowledge', label: 'Knowledge' },
  { to: '/settings', label: 'Settings' },
] as const

export function AppLayout() {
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
            </NavLink>
          ))}
        </nav>
        <div className="hidden px-5 py-4 md:block">
          <ServerStatus />
        </div>
      </aside>
      <main className="flex-1 px-4 py-8 md:px-10">
        <Outlet />
      </main>
    </div>
  )
}
