import { screen } from '@testing-library/react'

import { ServerStatus } from '@/components/ui/ServerStatus'

import { jsonResponse, renderWithQuery } from './utils'

describe('ServerStatus', () => {
  it('shows ready when the backend reports ok', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      jsonResponse({ status: 'ok', checks: { database: 'ok' } }),
    )
    renderWithQuery(<ServerStatus />)
    expect(await screen.findByText('Server ready')).toBeInTheDocument()
  })

  it('names the failing dependency when degraded (HTTP 503)', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      jsonResponse({ status: 'error', checks: { database: 'error' } }, 503),
    )
    renderWithQuery(<ServerStatus />)
    expect(await screen.findByText('Server degraded: database')).toBeInTheDocument()
  })

  it('shows unreachable when the request fails', async () => {
    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('Failed to fetch'))
    renderWithQuery(<ServerStatus />)
    expect(await screen.findByText('Server unreachable')).toBeInTheDocument()
  })
})
