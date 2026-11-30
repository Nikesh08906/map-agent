import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider } from 'react-router'

import { routes } from '@/app/router'
import { session } from '@/services/session'

import { jsonResponse, mockApi, renderWithQuery, signedIn } from './utils'

function renderAt(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  renderWithQuery(<RouterProvider router={router} />)
  return router
}

afterEach(() => {
  session.set(null)
})

describe('App shell and sign-in', () => {
  it('restores the session from the refresh cookie and shows the navigation', async () => {
    mockApi({
      ...signedIn,
      'GET /agents': { items: [] },
    })
    renderAt('/agents')
    const nav = await screen.findByRole('navigation', { name: 'Main' })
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
    expect(screen.getByRole('heading', { name: 'Agents' })).toBeInTheDocument()
    expect(screen.getByText('Ada')).toBeInTheDocument()
    expect(await screen.findByText('Server ready')).toBeInTheDocument()
  })

  it('sends signed-out users to sign in and back to where they were going', async () => {
    const calls = mockApi({
      'POST /auth/refresh': () => jsonResponse({}, 401),
      'POST /auth/login': {
        access_token: 'token-2',
        expires_in: 900,
        user: signedIn['GET /users/me'],
      },
      'GET /health/ready': signedIn['GET /health/ready'],
      'GET /approvals': signedIn['GET /approvals'],
      'GET /agents': { items: [] },
    })
    const router = renderAt('/agents')
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expect(router.state.location.search).toBe('?next=%2Fagents')

    const user = userEvent.setup()
    await user.type(screen.getByLabelText('Email'), 'ada@example.com')
    await user.type(screen.getByLabelText('Password'), 'correct horse battery')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))

    expect(await screen.findByRole('heading', { name: 'Agents' })).toBeInTheDocument()
    const login = calls.find((c) => c.path === '/auth/login')
    expect(login?.body).toEqual({ email: 'ada@example.com', password: 'correct horse battery' })
    const agents = calls.find((c) => c.path === '/agents')
    expect(new Headers(agents?.init.headers).get('Authorization')).toBe('Bearer token-2')
    // The refresh call carries the CSRF header the API requires.
    const refresh = calls.find((c) => c.path === '/auth/refresh')
    expect(new Headers(refresh?.init.headers).get('X-Requested-With')).toBe('XMLHttpRequest')
  })
})
