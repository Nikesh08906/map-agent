import { useInfiniteQuery } from '@tanstack/react-query'
import { useState } from 'react'

import { Button, Empty, ErrorNotice, Loading, PageHeader } from '@/components/ui'
import { listApprovals } from '@/services/api'

import { ApprovalCard } from './ApprovalCard'

const FILTERS = [
  { value: 'PENDING', label: 'Waiting' },
  { value: '', label: 'All' },
] as const

export function ApprovalsPage() {
  const [status, setStatus] = useState<string>('PENDING')
  const query = useInfiniteQuery({
    queryKey: ['approvals', 'inbox', status],
    queryFn: ({ pageParam }) => listApprovals({ status, cursor: pageParam }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    refetchInterval: 15_000,
  })
  const items = query.data?.pages.flatMap((p) => p.items) ?? []

  return (
    <section className="max-w-3xl">
      <PageHeader
        title="Approvals"
        description="Plans and sensitive actions wait here until you decide. Nothing runs without your yes."
      />
      <div className="mb-4 flex gap-2" role="group" aria-label="Filter">
        {FILTERS.map((f) => (
          <Button
            key={f.value}
            variant={status === f.value ? 'primary' : 'secondary'}
            aria-pressed={status === f.value}
            onClick={() => {
              setStatus(f.value)
            }}
          >
            {f.label}
          </Button>
        ))}
      </div>
      {query.isPending ? <Loading /> : null}
      {query.isError ? <ErrorNotice error={query.error} /> : null}
      {query.isSuccess && items.length === 0 ? (
        <Empty>{status === 'PENDING' ? 'Nothing is waiting for you.' : 'No approvals yet.'}</Empty>
      ) : null}
      <div className="space-y-3">
        {items.map((a) => (
          <ApprovalCard key={a.id} approval={a} showTask />
        ))}
      </div>
      {query.hasNextPage ? (
        <Button
          variant="secondary"
          className="mt-4"
          disabled={query.isFetchingNextPage}
          onClick={() => void query.fetchNextPage()}
        >
          Load more
        </Button>
      ) : null}
    </section>
  )
}
