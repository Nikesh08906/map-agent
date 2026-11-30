import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider } from 'react-router'

import { routes } from '@/app/router'
import { session } from '@/services/session'

import {
  type Handler,
  jsonResponse,
  mockApi,
  renderWithQuery,
  signedIn,
  sseResponse,
} from './utils'

afterEach(() => {
  session.set(null)
})

const NOW = '2026-11-30T10:00:00Z'

const file = {
  id: 'f1',
  original_name: 'sales.csv',
  content_type: 'text/csv',
  detected_type: 'CSV',
  size_bytes: 2048,
  status: 'READY',
  scan_status: 'CLEAN',
  error: null,
  created_at: NOW,
}

const task = (status: string) => ({
  id: 't1',
  title: 'Sales growth',
  goal: 'Find the products with the fastest growth.',
  instructions: null,
  domain: 'sales',
  status,
  settings: { require_plan_approval: true, export_formats: ['pdf'] },
  files: [file],
  current_workflow: { id: 'w1', status: 'RUNNING', version_no: 1 },
  created_at: NOW,
  updated_at: NOW,
  completed_at: null,
})

const node = (key: string, status: string, depends_on: string[] = []) => ({
  id: `n-${key}`,
  key,
  role: 'DATA_ANALYSIS',
  objective: `Do ${key}`,
  status,
  depends_on,
  is_system: false,
  attempts: 1,
  max_attempts: 3,
  condition: null,
  superseded: false,
  repair_round: 0,
  updated_at: NOW,
})

const workflow = {
  id: 'w1',
  task_id: 't1',
  version_no: 1,
  status: 'WAITING_FOR_APPROVAL',
  domain: 'sales',
  rationale: 'Load the data, then analyse it.',
  criteria: ['Names three products'],
  nodes: [node('load', 'SUCCEEDED'), node('analyse', 'WAITING', ['load'])],
  repair_rounds: 0,
  cancel_requested: false,
  failure_reason: null,
  usage_tokens: 120,
  started_at: NOW,
  finished_at: null,
  created_at: NOW,
}

const approval = {
  id: 'a1',
  task_id: 't1',
  workflow_id: 'w1',
  node_id: 'n-analyse',
  kind: 'TOOL_ACTION',
  tool_name: 'web.fetch',
  action_summary: 'Fetch https://example.com/prices',
  params: { url: 'https://example.com/prices' },
  params_hash: 'abc',
  risk_level: 'MEDIUM',
  risk_description: 'Contacts an outside website.',
  status: 'PENDING',
  expires_at: NOW,
  created_at: NOW,
  decision: null,
}

function renderAt(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  renderWithQuery(<RouterProvider router={router} />)
  return router
}

describe('New task', () => {
  it('creates a task with the chosen files, formats and plan approval, then opens it', async () => {
    const calls = mockApi({
      ...signedIn,
      'GET /files': { items: [file], next_cursor: null },
      'POST /tasks': () => jsonResponse(task('QUEUED'), 201),
      'GET /tasks/t1': task('QUEUED'),
      'GET /tasks/t1/workflows': [],
      'GET /tasks/t1/result': () => jsonResponse({}, 404),
      'GET /workflows/w1': workflow,
      'GET /workflows/w1/events/stream': () => sseResponse('event: end\ndata: {}\n\n'),
    })
    const router = renderAt('/')
    const user = userEvent.setup()
    const start = await screen.findByRole('button', { name: 'Start task' })
    expect(start).toBeDisabled() // goal too short

    await user.type(screen.getByLabelText(/^Goal/), 'Find the products with the fastest growth.')
    await user.click(await screen.findByLabelText(/sales\.csv/))
    await user.click(screen.getByLabelText('Word'))
    await user.click(start)

    await screen.findByRole('heading', { name: 'Sales growth' })
    expect(router.state.location.pathname).toBe('/tasks/t1')
    expect(calls.find((c) => c.method === 'POST' && c.path === '/tasks')?.body).toEqual({
      goal: 'Find the products with the fastest growth.',
      file_ids: ['f1'],
      settings: { require_plan_approval: true, export_formats: ['pdf', 'docx'] },
    })
  })
})

describe('Task detail', () => {
  it('shows the plan by stage, live activity, and lets the user approve a tool action', async () => {
    const event = {
      type: 'approval.requested',
      payload: { kind: 'TOOL_ACTION', tool: 'web.fetch' },
      created_at: NOW,
    }
    const calls = mockApi({
      ...signedIn,
      'GET /tasks/t1': task('WAITING_FOR_APPROVAL'),
      'GET /tasks/t1/workflows': [{ id: 'w1', status: 'RUNNING', version_no: 1 }],
      'GET /tasks/t1/result': () => jsonResponse({}, 404),
      'GET /workflows/w1': workflow,
      'GET /approvals': (({ url }) =>
        jsonResponse({
          items: url.searchParams.get('task_id') ? [approval] : [],
          next_cursor: null,
        })) satisfies Handler,
      'GET /workflows/w1/events/stream': () =>
        sseResponse(
          `id: 1\nevent: approval.requested\ndata: ${JSON.stringify(event)}\n\nevent: end\ndata: {}\n\n`,
        ),
      'POST /approvals/a1/decision': {
        ...approval,
        status: 'APPROVED',
        decision: { decision: 'APPROVE', comment: 'ok', decided_at: NOW },
      },
    })
    renderAt('/tasks/t1')

    const plan = await screen.findByRole('region', { name: 'Plan' })
    expect(within(plan).getByText('Stage 1')).toBeInTheDocument()
    expect(within(plan).getByText('Do analyse')).toBeInTheDocument()
    expect(await screen.findByText('Waiting for approval to use web.fetch')).toBeInTheDocument()

    const card = await screen.findByRole('article', { name: 'Fetch https://example.com/prices' })
    const user = userEvent.setup()
    await user.type(within(card).getByPlaceholderText('Optional comment'), 'ok')
    await user.click(within(card).getByRole('button', { name: 'Approve' }))

    await vi.waitFor(() => {
      expect(calls.some((c) => c.path === '/approvals/a1/decision')).toBe(true)
    })
    expect(calls.find((c) => c.path === '/approvals/a1/decision')?.body).toEqual({
      decision: 'APPROVE',
      comment: 'ok',
    })
  })
})
