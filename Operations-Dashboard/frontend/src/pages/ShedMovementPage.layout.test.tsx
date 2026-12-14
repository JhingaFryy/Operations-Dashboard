import { describe, expect, it } from 'vitest'
import { screen, within } from '@testing-library/react'
import { HttpResponse, http } from 'msw'

import { ShedMovementPage } from './ShedMovementPage'
import { server } from '../mocks/server'
import { loginAsToken, renderWithProviders } from '../test/testUtils'
import type { CurrentShedVisit, ScheduleStartSummary } from '../types'

/**
 * The register's Actions column: a visible heading, and per row ONE vertical container - the
 * status message (when there is one) above the buttons - instead of every control side by side on
 * one unwrappable line (which pushed Open Workflow past the panel's edge). Arrival is two lines,
 * IST date over 24-hour IST time. Presentation only: which actions appear is unchanged.
 */

const timings = { waiting_seconds: 9000, waiting_running: true, schedule_seconds: 8040, schedule_running: true,
  ready_delay_seconds: null, ready_delay_running: false, total_seconds: null, total_running: false }
const ss = (state: ScheduleStartSummary['state'], label: string | null = null, extra: Partial<ScheduleStartSummary> = {}) =>
  ({ state, action: label ? 'START_SCHEDULE_INSPECTION' : null, action_label: label, blockers: [], ...extra }) as ScheduleStartSummary
const visit = (id: number, loco: string, o: Partial<CurrentShedVisit>): CurrentShedVisit => ({
  id, loco_number: loco, schedule_family: 'MINOR', schedule_variant: 'IA', arrival_condition: 'WORKING',
  arrival_at: '2026-10-23T04:30:00Z', status: 'IN_SHED', schedule_started_at: null, inspection_completed_at: null,
  ready_at: null, departed_at: null, operational_phase: 'SPARE', display_label: 'Spare IA', available_actions: [],
  timings, booking_total: 4, pending_booking_count: 0, schedule_start: null, ...o })

const VISITS: CurrentShedVisit[] = [
  // 18:30Z = 00:00 IST on the next calendar day
  visit(114, '43793', { arrival_at: '2026-10-22T18:30:00Z', schedule_start: ss('TEST_BEFORE_INCOMPLETE') }),
  visit(113, '41642', { arrival_at: '2026-10-23T06:30:00Z', available_actions: ['START_SCHEDULE'],
    schedule_start: ss('READY_TO_START', 'Start Schedule Inspection') }),
  visit(112, '30634', { arrival_at: '2026-10-23T08:35:00Z', operational_phase: 'SCHEDULE_IN_PROGRESS', display_label: 'IA In Progress',
    available_actions: ['START_SCHEDULE', 'COMPLETE_SCHEDULE'],
    schedule_start: ss('READY_TO_START', 'Record Missing Inspection Start', { fills: 'SCHEDULE_INSPECTION_STAGE' }) }),
  visit(110, '31102', { operational_phase: 'INSPECTION_COMPLETED', display_label: 'IA Inspection Completed',
    available_actions: ['MARK_READY'], schedule_start: ss('STARTED') }),
  visit(108, '39160', { schedule_family: 'MAJOR', schedule_variant: 'IOH', display_label: 'Spare IOH', available_actions: ['START_SCHEDULE'] }),
  visit(105, '28890', { arrival_at: '2026-10-22T20:45:00Z', schedule_start: ss('STARTED') }),
]

function useVisits() {
  server.use(http.get('/api/shed-visits/current', () => HttpResponse.json(VISITS)))
}

async function rowFor(loco: string): Promise<HTMLElement> {
  return (await screen.findByText(loco)).closest('tr') as HTMLElement
}

function actionsOf(row: HTMLElement): HTMLElement {
  return row.querySelector('td:last-child .shed-row-actions') as HTMLElement
}

describe('Shed Movement register layout', () => {
  it('labels the last column "Actions" visibly', async () => {
    loginAsToken('token-admin')
    useVisits()
    renderWithProviders(<ShedMovementPage />)

    const header = await screen.findByRole('columnheader', { name: 'Actions' })
    expect(header).not.toHaveClass('visually-hidden')
    expect(header.querySelector('.visually-hidden')).toBeNull()
  })

  it('shows arrival as an IST date over a 24-hour IST time, including the date crossing at IST midnight', async () => {
    loginAsToken('token-admin')
    useVisits()
    renderWithProviders(<ShedMovementPage />)

    const midnight = (await rowFor('43793')).querySelector('time.cell-datetime') as HTMLElement
    expect([...midnight.querySelectorAll('span')].map((s) => s.textContent)).toEqual(['23 Oct 2026', '00:00 IST'])
    expect(midnight).toHaveAttribute('dateTime', '2026-10-22T18:30:00Z')

    const noon = (await rowFor('41642')).querySelector('time.cell-datetime') as HTMLElement
    expect(noon.textContent).toBe('23 Oct 2026 12:00 IST')
    const afternoon = (await rowFor('30634')).querySelector('time.cell-datetime') as HTMLElement
    expect(afternoon.textContent).toBe('23 Oct 2026 14:05 IST')
    const nextDay = (await rowFor('28890')).querySelector('time.cell-datetime') as HTMLElement
    expect(nextDay.textContent).toBe('23 Oct 2026 02:15 IST')
    expect(document.querySelector('.shed-visits-table')!.textContent).not.toMatch(/\b(AM|PM)\b/)
  })

  it('Test Before incomplete: the status message sits above Check Test Before and Open Workflow, in one container', async () => {
    loginAsToken('token-admin')
    useVisits()
    renderWithProviders(<ShedMovementPage />)

    const actions = actionsOf(await rowFor('43793'))
    const status = within(actions).getByText('Test Before not complete')
    const check = within(actions).getByRole('button', { name: 'Check Test Before' })
    const open = within(actions).getByRole('link', { name: 'Open Workflow' })
    expect(status.compareDocumentPosition(check) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(check.compareDocumentPosition(open) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(open).toHaveAttribute('href', '/shed-visits/114/workflow')
  })

  it.each([
    ['41642', ['Start Schedule Inspection', 'Open Workflow']],
    ['30634', ['Record Missing Inspection Start', 'Complete Schedule', 'Open Workflow']],
    ['31102', ['Mark Ready', 'Open Workflow']],
    ['39160', ['Start Schedule', 'Open Workflow']],
    ['28890', ['Open Workflow']],
  ])('row %s offers exactly its actions, primary first, Open Workflow last, full labels', async (loco, labels) => {
    loginAsToken('token-admin')
    useVisits()
    renderWithProviders(<ShedMovementPage />)

    const actions = actionsOf(await rowFor(loco))
    const controls = [...actions.querySelectorAll('.shed-row-actions-buttons > :is(a, button)')]
    expect(controls.map((c) => c.textContent)).toEqual(labels)
    expect(actions.querySelector('.shed-row-actions-status')).toBeNull()
  })

  it('a Major visit opens its workflow page (production bug: it used to be a disabled button)', async () => {
    loginAsToken('token-admin')
    useVisits()
    renderWithProviders(<ShedMovementPage />)

    const actions = actionsOf(await rowFor('39160'))
    expect(within(actions).queryByRole('button', { name: 'Open Workflow' })).not.toBeInTheDocument()
    expect(within(actions).getByRole('link', { name: 'Open Workflow' }).getAttribute('href')).toMatch(/^\/shed-visits\/\d+\/workflow$/)
  })

  it('without movement capability, each row keeps its status and Open Workflow only', async () => {
    loginAsToken('token-sup-ppio')
    useVisits()
    renderWithProviders(<ShedMovementPage />)

    const blocked = actionsOf(await rowFor('43793'))
    expect(within(blocked).getByText('Test Before not complete')).toBeInTheDocument()
    expect(within(blocked).queryByRole('button', { name: 'Check Test Before' })).not.toBeInTheDocument()
    for (const loco of ['41642', '30634', '31102']) {
      const controls = [...actionsOf(await rowFor(loco)).querySelectorAll('a, button')]
      expect(controls.map((c) => c.textContent)).toEqual(['Open Workflow'])
    }
  })

  it('the table sits in a labelled, keyboard-focusable horizontal-scroll region', async () => {
    loginAsToken('token-admin')
    useVisits()
    renderWithProviders(<ShedMovementPage />)

    const region = await screen.findByRole('region', { name: 'Currently in shed' })
    expect(region).toHaveAttribute('tabindex', '0')
    expect(region).toHaveClass('table-scroll')
    expect(within(region).getByRole('table')).toBeInTheDocument()
  })
})
