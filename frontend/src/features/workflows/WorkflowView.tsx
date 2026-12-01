import { StatusBadge } from '@/components/ui'
import { formatDate, humanize } from '@/lib/format'
import type { Workflow, WorkflowEvent } from '@/services/api'

import { levels } from './levels'
import type { StreamStatus } from './useWorkflowEvents'

export function WorkflowView({ workflow }: { workflow: Workflow }) {
  const visible = workflow.nodes.filter((n) => !n.superseded)
  const superseded = workflow.nodes.filter((n) => n.superseded)
  return (
    <section aria-label="Plan">
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <h2 className="text-lg font-semibold">Run {workflow.version_no}</h2>
        <StatusBadge status={workflow.status} />
        {workflow.repair_rounds > 0 ? (
          <span className="text-xs text-muted">
            {workflow.repair_rounds} repair round{workflow.repair_rounds > 1 ? 's' : ''}
          </span>
        ) : null}
      </div>
      {workflow.rationale ? <p className="mb-4 text-sm text-muted">{workflow.rationale}</p> : null}
      {workflow.failure_reason ? (
        <p className="mb-4 rounded border border-black px-3 py-2 text-sm">
          Stopped: {workflow.failure_reason}
        </p>
      ) : null}
      {visible.length === 0 ? (
        <p className="text-sm text-muted">The Manager agent is planning the steps.</p>
      ) : (
        <ol className="space-y-3">
          {levels(visible).map((level, index) => (
            <li key={index}>
              <p className="mb-1 text-xs text-muted">Stage {index + 1}</p>
              <ul className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
                {level.map((node) => (
                  <li key={node.id} className="rounded border border-line p-3">
                    <div className="flex items-start justify-between gap-2">
                      <p className="text-sm font-medium">{humanize(node.role)}</p>
                      <StatusBadge status={node.status} />
                    </div>
                    <p className="mt-1 text-sm break-words">{node.objective}</p>
                    <p className="mt-2 text-xs text-muted">
                      {node.key}
                      {node.attempts > 1
                        ? ` · attempt ${String(node.attempts)} of ${String(node.max_attempts)}`
                        : ''}
                      {node.repair_round > 0 ? ` · repair ${String(node.repair_round)}` : ''}
                    </p>
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </ol>
      )}
      {superseded.length > 0 ? (
        <details className="mt-4 text-sm">
          <summary className="cursor-pointer text-muted">
            {superseded.length} step{superseded.length > 1 ? 's' : ''} replaced by repairs
          </summary>
          <ul className="mt-2 space-y-1">
            {superseded.map((n) => (
              <li key={n.id} className="text-muted">
                {n.key}: {n.objective} ({humanize(n.status)})
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </section>
  )
}

const STREAM_LABEL: Record<StreamStatus, string> = {
  connecting: 'Connecting to live updates',
  live: 'Live',
  reconnecting: 'Reconnecting',
  ended: 'Run finished',
}

function describe(event: WorkflowEvent): string {
  const p = event.payload
  const text = (key: string) => (typeof p[key] === 'string' ? p[key] : '')
  switch (event.type) {
    case 'node.status':
      return `${text('key') || 'Step'} is now ${humanize(text('to') || 'updated')}`
    case 'workflow.status':
    case 'task.status':
      return `${event.type === 'task.status' ? 'Task' : 'Run'} is now ${humanize(text('to') || 'updated')}`
    case 'approval.requested':
      return text('kind') === 'PLAN'
        ? 'Waiting for you to approve the plan'
        : `Waiting for approval to use ${text('tool') || 'a tool'}`
    default:
      return humanize(event.type.replace('.', ' '))
  }
}

export function ActivityLog({ events, status }: { events: WorkflowEvent[]; status: StreamStatus }) {
  return (
    <section aria-label="Activity">
      <div className="mb-2 flex items-center justify-between">
        <h2 className="text-lg font-semibold">Activity</h2>
        <span role="status" className="text-xs text-muted">
          {STREAM_LABEL[status]}
        </span>
      </div>
      {events.length === 0 ? (
        <p className="text-sm text-muted">No events yet.</p>
      ) : (
        <ol className="max-h-96 space-y-1 overflow-y-auto text-sm">
          {[...events].reverse().map((event) => (
            <li key={event.id} className="flex gap-3 border-b border-line py-1">
              <time className="shrink-0 text-xs text-muted" dateTime={event.created_at}>
                {formatDate(event.created_at)}
              </time>
              <span className="break-words">{describe(event)}</span>
            </li>
          ))}
        </ol>
      )}
    </section>
  )
}
