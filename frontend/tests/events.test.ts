import { followWorkflow, SseParser } from '@/services/events'

import { mockApi, sseResponse } from './utils'

describe('SseParser', () => {
  it('buffers partial lines, skips comments, joins multi-line data and reads retry', () => {
    const parser = new SseParser()
    expect(parser.push('retry: 1500\n\n: keep-alive\n\nid: 4\nevent: node.st')).toEqual([])
    expect(parser.push('atus\ndata: {"a":\ndata: 1}\n\n')).toEqual([
      { id: '4', event: 'node.status', data: '{"a":\n1}' },
    ])
    expect(parser.retry).toBe(1500)
    expect(parser.push('event: end\r\ndata: {}\r\n\r\n')).toEqual([
      { id: '4', event: 'end', data: '{}' },
    ])
  })
})

describe('followWorkflow', () => {
  it('sends the token and Last-Event-ID, delivers new events once, and stops at end', async () => {
    const frame = (id: number, type: string) =>
      `id: ${String(id)}\nevent: ${type}\ndata: ${JSON.stringify({ type, payload: { to: 'RUNNING' }, created_at: '2026-11-30T10:00:00Z' })}\n\n`
    const calls = mockApi({
      'GET /workflows/w1/events/stream': () =>
        sseResponse(
          'retry: 2000\n\n' +
            frame(3, 'node.status') +
            frame(4, 'workflow.status') +
            'event: end\ndata: {}\n\n',
        ),
    })
    const seen: number[] = []
    const onEnd = vi.fn()
    await followWorkflow(
      'w1',
      3,
      { onEvent: (e) => seen.push(e.id), onEnd },
      new AbortController().signal,
    )
    expect(seen).toEqual([4]) // id 3 was already seen
    expect(onEnd).toHaveBeenCalledOnce()
    const headers = new Headers(calls[0]?.init.headers)
    expect(headers.get('Last-Event-ID')).toBe('3')
    expect(headers.get('Accept')).toBe('text/event-stream')
  })

  it('gives up quietly when the run is not visible to the user', async () => {
    mockApi({
      'GET /workflows/w2/events/stream': () => new Response('{}', { status: 404 }),
    })
    const onEnd = vi.fn()
    await followWorkflow('w2', 0, { onEvent: vi.fn(), onEnd }, new AbortController().signal)
    expect(onEnd).not.toHaveBeenCalled()
  })
})
