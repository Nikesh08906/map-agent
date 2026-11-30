import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useParams } from 'react-router'

import { Button, ErrorNotice, Loading, PageHeader, StatusBadge } from '@/components/ui'
import { formatBytes, formatDate, humanize } from '@/lib/format'
import { downloadArtifact, getResult, requestExport, type Result } from '@/services/api'

import { ReportView } from './ReportView'

const FORMATS = ['pdf', 'docx', 'csv', 'json'] as const
const DOWNLOADABLE = new Set([
  'REPORT_PDF',
  'REPORT_DOCX',
  'DATASET_CSV',
  'DATASET_JSON',
  'REPORT_MD',
])

function Downloads({ result }: { result: Result }) {
  const queryClient = useQueryClient()
  const exportJob = useMutation({
    mutationFn: (format: string) => requestExport(result.id, format),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['result', result.id] }),
  })
  const download = useMutation({
    mutationFn: ({ id, filename }: { id: string; filename: string }) =>
      downloadArtifact(id, filename),
  })
  const files = result.artifacts.filter((a) => DOWNLOADABLE.has(a.kind))
  const running = result.exports.filter((e) => e.status === 'PENDING' || e.status === 'RUNNING')
  const failed = result.exports.filter((e) => e.status === 'FAILED')

  return (
    <section aria-label="Downloads" className="rounded border border-line p-4">
      <h2 className="mb-2 font-semibold">Downloads</h2>
      {files.length === 0 ? <p className="text-sm text-muted">No files yet.</p> : null}
      <ul className="space-y-1 text-sm">
        {files.map((a) => (
          <li key={a.id} className="flex flex-wrap items-center justify-between gap-2">
            <span className="min-w-0 truncate">
              {a.filename}{' '}
              <span className="text-xs text-muted">
                {formatBytes(a.size_bytes)}
                {a.expires_at ? ` · until ${formatDate(a.expires_at)}` : ''}
              </span>
            </span>
            <Button
              variant="ghost"
              disabled={download.isPending}
              onClick={() => {
                download.mutate({ id: a.id, filename: a.filename })
              }}
            >
              Download
            </Button>
          </li>
        ))}
      </ul>
      {running.length > 0 ? (
        <p role="status" className="mt-2 text-sm text-muted">
          Preparing {running.map((e) => e.format.toUpperCase()).join(', ')}…
        </p>
      ) : null}
      {failed.map((e) => (
        <p key={e.id} className="mt-2 text-sm">
          {e.format.toUpperCase()} export failed{e.error ? `: ${e.error}` : ''}.
        </p>
      ))}
      {download.isError ? <ErrorNotice error={download.error} title="Download failed" /> : null}
      {exportJob.isError ? (
        <ErrorNotice error={exportJob.error} title="Export not started" />
      ) : null}
      {result.delivered ? (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <span className="text-sm text-muted">Make another copy as</span>
          {FORMATS.map((f) => (
            <Button
              key={f}
              variant="secondary"
              disabled={exportJob.isPending}
              onClick={() => {
                exportJob.mutate(f)
              }}
            >
              {f.toUpperCase()}
            </Button>
          ))}
        </div>
      ) : null}
    </section>
  )
}

function Verification({ result }: { result: Result }) {
  const v = result.verification
  return (
    <section aria-label="Verification" className="rounded border border-line p-4 text-sm">
      <div className="mb-2 flex items-center gap-2">
        <h2 className="font-semibold">Verification</h2>
        <StatusBadge status={v.status ?? 'NOT_VERIFIED'} />
      </div>
      {v.criteria.length > 0 ? (
        <ul className="space-y-1">
          {v.criteria.map((c, i) => {
            const verdict = typeof c.verdict === 'string' ? c.verdict : ''
            const mark = verdict === 'met' ? '■' : verdict === 'not_met' ? '✕' : '□'
            return (
              <li key={i}>
                <span aria-hidden="true">{mark} </span>
                {typeof c.criterion === 'string' ? c.criterion : 'Criterion'}
                {verdict ? <span className="text-muted"> ({humanize(verdict)})</span> : null}
                {typeof c.reason === 'string' && c.reason ? (
                  <span className="block text-xs text-muted">{c.reason}</span>
                ) : null}
              </li>
            )
          })}
        </ul>
      ) : null}
      {v.limitations.length > 0 ? (
        <p className="mt-2 text-muted">Limitations: {v.limitations.join(' ')}</p>
      ) : null}
    </section>
  )
}

export function ResultPage() {
  const { resultId = '' } = useParams()
  const result = useQuery({
    queryKey: ['result', resultId],
    queryFn: () => getResult(resultId),
    refetchInterval: (q) =>
      q.state.data?.exports.some((e) => e.status === 'PENDING' || e.status === 'RUNNING')
        ? 2000
        : false,
  })
  if (result.isPending) return <Loading />
  if (result.isError) return <ErrorNotice error={result.error} title="Result not available" />
  const r = result.data

  return (
    <div className="space-y-6">
      <PageHeader
        title={r.report.title}
        description={
          <span className="text-xs">
            {formatDate(r.created_at)} ·{' '}
            <Link className="underline" to={`/tasks/${r.task_id}`}>
              Open task
            </Link>
          </span>
        }
      />
      {!r.delivered ? (
        <p role="alert" className="rounded border border-black px-4 py-3 text-sm">
          This draft did not pass verification, so it was not delivered. Treat it as unverified and
          read the limitations below.
        </p>
      ) : null}
      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <ReportView report={r.report} artifacts={r.artifacts} />
        <aside className="space-y-4">
          <Verification result={r} />
          <Downloads result={r} />
          <p className="text-xs text-muted">
            Report status: {humanize(r.verification.status ?? 'none')}
          </p>
        </aside>
      </div>
    </div>
  )
}
