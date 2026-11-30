import { z } from 'zod'

import { ApiError, apiRequest } from '@/services/http'

import { jsonResponse } from './utils'

const schema = z.object({ value: z.number() })

describe('apiRequest', () => {
  it('returns schema-validated data', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(jsonResponse({ value: 3 }))
    await expect(apiRequest('/x', schema)).resolves.toEqual({ value: 3 })
  })

  it('turns problem+json into an ApiError with code and request id', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      jsonResponse(
        {
          type: 't',
          title: 'Not found',
          status: 404,
          code: 'not_found',
          detail: 'Nope',
          request_id: 'r-1',
        },
        404,
      ),
    )
    const error = await apiRequest('/x', schema).catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({
      status: 404,
      code: 'not_found',
      message: 'Nope',
      requestId: 'r-1',
    })
  })

  it('rejects responses that do not match the schema', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(jsonResponse({ value: 'three' }))
    await expect(apiRequest('/x', schema)).rejects.toMatchObject({ code: 'invalid_response' })
  })

  it('reports network failures without leaking internals', async () => {
    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('Failed to fetch'))
    await expect(apiRequest('/x', schema)).rejects.toMatchObject({
      code: 'network_error',
      status: 0,
    })
  })
})
