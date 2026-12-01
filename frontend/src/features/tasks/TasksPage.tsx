import { useInfiniteQuery } from '@tanstack/react-query'
import { useDeferredValue, useState } from 'react'
import { Link } from 'react-router'

import {
  Button,
  Empty,
  ErrorNotice,
  Loading,
  PageHeader,
  StatusBadge,
  TextInput,
} from '@/components/ui'
import { formatDate, humanize } from '@/lib/format'
import { listTasks, TASK_STATUSES } from '@/services/api'

export function TasksPage() {
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('')
  const q = useDeferredValue(search.trim())
  const query = useInfiniteQuery({
    queryKey: ['tasks', { q, status }],
    queryFn: ({ pageParam }) => listTasks({ q, status, cursor: pageParam }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  })
  const items = query.data?.pages.flatMap((p) => p.items) ?? []

  return (
    <section className="max-w-4xl">
      <PageHeader
        title="Tasks"
        actions={
          <Link to="/" className="rounded bg-black px-3 py-1.5 text-sm font-medium text-white">
            New task
          </Link>
        }
      />
      <div className="mb-4 flex flex-wrap gap-3">
        <label className="min-w-48 flex-1">
          <span className="sr-only">Search tasks</span>
          <TextInput
            type="search"
            placeholder="Search by title or goal"
            maxLength={200}
            value={search}
            onChange={(e) => {
              setSearch(e.target.value)
            }}
          />
        </label>
        <label>
          <span className="sr-only">Status</span>
          <select
            className="mt-1 rounded border border-line px-3 py-2 text-sm"
            value={status}
            onChange={(e) => {
              setStatus(e.target.value)
            }}
          >
            <option value="">Any status</option>
            {TASK_STATUSES.map((s) => (
              <option key={s} value={s}>
                {humanize(s)}
              </option>
            ))}
          </select>
        </label>
      </div>
      {query.isPending ? <Loading /> : null}
      {query.isError ? <ErrorNotice error={query.error} /> : null}
      {query.isSuccess && items.length === 0 ? (
        <Empty>{q || status ? 'No tasks match.' : 'No tasks yet. Start one from New task.'}</Empty>
      ) : null}
      {items.length > 0 ? (
        <ul className="divide-y divide-line rounded border border-line">
          {items.map((t) => (
            <li key={t.id}>
              <Link
                to={`/tasks/${t.id}`}
                className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 hover:bg-hover"
              >
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium">{t.title}</span>
                  <span className="text-xs text-muted">
                    {formatDate(t.created_at)}
                    {t.domain ? ` · ${humanize(t.domain)}` : ''}
                  </span>
                </span>
                <StatusBadge status={t.status} />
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
