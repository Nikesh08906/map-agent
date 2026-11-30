import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef } from 'react'

import { Button, ErrorNotice, StatusBadge } from '@/components/ui'
import { formatBytes } from '@/lib/format'
import { listFiles, uploadFile, type MapFile } from '@/services/api'

/**
 * Attach files to a task: upload new ones or pick from the library. Upload status comes from
 * the server (scanning and processing happen there); only READY files can be attached.
 */
export function FilePicker({
  selected,
  onChange,
}: {
  selected: string[]
  onChange: (ids: string[]) => void
}) {
  const queryClient = useQueryClient()
  const input = useRef<HTMLInputElement>(null)
  const library = useQuery({
    queryKey: ['files', 'picker'],
    queryFn: () => listFiles({ limit: 50 }),
    // Poll while anything is still being scanned or processed.
    refetchInterval: (q) =>
      q.state.data?.items.some((f) => ['UPLOADED', 'SCANNING', 'PROCESSING'].includes(f.status))
        ? 2000
        : false,
  })
  const upload = useMutation({
    mutationFn: async (files: File[]) => {
      const out: MapFile[] = []
      for (const file of files) out.push(await uploadFile(file))
      return out
    },
    onSuccess: (files) => {
      onChange([...selected, ...files.map((f) => f.id)])
      void queryClient.invalidateQueries({ queryKey: ['files'] })
    },
  })
  const files = library.data?.items ?? []
  const toggle = (id: string) => {
    onChange(selected.includes(id) ? selected.filter((s) => s !== id) : [...selected, id])
  }

  return (
    <fieldset className="rounded border border-line p-3">
      <legend className="px-1 text-sm font-medium">Files</legend>
      <div className="flex flex-wrap items-center gap-2">
        <input
          ref={input}
          type="file"
          multiple
          className="sr-only"
          aria-label="Upload files"
          onChange={(e) => {
            const chosen = Array.from(e.target.files ?? [])
            if (chosen.length) upload.mutate(chosen)
            e.target.value = ''
          }}
        />
        <Button
          variant="secondary"
          disabled={upload.isPending}
          onClick={() => input.current?.click()}
        >
          {upload.isPending ? 'Uploading…' : 'Upload files'}
        </Button>
        <span className="text-xs text-muted">
          PDF, Word, Excel, CSV, JSON, text, images, code or ZIP. Files are scanned before use.
        </span>
      </div>
      {upload.isError ? (
        <div className="mt-2">
          <ErrorNotice error={upload.error} title="Upload failed" />
        </div>
      ) : null}
      {files.length > 0 ? (
        <ul className="mt-3 max-h-60 space-y-1 overflow-y-auto">
          {files.map((f) => {
            const usable = f.status === 'READY'
            return (
              <li key={f.id} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  id={`file-${f.id}`}
                  checked={selected.includes(f.id)}
                  disabled={!usable && !selected.includes(f.id)}
                  onChange={() => {
                    toggle(f.id)
                  }}
                />
                <label htmlFor={`file-${f.id}`} className="min-w-0 flex-1 truncate">
                  {f.original_name}
                  <span className="ml-2 text-xs text-muted">{formatBytes(f.size_bytes)}</span>
                </label>
                <StatusBadge status={f.status} />
              </li>
            )
          })}
        </ul>
      ) : null}
    </fieldset>
  )
}
