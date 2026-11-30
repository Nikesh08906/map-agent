import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'

import { Button, ErrorNotice, StatusBadge, TextArea } from '@/components/ui'
import { formatDate, humanize } from '@/lib/format'
import { decideApproval, type Approval } from '@/services/api'

/** One approval request: what the agent wants to do, the risk, and approve or reject. */
export function ApprovalCard({
  approval,
  showTask = false,
}: {
  approval: Approval
  showTask?: boolean
}) {
  const queryClient = useQueryClient()
  const [comment, setComment] = useState('')
  const decide = useMutation({
    mutationFn: (decision: 'APPROVE' | 'REJECT') =>
      decideApproval(approval.id, decision, comment.trim() || undefined),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['approvals'] })
      void queryClient.invalidateQueries({ queryKey: ['task', approval.task_id] })
      void queryClient.invalidateQueries({ queryKey: ['workflow', approval.workflow_id] })
    },
  })
  const pending = approval.status === 'PENDING'
  const params = Object.entries(approval.params)

  return (
    <article className="rounded border border-black p-4" aria-label={approval.action_summary}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-xs text-muted">
            {approval.kind === 'PLAN'
              ? 'Plan approval'
              : `Tool: ${approval.tool_name ?? 'unknown'}`}
            {' · '}
            {humanize(approval.risk_level)} risk
          </p>
          <h3 className="mt-1 font-medium break-words">{approval.action_summary}</h3>
        </div>
        <StatusBadge status={approval.status} />
      </div>
      <p className="mt-2 text-sm">{approval.risk_description}</p>
      {params.length > 0 ? (
        <details className="mt-2 text-sm">
          <summary className="cursor-pointer text-muted">Details</summary>
          <pre className="mt-2 max-h-64 overflow-auto rounded bg-surface p-2 text-xs whitespace-pre-wrap">
            {JSON.stringify(approval.params, null, 2)}
          </pre>
        </details>
      ) : null}
      <p className="mt-2 text-xs text-muted">
        Requested {formatDate(approval.created_at)}
        {pending ? ` · expires ${formatDate(approval.expires_at)}` : ''}
        {showTask ? (
          <>
            {' · '}
            <Link className="underline" to={`/tasks/${approval.task_id}`}>
              Open task
            </Link>
          </>
        ) : null}
      </p>
      {approval.decision ? (
        <p className="mt-2 text-sm">
          {humanize(approval.decision.decision)}d {formatDate(approval.decision.decided_at)}
          {approval.decision.comment ? `: ${approval.decision.comment}` : ''}
        </p>
      ) : null}
      {pending ? (
        <div className="mt-3 space-y-2">
          <label className="block">
            <span className="sr-only">Comment</span>
            <TextArea
              placeholder="Optional comment"
              maxLength={2000}
              value={comment}
              onChange={(e) => {
                setComment(e.target.value)
              }}
            />
          </label>
          {decide.isError ? <ErrorNotice error={decide.error} title="Decision not saved" /> : null}
          <div className="flex gap-2">
            <Button
              disabled={decide.isPending}
              onClick={() => {
                decide.mutate('APPROVE')
              }}
            >
              Approve
            </Button>
            <Button
              variant="secondary"
              disabled={decide.isPending}
              onClick={() => {
                decide.mutate('REJECT')
              }}
            >
              Reject
            </Button>
          </div>
        </div>
      ) : null}
    </article>
  )
}
