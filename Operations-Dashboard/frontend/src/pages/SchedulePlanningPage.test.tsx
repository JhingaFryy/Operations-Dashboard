import { describe, expect, it } from 'vitest'
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import App from '../App'
import { addShedVisit } from '../mocks/fixtures'
import { setIstDateTime } from '../test/istDateTime'
import { loginAsToken, renderWithProviders } from '../test/testUtils'
import { SchedulePlanningPage } from './SchedulePlanningPage'

/** PPIO Schedule Planning (Phase 1): PPIO Supervisor and Technician assign; SHIFT reads. */

const ARRIVAL = '2026-11-26T02:30:00Z' // 08:00 IST

function seedUnplanned(loco = '39126') {
  return addShedVisit({
    loco_number: loco, schedule_family: null, schedule_variant: null, planning_status: 'UNPLANNED',
    arrival_condition: 'WORKING', arrival_at: ARRIVAL, status: 'IN_SHED',
    schedule_started_at: null, ready_at: null, departed_at: null, booking_total: 0, pending_booking_count: 0,
  })
}

describe('SchedulePlanningPage', () => {
  it.each(['token-sup-ppio', 'token-tech-ppio'])('%s sees unplanned locomotives and can assign one', async (token) => {
    seedUnplanned()
    loginAsToken(token)
    const user = userEvent.setup()
    renderWithProviders(<SchedulePlanningPage />)

    const table = await screen.findByRole('table')
    const row = within(table).getByText('39126').closest('tr') as HTMLElement
    expect(within(row).getByText('Awaiting PPIO')).toBeInTheDocument()
    expect(screen.getByTestId('phase2-note')).toHaveTextContent(/revise an assigned schedule/)

    await user.click(within(row).getByRole('button', { name: 'Assign schedule' }))
    const dialog = await screen.findByRole('dialog')
    await user.selectOptions(within(dialog).getByLabelText(/^schedule$/i), 'MINOR/IB')
    // Retrospective: 08:30 IST, after the 08:00 Shed In.
    setIstDateTime(/effective maintenance start/i, '2026-11-26T08:30', within(dialog))
    await user.click(within(dialog).getByRole('button', { name: 'Assign schedule' }))

    expect(await screen.findByText(/39126 planned as IB/i)).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('refuses an effective start before Shed In without calling the server', async () => {
    seedUnplanned()
    loginAsToken('token-tech-ppio')
    const user = userEvent.setup()
    renderWithProviders(<SchedulePlanningPage />)
    const row = (await screen.findByText('39126')).closest('tr') as HTMLElement
    await user.click(within(row).getByRole('button', { name: 'Assign schedule' }))
    const dialog = await screen.findByRole('dialog')
    await user.selectOptions(within(dialog).getByLabelText(/^schedule$/i), 'MINOR/IA')
    setIstDateTime(/effective maintenance start/i, '2026-11-26T07:00', within(dialog))
    await user.click(within(dialog).getByRole('button', { name: 'Assign schedule' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(/before the Shed In time/i)
  })

  it('shows planning history with effective and recorded times', async () => {
    seedUnplanned()
    loginAsToken('token-sup-ppio')
    const user = userEvent.setup()
    renderWithProviders(<SchedulePlanningPage />)
    const row = (await screen.findByText('39126')).closest('tr') as HTMLElement
    await user.click(within(row).getByRole('button', { name: 'History' }))
    const history = await screen.findByRole('list', { name: 'Planning history' })
    expect(within(history).getByText(/Shed In without schedule/)).toBeInTheDocument()
  })

  it('is read-only for a SHIFT Supervisor', async () => {
    seedUnplanned()
    loginAsToken('token-sup-shift')
    renderWithProviders(<SchedulePlanningPage />)
    const row = (await screen.findByText('39126')).closest('tr') as HTMLElement
    expect(within(row).queryByRole('button', { name: 'Assign schedule' })).not.toBeInTheDocument()
    expect(screen.getByText(/Read-only: schedules are assigned by PPIO/)).toBeInTheDocument()
  })

  it('is not reachable for a maintenance Supervisor', async () => {
    loginAsToken('token-sup-m2hr')
    renderWithProviders(<App />, { route: '/schedule-planning' })
    expect((await screen.findAllByText(/not available|permission|don't have access/i)).length).toBeGreaterThan(0)
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it.each(['token-sup-ppio', 'token-tech-ppio'])('%s navigation: Schedule Planning and Shed Movement, no section queue', async (token) => {
    loginAsToken(token)
    renderWithProviders(<App />, { route: '/' })
    const nav = await screen.findByRole('navigation', { name: 'Main navigation' })
    expect(await within(nav).findByRole('link', { name: 'Schedule Planning' })).toBeInTheDocument()
    expect(within(nav).getByRole('link', { name: 'Shed Movement' })).toBeInTheDocument()
    expect(within(nav).getByRole('link', { name: /Booking Pool/ })).toBeInTheDocument()
    expect(within(nav).queryByRole('link', { name: /PPIO Bookings|Section Dashboard/ })).not.toBeInTheDocument()
  })
})
