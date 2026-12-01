import { z } from 'zod'

/** RFC 9457 problem+json body returned by the MAP API. */
export const problemSchema = z.object({
  type: z.string(),
  title: z.string(),
  status: z.number(),
  code: z.string(),
  detail: z.string().optional(),
  request_id: z.string().nullable().optional(),
  errors: z
    .array(z.object({ loc: z.array(z.union([z.string(), z.number()])), msg: z.string() }))
    .optional(),
})
export type Problem = z.infer<typeof problemSchema>

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly requestId: string | null

  constructor(status: number, code: string, message: string, requestId: string | null) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.requestId = requestId
  }
}

const API_BASE = '/api/v1'

function withDefaultHeaders(headers: HeadersInit | undefined): Headers {
  const merged = new Headers(headers)
  if (!merged.has('Accept')) merged.set('Accept', 'application/json')
  return merged
}

/**
 * The only place that talks to the network. Responses are validated against a Zod schema so the
 * UI never renders data whose shape it has not checked.
 */
export async function apiRequest<T>(
  path: string,
  schema: z.ZodType<T>,
  init: RequestInit & { acceptStatuses?: number[] } = {},
): Promise<T> {
  const { acceptStatuses = [], ...requestInit } = init
  let response: Response
  try {
    response = await fetch(API_BASE + path, {
      ...requestInit,
      headers: withDefaultHeaders(requestInit.headers),
      credentials: 'same-origin',
    })
  } catch {
    throw new ApiError(0, 'network_error', 'The MAP server could not be reached.', null)
  }
  const requestId = response.headers.get('X-Request-ID')
  const body: unknown = await response.json().catch(() => null)

  if (!response.ok && !acceptStatuses.includes(response.status)) {
    const problem = problemSchema.safeParse(body)
    if (problem.success) {
      throw new ApiError(
        problem.data.status,
        problem.data.code,
        problem.data.detail ?? problem.data.title,
        problem.data.request_id ?? requestId,
      )
    }
    throw new ApiError(
      response.status,
      'http_error',
      `Request failed (${response.status}).`,
      requestId,
    )
  }
  const parsed = schema.safeParse(body)
  if (!parsed.success) {
    throw new ApiError(
      response.status,
      'invalid_response',
      'The server sent an unexpected response.',
      requestId,
    )
  }
  return parsed.data
}
