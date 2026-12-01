import { screen } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router'

import { routes } from '@/app/router'

import { jsonResponse, renderWithQuery } from './utils'

describe('App shell', () => {
  it('renders main navigation and an honest placeholder for unbuilt screens', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      jsonResponse({ status: 'ok', checks: { database: 'ok' } }),
    )
    const router = createMemoryRouter(routes, { initialEntries: ['/approvals'] })
    renderWithQuery(<RouterProvider router={router} />)

    const nav = screen.getByRole('navigation', { name: 'Main' })
    for (const label of [
      'New task',
      'Tasks',
      'Approvals',
      'Results',
      'Agents',
      'Knowledge',
      'Settings',
    ]) {
      expect(nav).toHaveTextContent(label)
    }
    expect(screen.getByRole('heading', { name: 'Approvals' })).toBeInTheDocument()
    expect(screen.getByText(/Not implemented yet/)).toBeInTheDocument()
    expect(await screen.findByText('Server ready')).toBeInTheDocument()
  })
})
