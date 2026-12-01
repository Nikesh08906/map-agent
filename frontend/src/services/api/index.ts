import { z } from 'zod'

import { apiFetch, apiRequest, errorFrom } from '../http'
import {
  agentSchema,
  approvalSchema,
  artifactSchema,
  exportSchema,
  fileSchema,
  page,
  resultSchema,
  resultSummarySchema,
  sessionSchema,
  supportedTypesSchema,
  taskSchema,
  taskSummarySchema,
  workflowSchema,
  workflowSummary,
  type Result,
} from './schemas'

export * from './schemas'

const query = (params: Record<string, string | number | boolean | null | undefined>) => {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') search.set(key, String(value))
  }
  const text = search.toString()
  return text ? `?${text}` : ''
}

// ---------------------------------------------------------------- files

export const listFiles = (params: { cursor?: string; q?: string; limit?: number } = {}) =>
  apiRequest(`/files${query(params)}`, page(fileSchema))
export const getFile = (id: string) => apiRequest(`/files/${id}`, fileSchema)
export const supportedTypes = () => apiRequest('/files/supported-types', supportedTypesSchema)
export const deleteFile = (id: string) => apiRequest(`/files/${id}`, z.null(), { method: 'DELETE' })

export function uploadFile(file: File) {
  const form = new FormData()
  form.append('file', file)
  return apiRequest('/files', fileSchema, { method: 'POST', body: form })
}

// ---------------------------------------------------------------- tasks

export interface NewTask {
  goal: string
  instructions?: string
  file_ids: string[]
  settings: { require_plan_approval: boolean; export_formats: string[] }
}

export const createTask = (body: NewTask) =>
  apiRequest('/tasks', taskSchema, { method: 'POST', json: body })
export const listTasks = (params: { cursor?: string; q?: string; status?: string } = {}) =>
  apiRequest(`/tasks${query(params)}`, page(taskSummarySchema))
export const getTask = (id: string) => apiRequest(`/tasks/${id}`, taskSchema)
export const cancelTask = (id: string) =>
  apiRequest(`/tasks/${id}/cancel`, taskSchema, { method: 'POST' })
export const rerunTask = (id: string, instructions?: string) =>
  apiRequest(`/tasks/${id}/rerun`, taskSchema, {
    method: 'POST',
    json: instructions === undefined ? {} : { instructions },
  })
export const deleteTask = (id: string) => apiRequest(`/tasks/${id}`, z.null(), { method: 'DELETE' })
export const taskWorkflows = (id: string) =>
  apiRequest(`/tasks/${id}/workflows`, z.array(workflowSummary))
/** The current run's result, or null while the report has not been written (404). */
export async function taskResult(id: string): Promise<Result | null> {
  const response = await apiFetch(`/tasks/${id}/result`)
  if (response.status === 404) return null
  if (!response.ok) throw await errorFrom(response)
  return resultSchema.parse(await response.json())
}

// ---------------------------------------------------------------- workflows

export const getWorkflow = (id: string) => apiRequest(`/workflows/${id}`, workflowSchema)

// ---------------------------------------------------------------- approvals

export const listApprovals = (params: { status?: string; task_id?: string; cursor?: string }) =>
  apiRequest(`/approvals${query(params)}`, page(approvalSchema))
export const decideApproval = (id: string, decision: 'APPROVE' | 'REJECT', comment?: string) =>
  apiRequest(`/approvals/${id}/decision`, approvalSchema, {
    method: 'POST',
    json: { decision, ...(comment ? { comment } : {}) },
  })

// ---------------------------------------------------------------- results

export const listResults = (params: { cursor?: string; include_undelivered?: boolean } = {}) =>
  apiRequest(`/results${query(params)}`, page(resultSummarySchema))
export const getResult = (id: string) => apiRequest(`/results/${id}`, resultSchema)
export const getArtifact = (id: string) => apiRequest(`/artifacts/${id}`, artifactSchema)
export const requestExport = (resultId: string, format: string) =>
  apiRequest('/exports', exportSchema, { method: 'POST', json: { result_id: resultId, format } })

/** Download through the API (auth header, not a URL token) and hand the file to the browser. */
export async function downloadArtifact(id: string, filename: string): Promise<void> {
  const response = await apiFetch(`/artifacts/${id}/download`, { headers: { Accept: '*/*' } })
  if (!response.ok) throw await errorFrom(response)
  const url = URL.createObjectURL(await response.blob())
  try {
    const link = document.createElement('a')
    link.href = url
    link.download = filename
    link.rel = 'noopener'
    document.body.append(link)
    link.click()
    link.remove()
  } finally {
    setTimeout(() => {
      URL.revokeObjectURL(url)
    }, 10_000)
  }
}

/** Text content of a small artifact, e.g. a chart SVG to show inline. */
export async function artifactText(id: string): Promise<string> {
  const response = await apiFetch(`/artifacts/${id}/download`, { headers: { Accept: '*/*' } })
  if (!response.ok) throw await errorFrom(response)
  return response.text()
}

// ---------------------------------------------------------------- agents, account

export const listAgents = () => apiRequest('/agents', z.object({ items: z.array(agentSchema) }))
export const listSessions = () => apiRequest('/auth/sessions', z.array(sessionSchema))
export const revokeSession = (id: string) =>
  apiRequest(`/auth/sessions/${id}`, z.null(), { method: 'DELETE' })
export const updateProfile = (displayName: string) =>
  apiRequest(
    '/users/me',
    z.object({ id: z.string(), email: z.string(), display_name: z.string() }),
    {
      method: 'PATCH',
      json: { display_name: displayName },
    },
  )
export const changePassword = (current: string, next: string) =>
  apiRequest('/users/me/password', z.null(), {
    method: 'POST',
    json: { current_password: current, new_password: next },
  })
