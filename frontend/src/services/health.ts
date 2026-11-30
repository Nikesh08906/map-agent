import { z } from 'zod'

import { apiRequest } from './http'

export const readinessSchema = z.object({
  status: z.enum(['ok', 'error']),
  checks: z.record(z.string(), z.enum(['ok', 'error'])),
})
export type Readiness = z.infer<typeof readinessSchema>

export function fetchReadiness(): Promise<Readiness> {
  // 503 still carries a valid readiness body describing which dependency is down.
  return apiRequest('/health/ready', readinessSchema, { acceptStatuses: [503] })
}
