import { useInfiniteQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'

import { Button, Empty, ErrorNotice, Loading, PageHeader, StatusBadge } from '@/components/ui'
import { formatDate } from '@/lib/format'
import { listResults } from '@/services/api'

export function ResultsPage() {
  const [all, setAll] = useState(false)
  const query = useInfiniteQuery({
    queryKey: ['results', { all }],
    queryFn: ({ pageParam }) => listResults({ cursor: pageParam, include_undelivered: all }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  })
  const items = query.data?.pages.flatMap((p) => p.items) ?? []

  return (
    <section className="max-w-4xl">
      <PageHeader title="Results" description="Reports that passed verification, newest first." />
      <label className="mb-4 flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={all}
          onChange={(e) => {
            setAll(e.target.checked)
          }}
        />
        Include drafts that did not pass verification
      </label>
      {query.isPending ? <Loading /> : null}
      {query.isError ? <ErrorNotice error={query.error} /> : null}
      {query.isSuccess && items.length === 0 ? <Empty>No results yet.</Empty> : null}
      {items.length > 0 ? (
        <ul className="divide-y divide-line rounded border border-line">
          {items.map((r) => (
            <li key={r.id}>
              <Link to={`/results/${r.id}`} className="block px-4 py-3 hover:bg-hover">
                <span className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-medium">{r.title}</span>
                  <StatusBadge status={r.delivered ? 'DONE' : (r.verification_status ?? 'FAIL')} />
                </span>
                <span className="mt-1 line-clamp-2 block text-sm text-muted">{r.summary}</span>
                <span className="text-xs text-muted">
                  {r.task_title} · {formatDate(r.created_at)}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      ) : null}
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
