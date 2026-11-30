import { levels } from '@/features/workflows/levels'
import { formatBytes, humanize } from '@/lib/format'
import { safeNext } from '@/lib/forms'
import type { WorkflowNode } from '@/services/api'

const node = (key: string, depends_on: string[] = []): WorkflowNode => ({
  id: key,
  key,
  role: 'DATA_ANALYSIS',
  objective: key,
  status: 'PENDING',
  depends_on,
  is_system: false,
  attempts: 0,
  max_attempts: 3,
  superseded: false,
  repair_round: 0,
  updated_at: '2026-11-30T10:00:00Z',
})

describe('helpers', () => {
  it('only allows same-app redirect targets', () => {
    expect(safeNext('/tasks/1?x=2')).toBe('/tasks/1?x=2')
    expect(safeNext('//evil.example')).toBe('/')
    expect(safeNext('/\\evil.example')).toBe('/')
    expect(safeNext('https://evil.example')).toBe('/')
    expect(safeNext(null)).toBe('/')
  })

  it('groups a plan into dependency stages', () => {
    const stages = levels([
      node('load'),
      node('chart', ['load']),
      node('analyse', ['load']),
      node('report', ['chart', 'analyse']),
    ])
    expect(stages.map((s) => s.map((n) => n.key))).toEqual([
      ['load'],
      ['chart', 'analyse'],
      ['report'],
    ])
  })

  it('formats sizes and labels', () => {
    expect(formatBytes(512)).toBe('512 B')
    expect(formatBytes(1536)).toBe('1.5 KB')
    expect(humanize('WAITING_FOR_APPROVAL')).toBe('Waiting for approval')
  })
})
