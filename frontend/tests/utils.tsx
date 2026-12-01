import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import type { ReactElement } from 'react'

export function renderWithQuery(ui: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>)
}

export function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  })
}

export type Handler = (request: {
  url: URL
  init: RequestInit
  body: unknown
}) => Response | Promise<Response>

/**
 * A tiny fake MAP API: routes are "METHOD /path" (path without /api/v1, no query string).
 * Unmatched calls fail the test loudly. Returns the list of calls for assertions.
 */
export function mockApi(routes: Record<string, unknown>) {
  const calls: { method: string; path: string; url: URL; init: RequestInit; body: unknown }[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init = {}) => {
    const url = new URL(
      typeof input === 'string' ? input : input instanceof URL ? input.href : input.url,
      'http://localhost',
    )
    const method = (init.method ?? 'GET').toUpperCase()
    const path = url.pathname.replace(/^\/api\/v1/, '')
    const body: unknown =
      typeof init.body === 'string' ? (JSON.parse(init.body) as unknown) : init.body
    calls.push({ method, path, url, init, body })
    const route = routes[`${method} ${path}`]
    if (route === undefined) throw new Error(`Unexpected request ${method} ${path}`)
    if (typeof route === 'function') return (route as Handler)({ url, init, body })
    return jsonResponse(route)
  })
  return calls
}

export const signedIn = {
  'POST /auth/refresh': { access_token: 'token-1', expires_in: 900 },
  'GET /users/me': {
    id: 'u1',
    email: 'ada@example.com',
    display_name: 'Ada',
    is_admin: false,
    created_at: '2026-11-01T10:00:00Z',
  },
  'GET /health/ready': { status: 'ok', checks: { database: 'ok' } },
  'GET /approvals': { items: [], next_cursor: null },
}

export function sseResponse(text: string): Response {
  const bytes = new TextEncoder().encode(text)
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      // Split mid-line to exercise the parser's buffering.
      controller.enqueue(bytes.slice(0, 7))
      controller.enqueue(bytes.slice(7))
      controller.close()
    },
  })
  return new Response(stream, { headers: { 'Content-Type': 'text/event-stream' } })
}
