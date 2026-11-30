import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'

import type { WorkflowEvent } from '@/services/api'
import { followWorkflow } from '@/services/events'

export type StreamStatus = 'connecting' | 'live' | 'reconnecting' | 'ended'

const MAX_EVENTS = 500

/**
 * Follows a workflow's event stream from the beginning (the server replays history), keeps the
 * latest events for the activity log, and refreshes the cached task, workflow, approvals and
 * result whenever an event says they changed. Events only trigger refetches: the screen always
 * shows server state, never state guessed from an event.
 */
export function useWorkflowEvents(workflowId: string | undefined, taskId: string) {
  const queryClient = useQueryClient()
  // Keyed by workflow, so switching runs never shows the previous run's events.
  const [feed, setFeed] = useState<{ id: string; events: WorkflowEvent[]; status: StreamStatus }>({
    id: '',
    events: [],
    status: 'connecting',
  })

  useEffect(() => {
    if (!workflowId) return
    const id = workflowId
    const update = (change: { event?: WorkflowEvent; status?: StreamStatus }) => {
      setFeed((current) => {
        const base =
          current.id === id ? current : { id, events: [], status: 'connecting' as StreamStatus }
        return {
          id,
          events: change.event ? [...base.events, change.event].slice(-MAX_EVENTS) : base.events,
          status: change.status ?? base.status,
        }
      })
    }
    const controller = new AbortController()
    let pending: ReturnType<typeof setTimeout> | null = null
    const dirty = new Set<string>()
    const flush = () => {
      pending = null
      for (const key of dirty) {
        if (key === 'workflow')
          void queryClient.invalidateQueries({ queryKey: ['workflow', workflowId] })
        if (key === 'task') {
          void queryClient.invalidateQueries({ queryKey: ['task', taskId] })
          void queryClient.invalidateQueries({ queryKey: ['tasks'] })
        }
        if (key === 'approvals') void queryClient.invalidateQueries({ queryKey: ['approvals'] })
        if (key === 'result')
          void queryClient.invalidateQueries({ queryKey: ['task-result', taskId] })
      }
      dirty.clear()
    }
    const touch = (...keys: string[]) => {
      for (const key of keys) dirty.add(key)
      pending ??= setTimeout(flush, 250)
    }

    void followWorkflow(
      workflowId,
      0,
      {
        onEvent: (event) => {
          update({ event })
          const family = event.type.split('.')[0]
          if (family === 'node' || family === 'plan' || family === 'repair') touch('workflow')
          else if (family === 'workflow' || family === 'task') touch('workflow', 'task', 'result')
          else if (family === 'approval') touch('approvals', 'workflow', 'task')
          else if (family === 'export') touch('result')
        },
        onEnd: () => {
          update({ status: 'ended' })
          touch('workflow', 'task', 'result', 'approvals')
        },
        onStatus: (status) => {
          update({ status })
        },
      },
      controller.signal,
    )
    return () => {
      controller.abort()
      if (pending) clearTimeout(pending)
    }
  }, [workflowId, taskId, queryClient])

  const current = feed.id === workflowId
  return {
    events: current ? feed.events : [],
    status: current ? feed.status : ('connecting' as StreamStatus),
  }
}
