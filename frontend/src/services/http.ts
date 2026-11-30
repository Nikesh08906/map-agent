import { z } from 'zod'

import { session } from './session'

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

export const API_BASE = '/api/v1'

type RequestOptions = Omit<RequestInit, 'body'> & {
  acceptStatuses?: number[]
  /** Sent as JSON. */
  json?: unknown
  body?: BodyInit
  /** Set false for the auth endpoints themselves, so a 401 there never loops. */
  retryAuth?: boolean
}

let refreshing: Promise<boolean> | null = null
let refreshHandler: (() => Promise<boolean>) | null = null

/** The auth module registers how to refresh; one refresh is shared by concurrent 401s. */
export function setRefreshHandler(handler: () => Promise<boolean>): void {
  refreshHandler = handler
}

async function refreshOnce(): Promise<boolean> {
  if (!refreshHandler) return false
  refreshing ??= refreshHandler().finally(() => {
    refreshing = null
  })
  return refreshing
}

function buildHeaders(options: RequestOptions): Headers {
  const headers = new Headers(options.headers)
  if (!headers.has('Accept')) headers.set('Accept', 'application/json')
  if (options.json !== undefined) headers.set('Content-Type', 'application/json')
  const token = session.token()
  if (token && !headers.has('Authorization')) headers.set('Authorization', `Bearer ${token}`)
  return headers
}

/** fetch with auth, one transparent token refresh on 401, and network errors as ApiError. */
export async function apiFetch(path: string, options: RequestOptions = {}): Promise<Response> {
  const { json, retryAuth = true, ...rest } = options
  const init: RequestInit & { acceptStatuses?: number[] } = { ...rest }
  delete init.acceptStatuses
  const send = () =>
    fetch(API_BASE + path, {
      ...init,
      body: json !== undefined ? JSON.stringify(json) : init.body,
      headers: buildHeaders(options),
      credentials: 'same-origin',
    })
  let response: Response
  try {
    response = await send()
    if (response.status === 401 && retryAuth && (await refreshOnce())) response = await send()
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new ApiError(0, 'network_error', 'The MAP server could not be reached.', null)
  }
  return response
}

export async function errorFrom(response: Response): Promise<ApiError> {
  const requestId = response.headers.get('X-Request-ID')
  const body: unknown = await response.json().catch(() => null)
  const problem = problemSchema.safeParse(body)
  if (problem.success) {
    return new ApiError(
      problem.data.status,
      problem.data.code,
      problem.data.detail ?? problem.data.title,
      problem.data.request_id ?? requestId,
    )
  }
  return new ApiError(
    response.status,
    'http_error',
    `Request failed (${response.status}).`,
    requestId,
  )
}

/**
 * The only place that reads API JSON. Responses are validated against a Zod schema so the UI
 * never renders data whose shape it has not checked. 204 responses parse as ``null``.
 */
export async function apiRequest<T>(
  path: string,
  schema: z.ZodType<T>,
  options: RequestOptions = {},
): Promise<T> {
  const { acceptStatuses = [] } = options
  const response = await apiFetch(path, options)
  if (!response.ok && !acceptStatuses.includes(response.status)) throw await errorFrom(response)
  const requestId = response.headers.get('X-Request-ID')
  const body: unknown = response.status === 204 ? null : await response.json().catch(() => null)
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
