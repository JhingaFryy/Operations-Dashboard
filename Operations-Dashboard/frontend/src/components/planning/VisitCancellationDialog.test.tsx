import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { HttpResponse, http } from 'msw'
import { renderWithProviders, loginAsToken } from '../../test/testUtils'
import { server } from '../../mocks/server'
import { VisitCancellationDialog } from './VisitCancellationDialog'

const BASE = {
  shed_visit_id: 701, loco_number: '32033', status: 'IN_SHED', schedule_family: null, schedule_variant: null,
  evidence: {}, cancel_refusals: [] as string[], delete_refusals: [] as string[], delete_confirmation: '32033',
}
const RECORD = { id: 1, action: 'CANCEL', shed_visit_id: 701, loco_number: '32033', status_before: 'IN_SHED',
  actor_employee_id: 'PP1', actor_name: 'PPIO', reason: 'shed in twice by mistake', created_at: '2026-11-28T06:00:00Z' }

function render(preview = BASE, onDone = vi.fn()) {
  server.use(http.get('/api/planning/visits/701/cancellation-preview', () => HttpResponse.json(preview)))
  loginAsToken('token-admin')
  renderWithProviders(<VisitCancellationDialog visitId={701} onDone={onDone} onCancel={vi.fn()} />)
  return onDone
}

describe('VisitCancellationDialog', () => {
  it('offers only cancellation when the visit holds records, and needs a meaningful reason', async () => {
    let body: unknown = null
    server.use(http.post('/api/planning/visits/701/cancel', async ({ request }) => {
      body = await request.json(); return HttpResponse.json(RECORD)
    }))
    const onDone = render({ ...BASE, delete_refusals: ['the visit holds maintenance records (use cancellation)'] })
    const user = userEvent.setup()
    expect(await screen.findByText(/Delete is not available: the visit holds maintenance records/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /delete empty visit/i })).not.toBeInTheDocument()
    const cancel = screen.getByRole('button', { name: /cancel visit/i })
    expect(cancel).toBeDisabled()
    await user.type(screen.getByLabelText(/reason/i), 'shed in twice by mistake')
    expect(cancel).toBeEnabled()
    await user.click(cancel)
    await waitFor(() => expect(onDone).toHaveBeenCalledWith(RECORD))
    expect(body).toEqual({ reason: 'shed in twice by mistake' })
  })

  it('shows the server refusal and offers no action when neither is allowed', async () => {
    render({ ...BASE, status: 'CLOSED', cancel_refusals: ['the visit is CLOSED'], delete_refusals: ['the visit is CLOSED'] })
    expect(await screen.findByText(/Cannot cancel: the visit is CLOSED/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /cancel visit/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /delete empty visit/i })).not.toBeInTheDocument()
  })

  it('deletes an empty visit only with the typed locomotive number', async () => {
    let body: unknown = null
    server.use(http.post('/api/planning/visits/701/delete-empty', async ({ request }) => {
      body = await request.json(); return HttpResponse.json({ ...RECORD, action: 'DELETE' })
    }))
    const onDone = render()
    const user = userEvent.setup()
    await screen.findByText(/is available because this visit holds no maintenance records/)
    await user.type(screen.getByLabelText(/reason/i), 'duplicate shed in removed')
    const del = screen.getByRole('button', { name: /delete empty visit/i })
    expect(del).toBeDisabled()
    await user.type(screen.getByLabelText(/type the locomotive number/i), '32033')
    await user.click(del)
    await waitFor(() => expect(onDone).toHaveBeenCalled())
    expect(body).toEqual({ reason: 'duplicate shed in removed', confirmation: '32033' })
  })
})
