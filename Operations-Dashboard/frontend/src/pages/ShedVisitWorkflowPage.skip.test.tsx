import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { HttpResponse, http } from 'msw'
import { renderWithProviders, loginAsToken } from '../test/testUtils'
import { server } from '../mocks/server'
import App from '../App'

function renderWorkflow(visitId: number) {
  return renderWithProviders(<App />, { route: `/shed-visits/${visitId}/workflow` })
}

const SKIP = /^skip test before$/i

describe('ShedVisitWorkflowPage — Skip Test Before', () => {
  it.each([
    ['token-admin', true],
    ['token-sup-shift', true],
    ['token-sup-m1hr', false],
    ['token-sup-ppio', false],
  ])('%s sees the Skip Test Before action: %s', async (token, visible) => {
    loginAsToken(token)
    renderWorkflow(700)
    await screen.findByRole('heading', { name: /loco 39126/i })
    if (visible) expect(await screen.findByRole('button', { name: SKIP })).toBeInTheDocument()
    else expect(screen.queryByRole('button', { name: SKIP })).not.toBeInTheDocument()
  })

  it('confirms with loco, visit, status and a required reason, then shows Skipped without a reload', async () => {
    loginAsToken('token-sup-shift')
    const user = userEvent.setup()
    renderWorkflow(700)

    await user.click(await screen.findByRole('button', { name: SKIP }))
    const dialog = screen.getByRole('dialog', { name: /skip test before/i })
    expect(dialog).toHaveTextContent('39126')
    expect(dialog).toHaveTextContent('#700')
    expect(within(dialog).getByText('Pending')).toBeInTheDocument()
    expect(dialog).toHaveTextContent(/audited/i)
    const confirm = within(dialog).getByRole('button', { name: /confirm skip/i })
    expect(confirm).toBeDisabled()                                   // reason is required
    await user.type(within(dialog).getByLabelText(/reason for skipping/i), '   ')
    expect(confirm).toBeDisabled()                                   // whitespace is not a reason
    await user.type(within(dialog).getByLabelText(/reason for skipping/i), 'Loco needed for traffic')
    await user.click(confirm)

    await waitFor(() => expect(screen.queryByRole('dialog', { name: /skip test before/i })).not.toBeInTheDocument())
    const list = document.querySelector('.stage-list') as HTMLElement
    expect(within(list).getAllByText('Skipped').length).toBeGreaterThan(0)
    expect(within(list).queryByText('Completed')).not.toBeInTheDocument()
    const note = screen.getAllByRole('note').find((n) => /skipped for this shed visit/i.test(n.textContent ?? ''))
    expect(note).toHaveTextContent(/skipped for this shed visit by Sam Shift.*Loco needed for traffic.*Test After is still required/)
    expect(screen.queryByRole('button', { name: SKIP })).not.toBeInTheDocument()
  })

  it('Cancel closes the dialog and skips nothing', async () => {
    loginAsToken('token-admin')
    const user = userEvent.setup()
    renderWorkflow(700)
    await user.click(await screen.findByRole('button', { name: SKIP }))
    await user.click(screen.getByRole('button', { name: /^cancel$/i }))
    expect(screen.queryByRole('dialog', { name: /skip test before/i })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: SKIP })).toBeInTheDocument()
  })

  it('shows the server refusal instead of ignoring it', async () => {
    server.use(
      http.post('/api/shed-visits/:visitId/stages/test-before/skip', () =>
        HttpResponse.json(
          { detail: { code: 'TEST_BEFORE_WORK_COMPLETE', message: 'Every required Test Before checksheet is already complete for this shed visit; complete Test Before instead of skipping it.' } },
          { status: 409 },
        ),
      ),
    )
    loginAsToken('token-admin')
    const user = userEvent.setup()
    renderWorkflow(700)
    await user.click(await screen.findByRole('button', { name: SKIP }))
    const dialog = screen.getByRole('dialog', { name: /skip test before/i })
    await user.type(within(dialog).getByLabelText(/reason for skipping/i), 'Urgent')
    await user.click(within(dialog).getByRole('button', { name: /confirm skip/i }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(/already complete/i)
    expect(screen.getByRole('dialog', { name: /skip test before/i })).toBeInTheDocument()
  })

  it('is not offered once the schedule has started or Test Before is no longer pending', async () => {
    for (const [status, started] of [['COMPLETED', null], ['SKIPPED', null], ['PENDING', '2026-08-31T06:00:00Z']] as const) {
      server.use(
        http.get('/api/shed-visits/:visitId/workflow', () =>
          HttpResponse.json({
            shed_visit_id: 700, loco_number: '39126', arrival_at: '2026-08-31T04:00:00Z',
            schedule_family: 'MINOR', schedule_variant: 'IA', status: 'IN_SHED', schedule_started_at: started,
            stages: [
              { id: 1, stage_type: 'TEST_BEFORE', stage_order: 1, status, started_at: null, started_by: null, completed_at: null, completed_by: null },
              { id: 2, stage_type: 'SCHEDULE_INSPECTION', stage_order: 2, status: 'PENDING', started_at: null, started_by: null, completed_at: null, completed_by: null },
              { id: 3, stage_type: 'TEST_AFTER', stage_order: 3, status: 'PENDING', started_at: null, started_by: null, completed_at: null, completed_by: null },
            ],
          }),
        ),
      )
      loginAsToken('token-admin')
      const { unmount } = renderWorkflow(700)
      await screen.findByRole('heading', { name: /loco 39126/i })
      expect(screen.queryByRole('button', { name: SKIP })).not.toBeInTheDocument()
      unmount()
    }
  })

  // Workflow v2 (migration 099): PPIO assignment IS the schedule start, so schedule_started_at is set from planning on.
  // The skip endpoint allows the skip until physical Schedule Completion; the action must follow the same rule.
  const v2 = (inspectionCompletedAt: string | null) =>
    server.use(
      http.get('/api/shed-visits/:visitId/workflow', () =>
        HttpResponse.json({
          shed_visit_id: 700, loco_number: '39126', arrival_at: '2026-08-31T04:00:00Z', workflow_version: 2,
          schedule_family: 'MINOR', schedule_variant: 'IA', status: 'IN_SHED',
          schedule_started_at: '2026-08-31T05:00:00Z', inspection_completed_at: inspectionCompletedAt,
          stages: [
            { id: 1, stage_type: 'TEST_BEFORE', stage_order: 1, status: 'PENDING', started_at: null, started_by: null, completed_at: null, completed_by: null },
            { id: 2, stage_type: 'SCHEDULE_INSPECTION', stage_order: 2, status: 'PENDING', started_at: null, started_by: null, completed_at: null, completed_by: null },
            { id: 3, stage_type: 'TEST_AFTER', stage_order: 3, status: 'PENDING', started_at: null, started_by: null, completed_at: null, completed_by: null },
          ],
        }),
      ),
    )

  it.each([
    ['token-admin', true],
    ['token-sup-shift', true],
    ['token-sup-m1hr', false],
    ['token-sup-ppio', false],
  ])('v2 planned (schedule started), not physically complete: %s sees Skip: %s', async (token, visible) => {
    v2(null)
    loginAsToken(token)
    renderWorkflow(700)
    await screen.findByRole('heading', { name: /loco 39126/i })
    if (visible) expect(await screen.findByRole('button', { name: SKIP })).toBeInTheDocument()
    else expect(screen.queryByRole('button', { name: SKIP })).not.toBeInTheDocument()
  })

  it('v2: not offered once physical Schedule Completion is recorded', async () => {
    v2('2026-08-31T09:00:00Z')
    loginAsToken('token-admin')
    renderWorkflow(700)
    await screen.findByRole('heading', { name: /loco 39126/i })
    expect(screen.queryByRole('button', { name: SKIP })).not.toBeInTheDocument()
  })
})
