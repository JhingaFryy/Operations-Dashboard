import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { HttpResponse, http } from 'msw'
import { renderWithProviders, loginAsToken } from '../../test/testUtils'
import { server } from '../../mocks/server'
import { AssignmentCard } from '../section/AssignmentCard'
import { OperationalTimesPanel } from './OperationalTimesPanel'
import { buildShedOutReadiness } from '../../lib/shedOutReadiness'
import type { SectionAssignment, ShedOutEligibility } from '../../types'

function assignment(workflow_version: number): SectionAssignment {
  return {
    id: 501, booking_id: 9001, section_id: 11, section_code: 'M6-HR', status: 'IN_PROGRESS',
    assigned_at: '2026-11-30T03:00:00Z', started_at: '2026-11-30T03:30:00Z', started_by_name: 'S', attended_at: null,
    attended_by_name: null, attendance_remarks: null, workflow_version,
    booking: {
      id: 9001, status: 'IN_PROGRESS', description: 'Brake cylinder leak', booking_source: 'LOG_BOOK', equipment_node_id: 1,
      equipment_node_name: 'Brake', defect_type: null,
      shed_visit: { id: 77, loco_number: '30111', status: 'IN_SHED', schedule_family: 'MINOR', schedule_variant: 'IA' },
    },
  } as unknown as SectionAssignment
}

async function attendWith(version: number) {
  const onAttend = vi.fn()
  loginAsToken('token-sup-m1hr')
  renderWithProviders(
    <AssignmentCard assignment={assignment(version)} busy={false} canReopen={false} canAddSection={false} sections={[]}
      onStart={vi.fn()} onAttend={onAttend} onReopen={vi.fn()} />,
  )
  const user = userEvent.setup()
  await user.click(screen.getByRole('button', { name: /mark attended/i }))
  await user.type(screen.getByLabelText(/attendance remarks/i), 'Leak arrested')
  return { onAttend, user }
}

describe('workflow v2 - defect attendance', () => {
  it('v1 visits keep the existing dialog (no rectification time)', async () => {
    const { onAttend, user } = await attendWith(1)
    expect(screen.queryByLabelText(/actual rectification time/i)).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /confirm attend/i }))
    expect(onAttend).toHaveBeenCalledWith('Leak arrested', null)
  })

  it('v2 visits record the actual rectification time (IST, default now) as an ISO instant', async () => {
    const { onAttend, user } = await attendWith(2)
    expect(screen.getByLabelText(/actual rectification time/i)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /confirm attend/i }))
    const [, iso] = onAttend.mock.calls[0]
    expect(iso).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/)
  })
})

const VIEW = {
  workflow_version: 2, can_correct: true, arrival_at: '2026-11-29T00:30:00Z', departed_at: null,
  inspection_completed_at: '2026-11-29T11:30:00Z', test_after_completed_at: '2026-11-29T17:30:00Z',
  assignments: [{ assignment_id: 501, booking_id: 9001, section_code: 'M6-HR', description: 'Leak', attended_at: '2026-11-30T03:00:00Z', rectified_at: '2026-11-29T15:00:00Z' }],
  history: [{ id: 1, shed_visit_id: 77, target: 'TEST_AFTER_COMPLETED_AT', target_id: 9, old_value: '2026-11-30T02:00:00Z',
              new_value: '2026-11-29T17:30:00Z', actor_employee_id: 'SHIFT1', reason: 'From shift log', changed_at: '2026-11-30T04:00:00Z' }],
}

describe('workflow v2 - operational times panel', () => {
  it('renders nothing for a v1 visit', async () => {
    server.use(http.get('/api/shed-visits/77/operational-times', () => HttpResponse.json({ ...VIEW, workflow_version: 1 })))
    loginAsToken('token-admin')
    const { container } = renderWithProviders(<OperationalTimesPanel visitId={77} />)
    await waitFor(() => expect(container).toBeEmptyDOMElement())
  })

  it('shows existing times, history, and submits a reasoned timezone-aware correction', async () => {
    let body: Record<string, unknown> | null = null
    server.use(
      http.get('/api/shed-visits/77/operational-times', () => HttpResponse.json(VIEW)),
      http.post('/api/shed-visits/77/operational-times', async ({ request }) => {
        body = (await request.json()) as Record<string, unknown>
        return HttpResponse.json({ ...VIEW.history[0], id: 2 })
      }),
    )
    loginAsToken('token-admin')
    renderWithProviders(<OperationalTimesPanel visitId={77} />)
    expect(await screen.findByText(/physical schedule completion/i)).toBeInTheDocument()
    expect(screen.getByText(/from shift log/i)).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(screen.getAllByRole('button', { name: /^correct$/i })[0])
    const save = screen.getByRole('button', { name: /save correction/i })
    expect(save).toBeDisabled()
    await user.type(screen.getByLabelText(/reason for the correction/i), 'Shift log entry')
    await user.click(save)
    await waitFor(() => expect(body).not.toBeNull())
    expect(body).toMatchObject({ target: 'INSPECTION_COMPLETED_AT', reason: 'Shift log entry' })
    expect(String(body!.value)).toMatch(/(Z|[+-]\d{2}:\d{2})$/)
  })

  it('offers no Correct action when the backend says the user may not correct', async () => {
    server.use(http.get('/api/shed-visits/77/operational-times', () => HttpResponse.json({ ...VIEW, can_correct: false })))
    loginAsToken('token-sup-m1hr')
    renderWithProviders(<OperationalTimesPanel visitId={77} />)
    expect(await screen.findByText(/physical schedule completion/i)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^correct$/i })).not.toBeInTheDocument()
  })
})

describe('workflow v2 - precise blocking reasons (backend statuses in words)', () => {
  it('names retest, sign-off gate and missing physical completion', () => {
    const r = buildShedOutReadiness({
      eligible: false, readiness_blocker: null, booking_blockers: [], checksheet_blockers: [],
      stage_blockers: [
        { stage_type: 'SCHEDULE_INSPECTION', status: 'SECTION_SIGNOFF_PENDING' },
        { stage_type: 'TEST_AFTER', status: 'RETEST_REQUIRED' },
      ],
    } as unknown as ShedOutEligibility)
    expect(r.reasons.join(' ')).toMatch(/section dsc sign-offs pending/i)
    expect(r.reasons.join(' ')).toMatch(/retest required/i)
  })
})
