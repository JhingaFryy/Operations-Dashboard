import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'

import { server } from '../../mocks/server'
import { TestBeforeConflictPanel } from './TestBeforeConflictPanel'
import type { Workflow } from '../../types'

const base: Workflow = {
  shed_visit_id: 7, loco_number: '39127', arrival_at: '2026-11-26T02:30:00Z', schedule_family: 'MINOR',
  schedule_variant: 'IC', status: 'IN_SHED', stages: [], scope_version: 2, test_before_policy_conflict: true,
  test_before_conversion_skip: { eligible: true, enabled: false, reasons: [], revision: 2 },
}

describe('TestBeforeConflictPanel (PPIO Phase 2D)', () => {
  it('fails closed while the engineering exception is not enabled', () => {
    render(<TestBeforeConflictPanel workflow={base} mayRecordException onRecorded={() => {}} />)
    expect(screen.getByTestId('tb-policy-conflict')).toHaveTextContent(/stays blocked from Ready and Shed Out/)
    expect(screen.getByTestId('tb-exception-disabled')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /exception/i })).not.toBeInTheDocument()
  })

  it('is never offered to someone who may not record it', () => {
    const wf = { ...base, test_before_conversion_skip: { ...base.test_before_conversion_skip!, enabled: true } }
    render(<TestBeforeConflictPanel workflow={wf} mayRecordException={false} onRecorded={() => {}} />)
    expect(screen.queryByRole('button', { name: /exception/i })).not.toBeInTheDocument()
  })

  it('when enabled, requires reason and reference and sends the rendered scope version', async () => {
    let seen: { body: unknown; scope: string | null } | null = null
    server.use(http.post('/api/shed-visits/7/stages/test-before/conversion-skip', async ({ request }) => {
      seen = { body: await request.json(), scope: request.headers.get('X-Expected-Scope-Version') }
      return HttpResponse.json({ stage_type: 'TEST_BEFORE', status: 'SKIPPED' })
    }))
    const onRecorded = vi.fn()
    const wf = { ...base, test_before_conversion_skip: { ...base.test_before_conversion_skip!, enabled: true } }
    const user = userEvent.setup()
    render(<TestBeforeConflictPanel workflow={wf} mayRecordException onRecorded={onRecorded} />)
    await user.click(screen.getByRole('button', { name: /Record engineering-authorised exception/ }))
    await user.click(screen.getByRole('button', { name: 'Record exception' }))
    expect(screen.getByText(/at least 20 characters/)).toBeInTheDocument()
    await user.type(screen.getByLabelText(/^Reason/), 'Converted from Major after maintenance began')
    await user.click(screen.getByRole('button', { name: 'Record exception' }))
    expect(screen.getByText(/authorisation reference is required/)).toBeInTheDocument()
    await user.type(screen.getByLabelText(/Engineering authorisation reference/), 'ENG-2026-01')
    await user.click(screen.getByRole('button', { name: 'Record exception' }))
    await vi.waitFor(() => expect(onRecorded).toHaveBeenCalled())
    expect(seen).toEqual({ body: { reason: 'Converted from Major after maintenance began', engineering_authorization_reference: 'ENG-2026-01' }, scope: '2' })
  })
})
