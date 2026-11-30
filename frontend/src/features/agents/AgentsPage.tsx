import { useQuery } from '@tanstack/react-query'

import { ErrorNotice, Loading, PageHeader } from '@/components/ui'
import { listAgents } from '@/services/api'

export function AgentsPage() {
  const agents = useQuery({ queryKey: ['agents'], queryFn: listAgents })
  return (
    <section className="max-w-4xl">
      <PageHeader
        title="Agents"
        description="Each agent has one job and a fixed set of tools. The Manager plans; the others do the work it assigns."
      />
      {agents.isPending ? <Loading /> : null}
      {agents.isError ? <ErrorNotice error={agents.error} /> : null}
      <ul className="grid gap-3 sm:grid-cols-2">
        {agents.data?.items.map((a) => (
          <li key={a.role} className="rounded border border-line p-4">
            <div className="flex items-start justify-between gap-2">
              <h2 className="font-semibold">{a.name}</h2>
              <span className="text-xs text-muted">{a.version ? `v${a.version}` : ''}</span>
            </div>
            <p className="mt-1 text-sm">{a.description}</p>
            {a.tools.length > 0 ? (
              <p className="mt-2 text-xs text-muted">Tools: {a.tools.join(', ')}</p>
            ) : null}
            <p className="mt-2 text-xs">
              {a.available ? (
                <span>■ Available</span>
              ) : (
                <span>
                  □ Unavailable
                  {a.unavailable_reason ? `: ${a.unavailable_reason}` : ''}
                </span>
              )}
            </p>
          </li>
        ))}
      </ul>
    </section>
  )
}
