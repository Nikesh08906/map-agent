import { useQuery } from '@tanstack/react-query'

import { fetchReadiness } from '@/services/health'

/** Real readiness state from the backend. Shape (filled/hollow) carries meaning, not colour. */
export function ServerStatus() {
  const { data, isPending, isError } = useQuery({
    queryKey: ['health', 'ready'],
    queryFn: fetchReadiness,
    refetchInterval: 30_000,
    retry: false,
  })

  let label = 'Checking server'
  let ok = false
  if (!isPending) {
    if (isError) label = 'Server unreachable'
    else if (data.status === 'ok') {
      label = 'Server ready'
      ok = true
    } else {
      const down = Object.entries(data.checks)
        .filter(([, value]) => value === 'error')
        .map(([name]) => name)
      label = `Server degraded: ${down.join(', ')}`
    }
  }

  return (
    <p className="flex items-center gap-2 text-xs text-muted" role="status" aria-live="polite">
      <span
        aria-hidden="true"
        className={`inline-block size-2 rounded-full border border-black ${ok ? 'bg-black' : 'bg-white'}`}
      />
      {label}
    </p>
  )
}
