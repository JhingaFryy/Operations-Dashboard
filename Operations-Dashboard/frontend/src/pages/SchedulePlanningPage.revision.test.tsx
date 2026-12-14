import { describe, expect, it } from 'vitest'
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { addShedVisit } from '../mocks/fixtures'
import { makeNextConfirmStale, revisionCalls } from '../mocks/handlers'
import { setIstDateTime } from '../test/istDateTime'
import { loginAsToken, renderWithProviders } from '../test/testUtils'
import { SchedulePlanningPage } from './SchedulePlanningPage'

/** PPIO Phase 2D: schedule revision - preview, mandatory reason, token confirmation, stale handling, history. */

const ARRIVAL = '2026-11-26T02:30:00Z' // 08:00 IST

function seedPlanned(opts: { family?: string; variant?: string; status?: string; started?: string | null } = {}) {
  return addShedVisit({
    loco_number: '39127', schedule_family: opts.family ?? 'MINOR', schedule_variant: opts.variant ?? 'IA',
    planning_status: 'PLANNED', arrival_condition: 'WORKING', arrival_at: ARRIVAL, status: opts.status ?? 'IN_SHED',
    schedule_started_at: opts.started ?? null, ready_at: null, departed_at: null, booking_total: 0, pending_booking_count: 0,
  })
}

async function openRevision(token = 'token-tech-ppio') {
  loginAsToken(token)
  const user = userEvent.setup()
  renderWithProviders(<SchedulePlanningPage />)
  await user.click(await screen.findByRole('button', { name: 'All in shed' }))
  const row = (await screen.findByText('39127')).closest('tr') as HTMLElement
  await user.click(within(row).getByRole('button', { name: 'Revise schedule' }))
  return { user, dialog: await screen.findByRole('dialog', { name: /Revise schedule/ }) }
}

describe('Schedule revision (PPIO Phase 2)', () => {
  it('previews the full maintenance impact and confirms with a mandatory reason', async () => {
    seedPlanned()
    const { user, dialog } = await openRevision()
    await user.selectOptions(within(dialog).getByLabelText(/^schedule$/i), 'MINOR/IC')
    await user.click(within(dialog).getByRole('button', { name: 'Preview impact' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(/reason is required/i)
    expect(revisionCalls.previews).toBe(0)

    await user.type(within(dialog).getByLabelText(/reason for the revision/i), 'Wrong schedule booked at planning')
    await user.click(within(dialog).getByRole('button', { name: 'Preview impact' }))
    const impact = await within(dialog).findByTestId('revision-impact')
    expect(impact).toHaveTextContent(/Scope revision IA → IC/)
    const counts = within(impact).getByTestId('revision-counts')
    expect(counts).toHaveTextContent('Common (carried forward): 1')
    expect(counts).toHaveTextContent('Incompatible (fresh checksheet required): 2')
    expect(counts).toHaveTextContent('New: 0')
    expect(counts).toHaveTextContent('Retired: 0')
    expect(within(impact).getByTestId('fresh-test-after')).toBeInTheDocument()
    const sections = within(impact).getByTestId('affected-sections')
    expect(sections).toHaveTextContent(/M8-HR:\s*Sign-off carried forward/)
    expect(sections).toHaveTextContent(/M7-HR:\s*Sign-off superseded - section must be signed again/)
    expect(within(impact).getByTestId('outstanding-defects')).toHaveTextContent(/Horn not working/)

    const confirm = within(dialog).getByRole('button', { name: 'Confirm revision' })
    expect(confirm).toBeDisabled()                                      // review acknowledgement required
    await user.click(within(dialog).getByRole('checkbox'))
    await user.click(confirm)
    expect(await screen.findByText(/39127: schedule revised to IC \(revision 2, scope v2\)/)).toBeInTheDocument()
    expect(revisionCalls.confirms).toBe(1)
  })

  it('refreshes a stale preview and requires confirmation again - never resubmits by itself', async () => {
    seedPlanned()
    const { user, dialog } = await openRevision('token-sup-ppio')
    await user.selectOptions(within(dialog).getByLabelText(/^schedule$/i), 'MINOR/IC')
    await user.type(within(dialog).getByLabelText(/reason for the revision/i), 'Wrong schedule booked at planning')
    await user.click(within(dialog).getByRole('button', { name: 'Preview impact' }))
    await within(dialog).findByTestId('revision-impact')
    await user.click(within(dialog).getByRole('checkbox'))
    makeNextConfirmStale()
    await user.click(within(dialog).getByRole('button', { name: 'Confirm revision' }))
    expect(await within(dialog).findByTestId('revision-notice')).toHaveTextContent(/refreshed - review it and confirm again/)
    expect(revisionCalls.confirms).toBe(1)
    expect(revisionCalls.previews).toBe(2)
    expect(within(dialog).getByRole('button', { name: 'Confirm revision' })).toBeDisabled()   // ack reset
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    await user.click(within(dialog).getByRole('checkbox'))
    await user.click(within(dialog).getByRole('button', { name: 'Confirm revision' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(revisionCalls.confirms).toBe(2)
  })

  it('treats an unchanged schedule as an effective-start correction and invalidates a preview when inputs change', async () => {
    seedPlanned()
    const { user, dialog } = await openRevision()
    setIstDateTime(/effective maintenance start/i, '2026-11-26T08:20', within(dialog))
    await user.type(within(dialog).getByLabelText(/reason for the revision/i), 'Start time recorded wrongly')
    await user.click(within(dialog).getByRole('button', { name: 'Preview impact' }))
    expect(await within(dialog).findByTestId('revision-impact')).toHaveTextContent(/Effective-start correction only/)
    expect(within(dialog).getByRole('button', { name: 'Confirm revision' })).toBeEnabled()
    await user.type(within(dialog).getByLabelText(/reason for the revision/i), ' (edited)')
    expect(within(dialog).getByRole('button', { name: 'Confirm revision' })).toBeDisabled()
    expect(within(dialog).getByText(/inputs changed after this preview/i)).toBeInTheDocument()
  })

  it('shows the Test Before conversion conflict prominently', async () => {
    seedPlanned({ family: 'MAJOR', variant: 'TOH', started: '2026-11-26T04:00:00Z' })
    const { user, dialog } = await openRevision()
    await user.selectOptions(within(dialog).getByLabelText(/^schedule$/i), 'MINOR/IC')
    await user.type(within(dialog).getByLabelText(/reason for the revision/i), 'Converted to Minor by engineering')
    await user.click(within(dialog).getByRole('button', { name: 'Preview impact' }))
    expect(await within(dialog).findByTestId('blocker-TEST_BEFORE_POLICY_CONFLICT')).toHaveTextContent(/Test Before conversion conflict/)
    expect(within(dialog).getByText(/leaves the visit blocked/)).toBeInTheDocument()
  })

  it('shows complete revision history with historical work packages', async () => {
    seedPlanned()
    const { user, dialog } = await openRevision()
    await user.selectOptions(within(dialog).getByLabelText(/^schedule$/i), 'MINOR/IC')
    await user.type(within(dialog).getByLabelText(/reason for the revision/i), 'Wrong schedule booked at planning')
    await user.click(within(dialog).getByRole('button', { name: 'Preview impact' }))
    await within(dialog).findByTestId('revision-impact')
    await user.click(within(dialog).getByRole('checkbox'))
    await user.click(within(dialog).getByRole('button', { name: 'Confirm revision' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    const row = (await screen.findByText('39127')).closest('tr') as HTMLElement
    await user.click(within(row).getByRole('button', { name: 'History' }))
    const hist = await screen.findByRole('list', { name: 'Schedule revision history' })
    expect(hist).toHaveTextContent(/Revision 2: Schedule revised/)
    expect(hist).toHaveTextContent(/IA → IC/)
    expect(hist).toHaveTextContent(/Reason: Wrong schedule booked at planning/)
    await user.click(within(hist).getByRole('button', { name: 'View work package v1' }))
    expect(await screen.findByTestId('package-view')).toHaveTextContent(/Work package v1\s*historical/)
  })

  it.each(['token-admin', 'token-sup-shift'])('%s cannot revise (Admin assigns only; SHIFT is read-only)', async (token) => {
    seedPlanned()
    loginAsToken(token)
    const user = userEvent.setup()
    renderWithProviders(<SchedulePlanningPage />)
    await user.click(await screen.findByRole('button', { name: 'All in shed' }))
    const row = (await screen.findByText('39127')).closest('tr') as HTMLElement
    expect(within(row).queryByRole('button', { name: 'Revise schedule' })).not.toBeInTheDocument()
    expect(screen.getByTestId('phase2-note')).toHaveTextContent(/made by PPIO/)
  })
})
