/**
 * Response shapes of the MAP API, checked at runtime (see ``apiRequest``). Field names follow
 * the backend's Pydantic models; docs/api/api-contracts.md describes each endpoint.
 */
import { z } from 'zod'

export const page = <T extends z.ZodType>(item: T) =>
  z.object({ items: z.array(item), next_cursor: z.string().nullable() })

export const TASK_STATUSES = [
  'CREATED',
  'QUEUED',
  'RUNNING',
  'WAITING_FOR_APPROVAL',
  'COMPLETED',
  'FAILED',
  'CANCELLED',
] as const
export const taskStatus = z.enum(TASK_STATUSES)
export type TaskStatus = z.infer<typeof taskStatus>

export const fileSchema = z.object({
  id: z.string(),
  original_name: z.string(),
  content_type: z.string(),
  detected_type: z.string().nullable(),
  size_bytes: z.number(),
  status: z.string(),
  scan_status: z.string(),
  error: z.object({ code: z.string(), message: z.string() }).nullable(),
  created_at: z.string(),
})
export type MapFile = z.infer<typeof fileSchema>

export const supportedTypesSchema = z.object({
  max_file_bytes: z.number(),
  types: z.array(z.object({ type: z.string(), extensions: z.array(z.string()) })),
})

export const workflowSummary = z.object({
  id: z.string(),
  status: z.string(),
  version_no: z.number(),
})

export const taskSchema = z.object({
  id: z.string(),
  title: z.string(),
  goal: z.string(),
  instructions: z.string().nullable(),
  domain: z.string().nullable(),
  status: taskStatus,
  settings: z.object({
    require_plan_approval: z.boolean(),
    export_formats: z.array(z.string()),
  }),
  files: z.array(fileSchema),
  current_workflow: workflowSummary.nullable(),
  created_at: z.string(),
  updated_at: z.string(),
  completed_at: z.string().nullable(),
})
export type Task = z.infer<typeof taskSchema>

export const taskSummarySchema = z.object({
  id: z.string(),
  title: z.string(),
  status: taskStatus,
  domain: z.string().nullable(),
  created_at: z.string(),
  updated_at: z.string(),
  completed_at: z.string().nullable(),
})
export type TaskSummary = z.infer<typeof taskSummarySchema>

export const nodeSchema = z.object({
  id: z.string(),
  key: z.string(),
  role: z.string(),
  objective: z.string(),
  status: z.string(),
  depends_on: z.array(z.string()),
  is_system: z.boolean(),
  attempts: z.number(),
  max_attempts: z.number(),
  superseded: z.boolean(),
  repair_round: z.number(),
  updated_at: z.string(),
})
export type WorkflowNode = z.infer<typeof nodeSchema>

export const workflowSchema = z.object({
  id: z.string(),
  task_id: z.string(),
  version_no: z.number(),
  status: z.string(),
  domain: z.string().nullable(),
  rationale: z.string().nullable(),
  criteria: z.array(z.string()),
  nodes: z.array(nodeSchema),
  repair_rounds: z.number(),
  cancel_requested: z.boolean(),
  failure_reason: z.string().nullable(),
  usage_tokens: z.number(),
  started_at: z.string().nullable(),
  finished_at: z.string().nullable(),
  created_at: z.string(),
})
export type Workflow = z.infer<typeof workflowSchema>

export const eventSchema = z.object({
  type: z.string(),
  payload: z.record(z.string(), z.unknown()),
  created_at: z.string(),
})
export type WorkflowEvent = z.infer<typeof eventSchema> & { id: number }

export const approvalSchema = z.object({
  id: z.string(),
  task_id: z.string(),
  workflow_id: z.string(),
  node_id: z.string().nullable(),
  kind: z.enum(['PLAN', 'TOOL_ACTION']),
  tool_name: z.string().nullable(),
  action_summary: z.string(),
  params: z.record(z.string(), z.unknown()),
  risk_level: z.enum(['LOW', 'MEDIUM', 'HIGH']),
  risk_description: z.string(),
  status: z.string(),
  expires_at: z.string(),
  created_at: z.string(),
  decision: z
    .object({ decision: z.string(), comment: z.string().nullable(), decided_at: z.string() })
    .nullable(),
})
export type Approval = z.infer<typeof approvalSchema>

export const artifactSchema = z.object({
  id: z.string(),
  kind: z.string(),
  filename: z.string(),
  content_type: z.string(),
  size_bytes: z.number(),
  sha256: z.string(),
  expires_at: z.string().nullable(),
  created_at: z.string(),
})
export type Artifact = z.infer<typeof artifactSchema>

export const exportSchema = z.object({
  id: z.string(),
  result_id: z.string(),
  format: z.enum(['pdf', 'docx', 'csv', 'json']),
  status: z.enum(['PENDING', 'RUNNING', 'DONE', 'FAILED', 'EXPIRED']),
  on_demand: z.boolean(),
  artifact_ids: z.array(z.string()),
  error: z.string().nullable(),
  created_at: z.string(),
  finished_at: z.string().nullable(),
})
export type ExportJob = z.infer<typeof exportSchema>

const paragraph = z.object({ text: z.string(), claims: z.array(z.string()) })
export const reportSchema = z.object({
  title: z.string(),
  verified: z.boolean(),
  executive_summary: z.array(paragraph),
  sections: z.array(
    z.object({ heading: z.string(), paragraphs: z.array(paragraph), charts: z.array(z.string()) }),
  ),
  recommendations: z.array(paragraph),
  limitations: z.array(z.string()),
  sources: z.array(
    z.object({
      claim: z.string(),
      text: z.string(),
      confidence: z.string(),
      evidence: z.array(
        z.object({ kind: z.string(), ref: z.string(), excerpt: z.string().nullable().optional() }),
      ),
    }),
  ),
})
export type Report = z.infer<typeof reportSchema>

export const resultSchema = z.object({
  id: z.string(),
  task_id: z.string(),
  workflow_id: z.string(),
  summary: z.string(),
  delivered: z.boolean(),
  verification: z.object({
    status: z.string().nullable(),
    round: z.number().nullable(),
    checks: z.array(z.record(z.string(), z.unknown())),
    criteria: z.array(z.record(z.string(), z.unknown())),
    limitations: z.array(z.string()),
  }),
  report: reportSchema,
  artifacts: z.array(artifactSchema),
  exports: z.array(exportSchema),
  created_at: z.string(),
})
export type Result = z.infer<typeof resultSchema>

export const resultSummarySchema = z.object({
  id: z.string(),
  task_id: z.string(),
  task_title: z.string(),
  title: z.string(),
  summary: z.string(),
  delivered: z.boolean(),
  verification_status: z.string().nullable(),
  created_at: z.string(),
})
export type ResultSummary = z.infer<typeof resultSummarySchema>

export const agentSchema = z.object({
  role: z.string(),
  name: z.string(),
  description: z.string(),
  version: z.string().nullable(),
  tools: z.array(z.string()),
  implemented: z.boolean(),
  available: z.boolean(),
  unavailable_reason: z.string().nullable(),
  models: z.array(z.string()),
})
export type Agent = z.infer<typeof agentSchema>

export const sessionSchema = z.object({
  id: z.string(),
  created_at: z.string(),
  last_used_at: z.string().nullable(),
  expires_at: z.string(),
  user_agent: z.string().nullable(),
  ip: z.string().nullable(),
  current: z.boolean(),
})
export type UserSession = z.infer<typeof sessionSchema>
