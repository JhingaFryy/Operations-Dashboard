import { describe, expect, it } from 'vitest'
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { HttpResponse, http } from 'msw'

import { server } from '../mocks/server'
import { istDateTimeInputs, setIstDateTime } from '../test/istDateTime'
import { ShedMovementPage } from './ShedMovementPage'
import { addShedVisit, EMPTY_TIMINGS } from '../mocks/fixtures'
import { loginAsToken, renderWithProviders } from '../test/testUtils'

/**
 * New shed workflow in the UI: Spare -> Schedule In Progress -> Ready -> Shed Out.
 *
 * Phase, its label and the offered actions are all server-derived; these tests assert the page
 * RENDERS what the server says rather than re-deriving anything, and that an action invalid for
 * the current phase is never offered.
 */

const ARRIVAL = '2026-09-01T08:32:00Z'

function seedVisit(overrides: Partial<Parameters<typeof addShedVisit>[0]> = {}) {
  return addShedVisit({
    loco_number: '39018',
    schedule_family: 'MINOR',
    schedule_variant: 'IA',
    arrival_condition: 'WORKING',
    arrival_at: ARRIVAL,
    status: 'IN_SHED',
    schedule_started_at: null,
    ready_at: null,
    departed_at: null,
    booking_total: 0,
    pending_booking_count: 0,
    timings: { ...EMPTY_TIMINGS, waiting_seconds: 2280, waiting_running: true },
    ...overrides,
  })
}

async function table() {
  return await screen.findByRole('table')
}

describe('Shed lifecycle phases', () => {
  it('a fresh Minor visit with Test Before incomplete offers no start - it says why', async () => {
    seedVisit()
    loginAsToken('token-admin')
    renderWithProviders(<ShedMovementPage />)

    const t = await table()
    expect(within(t).getByText('Spare IA')).toBeInTheDocument()
    expect(within(t).queryByRole('button', { name: 'Start Schedule' })).not.toBeInTheDocument()
    expect(within(t).queryByRole('button', { name: 'Start Schedule Inspection' })).not.toBeInTheDocument()
    expect(within(t).getByText('Test Before not complete')).toBeInTheDocument()
    expect(within(t).getByRole('button', { name: 'Check Test Before' })).toBeInTheDocument()
    expect(within(t).queryByRole('button', { name: 'Complete Schedule' })).not.toBeInTheDocument()
    expect(within(t).queryByRole('button', { name: 'Shed Out' })).not.toBeInTheDocument()
  })

  it('a fresh Major visit still offers Start Schedule', async () => {
    seedVisit({ loco_number: '39160', schedule_family: 'MAJOR', schedule_variant: 'IOH' })
    loginAsToken('token-admin')
    renderWithProviders(<ShedMovementPage />)

    const t = await table()
    expect(within(t).getByText('Spare IOH')).toBeInTheDocument()
    expect(within(t).getByRole('button', { name: 'Start Schedule' })).toBeInTheDocument()
  })

  it('a Minor visit whose Test Before is done offers Start Schedule Inspection and starts it', async () => {
    seedVisit({ test_before_satisfied: true })
    loginAsToken('token-admin')
    const user = userEvent.setup()
    renderWithProviders(<ShedMovementPage />)

    const t = await table()
    expect(within(t).queryByRole('button', { name: 'Start Schedule' })).not.toBeInTheDocument()
    await user.click(within(t).getByRole('button', { name: 'Start Schedule Inspection' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/test before is complete/i)).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Start Schedule Inspection' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(within(await table()).getByText('IA In Progress')).toBeInTheDocument()
    expect(await screen.findByText(/schedule inspection started for 39018/i)).toBeInTheDocument()
  })

  it('Check Test Before shows what is missing and no start button', async () => {
    seedVisit()
    loginAsToken('token-admin')
    const user = userEvent.setup()
    renderWithProviders(<ShedMovementPage />)

    await user.click(within(await table()).getByRole('button', { name: 'Check Test Before' }))
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByText(/outstanding: electric testing/i)).toBeInTheDocument()
    expect(within(dialog).getByRole('link', { name: /open the workflow details/i })).toBeInTheDocument()
    expect(within(dialog).queryByRole('button', { name: /start/i })).not.toBeInTheDocument()
  })

  it('Check Test Before offers the combined action when every Test Before checksheet is in', async () => {
    seedVisit({ test_before_evidence_ready: true })
    loginAsToken('token-admin')
    const user = userEvent.setup()
    renderWithProviders(<ShedMovementPage />)

    await user.click(within(await table()).getByRole('button', { name: 'Check Test Before' }))
    const dialog = await screen.findByRole('dialog')
    const confirm = await within(dialog).findByRole('button', { name: 'Complete Test Before & Start Schedule Inspection' })
    await user.click(confirm)

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(within(await table()).getByText('IA In Progress')).toBeInTheDocument()
    expect(await screen.findByText(/test before completed and schedule inspection started for 39018/i)).toBeInTheDocument()
  })

  it('shows Spare IOH for a Major visit - never "MAJOR IOH"', async () => {
    seedVisit({ loco_number: '39160', schedule_family: 'MAJOR', schedule_variant: 'IOH' })
    loginAsToken('token-admin')
    renderWithProviders(<ShedMovementPage />)

    const t = await table()
    expect(within(t).getByText('Spare IOH')).toBeInTheDocument()
    expect(within(t).queryByText(/MAJOR IOH/)).not.toBeInTheDocument()
  })

  it('an in-progress visit shows "<schedule> In Progress" and only Complete Schedule', async () => {
    seedVisit({ schedule_started_at: '2026-09-01T09:10:00Z' })
    loginAsToken('token-admin')
    renderWithProviders(<ShedMovementPage />)

    const t = await table()
    expect(within(t).getByText('IA In Progress')).toBeInTheDocument()
    expect(within(t).getByRole('button', { name: 'Complete Schedule' })).toBeInTheDocument()
    expect(within(t).queryByRole('button', { name: 'Start Schedule' })).not.toBeInTheDocument()
  })

  it('a completed visit shows Ready and only Shed Out', async () => {
    seedVisit({ schedule_started_at: '2026-09-01T09:10:00Z', ready_at: '2026-09-01T13:48:00Z', status: 'READY' })
    loginAsToken('token-admin')
    renderWithProviders(<ShedMovementPage />)

    const t = await table()
    expect(within(t).getByText('Ready')).toBeInTheDocument()
    expect(within(t).getByRole('button', { name: 'Shed Out' })).toBeInTheDocument()
    expect(within(t).queryByRole('button', { name: 'Complete Schedule' })).not.toBeInTheDocument()
  })

  it('Start Schedule opens a date/time dialog pre-filled with now, and advances the phase', async () => {
    seedVisit({ loco_number: '39160', schedule_family: 'MAJOR', schedule_variant: 'IOH' })
    loginAsToken('token-admin')
    const user = userEvent.setup()
    renderWithProviders(<ShedMovementPage />)

    const t = await table()
    await user.click(within(t).getByRole('button', { name: 'Start Schedule' }))

    const dialog = await screen.findByRole('dialog')
    const { date, time } = istDateTimeInputs(/schedule start date\/time/i, within(dialog))
    // Pre-filled with the current IST time on the 24-hour clock - the common case is one click.
    expect(date.value).toMatch(/^\d{4}-\d{2}-\d{2}$/)
    expect(time.value).toMatch(/^([01]\d|2[0-3]):[0-5]\d$/)

    await user.click(within(dialog).getByRole('button', { name: 'Start Schedule' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    const refreshed = await table()
    expect(within(refreshed).getByText('IOH In Progress')).toBeInTheDocument()
  })

  it('the timestamp stays editable before submitting', async () => {
    seedVisit({ loco_number: '39160', schedule_family: 'MAJOR', schedule_variant: 'IOH' })
    loginAsToken('token-admin')
    const user = userEvent.setup()
    renderWithProviders(<ShedMovementPage />)

    await user.click(within(await table()).getByRole('button', { name: 'Start Schedule' }))
    const dialog = await screen.findByRole('dialog')
    setIstDateTime(/schedule start date\/time/i, '2026-09-01T21:10', within(dialog))
    const { date, time } = istDateTimeInputs(/schedule start date\/time/i, within(dialog))
    expect(date).toHaveValue('2026-09-01')
    expect(time).toHaveValue('21:10')
  })

  it('Complete Schedule on a Minor visit completes the inspection, not Ready', async () => {
    seedVisit({ schedule_started_at: '2026-09-01T09:10:00Z' })
    loginAsToken('token-admin')
    const user = userEvent.setup()
    renderWithProviders(<ShedMovementPage />)

    await user.click(within(await table()).getByRole('button', { name: 'Complete Schedule' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/Test After comes next/)).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Complete Schedule' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    const refreshed = await table()
    expect(within(refreshed).getByText('IA Inspection Complete')).toBeInTheDocument()
    expect(within(refreshed).queryByText('Ready')).not.toBeInTheDocument()
    expect(within(refreshed).getByRole('button', { name: 'Mark Ready' })).toBeInTheDocument()
    expect(within(refreshed).queryByRole('button', { name: 'Shed Out' })).not.toBeInTheDocument()
    expect(await screen.findByText(/Test After is next/)).toBeInTheDocument()
  })

  it('Mark Ready advances an inspected Minor visit to Ready', async () => {
    seedVisit({ schedule_started_at: '2026-09-01T09:10:00Z', inspection_completed_at: '2026-09-01T13:48:00Z' })
    loginAsToken('token-admin')
    const user = userEvent.setup()
    renderWithProviders(<ShedMovementPage />)

    const t = await table()
    expect(within(t).queryByRole('button', { name: 'Complete Schedule' })).not.toBeInTheDocument()
    await user.click(within(t).getByRole('button', { name: 'Mark Ready' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/Test After must already be completed/)).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Mark Ready' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    const refreshed = await table()
    expect(within(refreshed).getByText('Ready')).toBeInTheDocument()
    expect(within(refreshed).getByRole('button', { name: 'Shed Out' })).toBeInTheDocument()
  })

  it('Complete Schedule on a Major visit still goes straight to Ready', async () => {
    seedVisit({ loco_number: '39160', schedule_family: 'MAJOR', schedule_variant: 'IOH', schedule_started_at: '2026-09-01T09:10:00Z' })
    loginAsToken('token-admin')
    const user = userEvent.setup()
    renderWithProviders(<ShedMovementPage />)

    await user.click(within(await table()).getByRole('button', { name: 'Complete Schedule' }))
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: 'Complete Schedule' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(within(await table()).getByText('Ready')).toBeInTheDocument()
  })

  it('surfaces a backend rejection instead of silently advancing the phase', async () => {
    // Already started; the mock backend rejects a second start with 409.
    const visit = seedVisit({ loco_number: '39160', schedule_family: 'MAJOR', schedule_variant: 'IOH' })
    loginAsToken('token-admin')
    const user = userEvent.setup()
    renderWithProviders(<ShedMovementPage />)

    await user.click(within(await table()).getByRole('button', { name: 'Start Schedule' }))
    // Simulate another operator having started it in the meantime.
    visit.schedule_started_at = '2026-09-01T09:10:00Z'

    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: 'Start Schedule' }))

    expect(await within(dialog).findByRole('alert')).toBeInTheDocument()
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  it('cancelling the dialog changes nothing', async () => {
    seedVisit({ loco_number: '39160', schedule_family: 'MAJOR', schedule_variant: 'IOH' })
    loginAsToken('token-admin')
    const user = userEvent.setup()
    renderWithProviders(<ShedMovementPage />)

    await user.click(within(await table()).getByRole('button', { name: 'Start Schedule' }))
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(within(await table()).getByText('Spare IOH')).toBeInTheDocument()
  })

  it('renders the phase-appropriate timing figure', async () => {
    seedVisit({
      schedule_started_at: '2026-09-01T09:10:00Z',
      timings: { ...EMPTY_TIMINGS, schedule_seconds: 8040, schedule_running: true },
    })
    loginAsToken('token-admin')
    renderWithProviders(<ShedMovementPage />)

    expect(within(await table()).getByText('Elapsed 2h 14m')).toBeInTheDocument()
  })
})

describe('Shed Movement — a visit with only half its inspection start recorded', () => {
  it('"IA In Progress" with the stage never started offers Record Missing Inspection Start, sending the recorded start', async () => {
    const visit = seedVisit({ schedule_started_at: '2026-10-06T02:30:00Z', test_before_satisfied: true })
    // As GET /api/shed-visits/current returns such a visit (services/schedule_start_service).
    visit.available_actions = ['START_SCHEDULE', 'COMPLETE_SCHEDULE']
    visit.schedule_start = {
      state: 'READY_TO_START', action: 'START_SCHEDULE_INSPECTION', action_label: 'Record Missing Inspection Start',
      blockers: [], fills: 'SCHEDULE_INSPECTION_STAGE', existing_start_at: '2026-10-06T02:30:00Z',
    }
    let sent: string | null = null
    server.use(
      http.get('/api/shed-visits/:id/schedule-start', () =>
        HttpResponse.json({
          ...visit.schedule_start, shed_visit_id: visit.id, applicable: true, evidence_checked: false, missing_checksheets: [],
          test_before_status: 'COMPLETED', test_before_completed_at: null, test_before_skipped_at: null,
          schedule_inspection_status: 'PENDING', schedule_inspection_started_at: null,
          schedule_started_at: '2026-10-06T02:30:00Z', operational_phase: 'SCHEDULE_IN_PROGRESS', display_label: 'IA In Progress',
        }),
      ),
      http.post('/api/shed-visits/:id/schedule-start', async ({ request }) => {
        sent = ((await request.json()) as { started_at: string }).started_at
        visit.available_actions = ['COMPLETE_SCHEDULE']
        visit.schedule_start = { state: 'STARTED', action: null, action_label: null, blockers: [] }
        return HttpResponse.json({ outcome: 'STARTED', test_before_completed: false, readiness: {} })
      }),
    )
    loginAsToken('token-admin')
    const user = userEvent.setup()
    renderWithProviders(<ShedMovementPage />)

    const t = await table()
    expect(within(t).getByText('IA In Progress')).toBeInTheDocument()
    await user.click(within(t).getByRole('button', { name: 'Record Missing Inspection Start' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).queryByLabelText(/start date and time/i)).not.toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Record Missing Inspection Start' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(sent).toBe('2026-10-06T02:30:00Z')
    expect(within(await table()).queryByRole('button', { name: 'Record Missing Inspection Start' })).not.toBeInTheDocument()
  })
})
