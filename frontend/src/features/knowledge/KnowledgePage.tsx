import { useInfiniteQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useDeferredValue, useState } from 'react'

import {
  Button,
  Empty,
  ErrorNotice,
  Loading,
  PageHeader,
  StatusBadge,
  TextInput,
} from '@/components/ui'
import { formatBytes, formatDate, humanize } from '@/lib/format'
import { deleteFile, listFiles, uploadFile } from '@/services/api'

const BUSY = ['UPLOADED', 'SCANNING', 'PROCESSING']

export function KnowledgePage() {
  const queryClient = useQueryClient()
  const [search, setSearch] = useState('')
  const [confirming, setConfirming] = useState<string | null>(null)
  const q = useDeferredValue(search.trim())
  const query = useInfiniteQuery({
    queryKey: ['files', 'library', q],
    queryFn: ({ pageParam }) => listFiles({ q, cursor: pageParam }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    refetchInterval: (state) =>
      state.state.data?.pages.some((p) => p.items.some((f) => BUSY.includes(f.status)))
        ? 2000
        : false,
  })
  const invalidate = () => void queryClient.invalidateQueries({ queryKey: ['files'] })
  const upload = useMutation({
    mutationFn: async (files: File[]) => {
      for (const file of files) await uploadFile(file)
    },
    onSuccess: invalidate,
  })
  const remove = useMutation({
    mutationFn: deleteFile,
    onSuccess: () => {
      setConfirming(null)
      invalidate()
    },
  })
  const items = query.data?.pages.flatMap((p) => p.items) ?? []

  return (
    <section className="max-w-4xl">
      <PageHeader
        title="Knowledge"
        description="Your uploaded files. Each is scanned and processed once, then reusable across tasks."
        actions={
          <label className="cursor-pointer rounded bg-black px-3 py-1.5 text-sm font-medium text-white">
            {upload.isPending ? 'Uploading…' : 'Upload files'}
            <input
              type="file"
              multiple
              className="sr-only"
              disabled={upload.isPending}
              onChange={(e) => {
                const chosen = Array.from(e.target.files ?? [])
                if (chosen.length) upload.mutate(chosen)
                e.target.value = ''
              }}
            />
          </label>
        }
      />
      {upload.isError ? <ErrorNotice error={upload.error} title="Upload failed" /> : null}
      <label className="mb-4 block">
        <span className="sr-only">Search files</span>
        <TextInput
          type="search"
          placeholder="Search by name"
          value={search}
          onChange={(e) => {
            setSearch(e.target.value)
          }}
        />
      </label>
      {query.isPending ? <Loading /> : null}
      {query.isError ? <ErrorNotice error={query.error} /> : null}
      {query.isSuccess && items.length === 0 ? <Empty>No files yet.</Empty> : null}
      {remove.isError ? <ErrorNotice error={remove.error} title="Not deleted" /> : null}
      {items.length > 0 ? (
        <ul className="divide-y divide-line rounded border border-line">
          {items.map((f) => (
            <li key={f.id} className="flex flex-wrap items-center gap-3 px-4 py-3">
              <span className="min-w-0 flex-1">
                <span className="block truncate font-medium">{f.original_name}</span>
                <span className="text-xs text-muted">
                  {f.detected_type ? humanize(f.detected_type) : f.content_type} ·{' '}
                  {formatBytes(f.size_bytes)} · {formatDate(f.created_at)}
                </span>
                {f.error ? <span className="block text-xs">{f.error.message}</span> : null}
              </span>
              <StatusBadge status={f.status} />
              {confirming === f.id ? (
                <span className="flex gap-2">
                  <Button
                    disabled={remove.isPending}
                    onClick={() => {
                      remove.mutate(f.id)
                    }}
                  >
                    Delete
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() => {
                      setConfirming(null)
                    }}
                  >
                    Keep
                  </Button>
                </span>
              ) : (
                <Button
                  variant="ghost"
                  onClick={() => {
                    setConfirming(f.id)
                  }}
                >
                  Delete
                </Button>
              )}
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
