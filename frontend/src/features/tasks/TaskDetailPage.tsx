import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useParams } from 'react-router'

import { Button, ErrorNotice, Loading, PageHeader, StatusBadge, TextArea } from '@/components/ui'
import { ApprovalCard } from '@/features/approvals/ApprovalCard'
import { useWorkflowEvents } from '@/features/workflows/useWorkflowEvents'
import { ActivityLog, WorkflowView } from '@/features/workflows/WorkflowView'
import { formatDate, humanize } from '@/lib/format'
import {
  cancelTask,
  getTask,
  getWorkflow,
  listApprovals,
  rerunTask,
  taskResult,
  taskWorkflows,
} from '@/services/api'

const ACTIVE = new Set(['CREATED', 'QUEUED', 'RUNNING', 'WAITING_FOR_APPROVAL'])

export function TaskDetailPage() {
  const { taskId = '' } = useParams()
  const queryClient = useQueryClient()
  const [runId, setRunId] = useState<string | null>(null)
  const [rerunText, setRerunText] = useState('')
  const [showRerun, setShowRerun] = useState(false)

  const task = useQuery({ queryKey: ['task', taskId], queryFn: () => getTask(taskId) })
  const runs = useQuery({
    queryKey: ['task', taskId, 'runs'],
    queryFn: () => taskWorkflows(taskId),
    enabled: task.isSuccess,
  })
  const workflowId = runId ?? task.data?.current_workflow?.id
  const isCurrent = !runId || runId === task.data?.current_workflow?.id
  const workflow = useQuery({
    queryKey: ['workflow', workflowId],
    queryFn: () => getWorkflow(workflowId ?? ''),
    enabled: Boolean(workflowId),
  })
  const approvals = useQuery({
    queryKey: ['approvals', 'task', taskId],
    queryFn: () => listApprovals({ task_id: taskId, status: 'PENDING' }),
    enabled: task.isSuccess,
  })
  const result = useQuery({
    queryKey: ['task-result', taskId],
    queryFn: () => taskResult(taskId),
    enabled: task.isSuccess,
  })
  const { events, status } = useWorkflowEvents(workflowId, taskId)

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['task', taskId] })
    void queryClient.invalidateQueries({ queryKey: ['tasks'] })
  }
  const cancel = useMutation({ mutationFn: () => cancelTask(taskId), onSuccess: refresh })
  const rerun = useMutation({
    mutationFn: () => rerunTask(taskId, rerunText.trim() || undefined),
    onSuccess: () => {
      setRunId(null)
      setShowRerun(false)
      setRerunText('')
      refresh()
      void queryClient.invalidateQueries({ queryKey: ['task-result', taskId] })
    },
  })

  if (task.isPending) return <Loading />
  if (task.isError) return <ErrorNotice error={task.error} title="Task not available" />
  const t = task.data
  const active = ACTIVE.has(t.status)

  return (
    <div className="max-w-5xl space-y-8">
      <PageHeader
        title={t.title}
        description={
          <span className="flex flex-wrap items-center gap-2">
            <StatusBadge status={t.status} />
            <span className="text-xs">
              Created {formatDate(t.created_at)}
              {t.domain ? ` · ${humanize(t.domain)}` : ''}
            </span>
          </span>
        }
        actions={
          active ? (
            <Button
              variant="secondary"
              disabled={cancel.isPending || workflow.data?.cancel_requested}
              onClick={() => {
                cancel.mutate()
              }}
            >
              {workflow.data?.cancel_requested ? 'Stopping…' : 'Cancel task'}
            </Button>
          ) : (
            <Button
              variant="secondary"
              onClick={() => {
                setShowRerun((v) => !v)
              }}
            >
              Run again
            </Button>
          )
        }
      />
      {cancel.isError ? <ErrorNotice error={cancel.error} title="Not cancelled" /> : null}

      {showRerun && !active ? (
        <section className="rounded border border-line p-4">
          <h2 className="mb-2 font-medium">Run this task again</h2>
          <p className="mb-2 text-sm text-muted">
            Planning starts over. New instructions replace the current ones; leave empty to keep
            them.
          </p>
          <TextArea
            aria-label="New instructions"
            maxLength={4000}
            value={rerunText}
            onChange={(e) => {
              setRerunText(e.target.value)
            }}
          />
          {rerun.isError ? <ErrorNotice error={rerun.error} title="Not started" /> : null}
          <Button
            className="mt-2"
            disabled={rerun.isPending}
            onClick={() => {
              rerun.mutate()
            }}
          >
            Start new run
          </Button>
        </section>
      ) : null}

      <section aria-label="Goal" className="text-sm">
        <h2 className="mb-1 font-medium">Goal</h2>
        <p className="whitespace-pre-wrap">{t.goal}</p>
        {t.instructions ? (
          <>
            <h2 className="mt-3 mb-1 font-medium">Instructions</h2>
            <p className="whitespace-pre-wrap">{t.instructions}</p>
          </>
        ) : null}
        {t.files.length > 0 ? (
          <p className="mt-3 text-muted">Files: {t.files.map((f) => f.original_name).join(', ')}</p>
        ) : null}
      </section>

      {approvals.data && approvals.data.items.length > 0 ? (
        <section aria-label="Waiting for you" className="space-y-3">
          <h2 className="text-lg font-semibold">Waiting for you</h2>
          {approvals.data.items.map((a) => (
            <ApprovalCard key={a.id} approval={a} />
          ))}
        </section>
      ) : null}

      {result.data ? (
        <section className="rounded border border-black p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="font-semibold">{result.data.report.title}</h2>
            <StatusBadge status={result.data.verification.status ?? 'NOT_VERIFIED'} />
          </div>
          <p className="mt-2 text-sm">{result.data.summary}</p>
          <Link className="mt-3 inline-block text-sm underline" to={`/results/${result.data.id}`}>
            {result.data.delivered ? 'Open the result' : 'Open the unverified draft'}
          </Link>
        </section>
      ) : null}

      {runs.data && runs.data.length > 1 ? (
        <label className="block text-sm">
          <span className="mr-2 font-medium">Run</span>
          <select
            className="rounded border border-line px-2 py-1"
            value={workflowId}
            onChange={(e) => {
              setRunId(e.target.value)
            }}
          >
            {runs.data.map((r) => (
              <option key={r.id} value={r.id}>
                Run {r.version_no} ({humanize(r.status)})
              </option>
            ))}
          </select>
        </label>
      ) : null}

      {!workflowId ? (
        <p className="text-sm text-muted">This task has not started a run yet.</p>
      ) : null}
      {workflow.isError ? <ErrorNotice error={workflow.error} /> : null}
      {workflow.data ? <WorkflowView workflow={workflow.data} /> : null}
      {workflowId ? <ActivityLog events={events} status={status} /> : null}
      {!isCurrent ? <p className="text-xs text-muted">Showing an earlier run.</p> : null}
    </div>
  )
}
