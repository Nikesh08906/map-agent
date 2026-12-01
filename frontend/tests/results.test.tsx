import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider } from 'react-router'

import { routes } from '@/app/router'
import { session } from '@/services/session'

import { jsonResponse, mockApi, renderWithQuery, signedIn } from './utils'

afterEach(() => {
  session.set(null)
})

const NOW = '2026-11-30T10:00:00Z'

const result = {
  id: 'r1',
  task_id: 't1',
  workflow_id: 'w1',
  summary: 'Product B grew fastest.',
  delivered: true,
  verification: {
    status: 'PASS',
    round: 1,
    checks: [],
    criteria: [
      { criterion: 'Names three products', verdict: 'met', claims: ['C1'], reason: 'Listed.' },
    ],
    limitations: [],
  },
  report: {
    title: 'Sales growth report',
    verified: true,
    executive_summary: [{ text: 'Product B grew 40%.', claims: ['C1'] }],
    sections: [{ heading: 'Growth', paragraphs: [{ text: 'B leads.', claims: [] }], charts: [] }],
    recommendations: [],
    limitations: ['Only one year of data.'],
    sources: [
      {
        claim: 'C1',
        text: 'B grew 40%',
        confidence: 'verified',
        evidence: [
          { kind: 'url', ref: 'https://example.com/data', excerpt: null },
          { kind: 'url', ref: 'javascript:alert(1)', excerpt: null },
        ],
      },
    ],
  },
  artifacts: [
    {
      id: 'art1',
      result_id: 'r1',
      kind: 'REPORT_PDF',
      filename: 'report.pdf',
      content_type: 'application/pdf',
      size_bytes: 4096,
      sha256: 'x',
      expires_at: null,
      created_at: NOW,
    },
  ],
  exports: [],
  created_at: NOW,
}

describe('Result view', () => {
  it('renders the structured report, links only http(s) evidence, and requests exports', async () => {
    const calls = mockApi({
      ...signedIn,
      'GET /results/r1': result,
      'POST /exports': () =>
        jsonResponse(
          {
            id: 'e1',
            result_id: 'r1',
            format: 'docx',
            status: 'PENDING',
            on_demand: true,
            artifact_ids: [],
            error: null,
            created_at: NOW,
            finished_at: null,
          },
          202,
        ),
    })
    const router = createMemoryRouter(routes, { initialEntries: ['/results/r1'] })
    renderWithQuery(<RouterProvider router={router} />)

    expect(await screen.findByRole('heading', { name: 'Sales growth report' })).toBeInTheDocument()
    expect(screen.getByText('Product B grew 40%.')).toBeInTheDocument()
    expect(screen.getByText('Only one year of data.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'https://example.com/data' })).toHaveAttribute(
      'rel',
      'noopener noreferrer nofollow',
    )
    expect(screen.queryByRole('link', { name: 'javascript:alert(1)' })).toBeNull()
    expect(screen.getByText('javascript:alert(1)')).toBeInTheDocument()
    expect(screen.getByText('report.pdf')).toBeInTheDocument()

    await userEvent.setup().click(screen.getByRole('button', { name: 'DOCX' }))
    await vi.waitFor(() => {
      expect(calls.find((c) => c.path === '/exports')?.body).toEqual({
        result_id: 'r1',
        format: 'docx',
      })
    })
  })
})
