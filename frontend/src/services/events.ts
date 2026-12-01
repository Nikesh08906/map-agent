/**
 * Live workflow events over Server-Sent Events, read with fetch so the request carries the
 * Authorization header (EventSource cannot set headers, and access tokens never go in URLs).
 * Reconnects with Last-Event-ID, so no event is lost or repeated across drops.
 */
import { apiFetch } from './http'
import { eventSchema, type WorkflowEvent } from './api/schemas'

export interface SseMessage {
  id: string | null
  event: string
  data: string
}

/** Incremental text/event-stream parser (WHATWG rules for the fields MAP uses). */
export class SseParser {
  private buffer = ''
  private data: string[] = []
  private event = ''
  private id: string | null = null
  retry: number | null = null

  push(chunk: string): SseMessage[] {
    this.buffer += chunk
    const out: SseMessage[] = []
    let index: number
    while ((index = this.buffer.search(/\r\n|\r|\n/)) >= 0) {
      const line = this.buffer.slice(0, index)
      const newline = this.buffer.startsWith('\r\n', index) ? 2 : 1
      this.buffer = this.buffer.slice(index + newline)
      if (line === '') {
        if (this.data.length) {
          out.push({ id: this.id, event: this.event || 'message', data: this.data.join('\n') })
        }
        this.data = []
        this.event = ''
        continue
      }
      if (line.startsWith(':')) continue
      const colon = line.indexOf(':')
      const field = colon < 0 ? line : line.slice(0, colon)
      let value = colon < 0 ? '' : line.slice(colon + 1)
      if (value.startsWith(' ')) value = value.slice(1)
      if (field === 'data') this.data.push(value)
      else if (field === 'event') this.event = value
      else if (field === 'id' && !value.includes('\0')) this.id = value
      else if (field === 'retry' && /^\d+$/.test(value)) this.retry = Number(value)
    }
    return out
  }
}

export interface StreamHandlers {
  onEvent: (event: WorkflowEvent) => void
  /** The server says the run has finished and no more events will come. */
  onEnd?: () => void
  onStatus?: (status: 'connecting' | 'live' | 'reconnecting') => void
}

/** Follow a workflow's events until it ends or ``signal`` aborts. Resolves when done. */
export async function followWorkflow(
  workflowId: string,
  after: number,
  handlers: StreamHandlers,
  signal: AbortSignal,
): Promise<void> {
  let lastId = after
  let delay = 2000
  let failures = 0
  while (!signal.aborted) {
    handlers.onStatus?.(failures ? 'reconnecting' : 'connecting')
    let outcome: 'ended' | 'closed' | 'gone' | 'error'
    try {
      const response = await apiFetch(`/workflows/${workflowId}/events/stream`, {
        headers: { Accept: 'text/event-stream', 'Last-Event-ID': String(lastId) },
        signal,
      })
      if (response.status === 404 || response.status === 403) outcome = 'gone'
      else if (!response.ok || !response.body) outcome = 'error'
      else {
        handlers.onStatus?.('live')
        failures = 0
        const parser = new SseParser()
        outcome = await readStream(response.body, parser, (id, data) => {
          if (id <= lastId) return
          lastId = id
          const parsed = eventSchema.safeParse(JSON.parse(data))
          if (parsed.success) handlers.onEvent({ ...parsed.data, id })
        })
        if (parser.retry !== null) delay = parser.retry
      }
    } catch {
      outcome = 'error'
    }
    if (outcome === 'gone' || isAborted(signal)) return
    if (outcome === 'ended') {
      handlers.onEnd?.()
      return
    }
    if (outcome === 'error') failures += 1
    // The server closes long streams on purpose (15 minutes); reconnect, backing off on errors.
    await sleep(Math.min(delay * 2 ** Math.max(0, failures - 1), 30_000), signal)
  }
}

async function readStream(
  body: ReadableStream<Uint8Array>,
  parser: SseParser,
  onMessage: (id: number, data: string) => void,
): Promise<'ended' | 'closed'> {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  for (;;) {
    const { value, done } = await reader.read()
    if (done) return 'closed'
    for (const message of parser.push(decoder.decode(value, { stream: true }))) {
      if (message.event === 'end') {
        await reader.cancel()
        return 'ended'
      }
      const id = Number(message.id)
      if (Number.isInteger(id)) onMessage(id, message.data)
    }
  }
}

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ms)
    signal.addEventListener(
      'abort',
      () => {
        clearTimeout(timer)
        resolve()
      },
      { once: true },
    )
  })
}

/** Read through a call so lint and TS do not treat the flag as narrowed by the loop guard. */
function isAborted(signal: AbortSignal): boolean {
  return signal.aborted
}
