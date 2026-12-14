import { describe, expect, it } from 'vitest'
import { screen, waitFor } from '@testing-library/react'
import { HttpResponse, http } from 'msw'

import { BookingPoolPage } from './BookingPoolPage'
import { loginAsToken, renderWithProviders } from '../test/testUtils'
import { server } from '../mocks/server'
import userEvent from '@testing-library/user-event'
async function expandAll(user: ReturnType<typeof userEvent.setup>) {
  await waitFor(() => expect(document.querySelector('.collapsible-group-loco')).not.toBeNull())
  for (let pass = 0; pass < 6; pass += 1) {
    const closed = Array.from(
      document.querySelectorAll<HTMLElement>('.collapsible-group-header[aria-expanded="false"]'),
    )
    if (closed.length === 0) return
    for (const header of closed) await user.click(header)
  }
}

function bookingItem(over: Record<string, unknown> = {}) {
  return {
    id: 1,
    status: 'OPEN',
    description: 'CBC Operating Handle',
    booking_source: 'LOG_BOOK',
    workflow_stage_type: null,
    equipment_node_id: 1843,
    equipment_node_name: 'CBC',
    equipment_path: [],
    routed_sections: [
      { section_id: 8, section_code: 'M4-HR', assignment_source: 'AUTO_MAPPING', status: 'OPEN' },
    ],
    defect_type: { id: 1, code: 'ISOLATED', name: 'Isolated' },
    shed_visit: { id: 700, loco_number: '39126', schedule_family: 'MINOR', schedule_variant: 'IA' },
    created_at: '2026-08-31T04:05:00Z',
    started_by_name: null, started_by_section_code: null, started_at: null,
    attended_by_name: null, attended_by_section_code: null, attended_at: null,
    attendance_remarks: null,
    created_by_name: null, created_by_section_code: null, created_by_planning_section: false,
    ...over,
  }
}

function mockPool(items: ReturnType<typeof bookingItem>[]) {
  server.use(http.get('/api/bookings', () => HttpResponse.json(items)))
}


async function renderPool(items: ReturnType<typeof bookingItem>[]) {
  const user = userEvent.setup()
  loginAsToken('token-admin')
  mockPool(items)
  renderWithProviders(<BookingPoolPage />)
  await expandAll(user)
  return user
}


describe('Closing Remarks column', () => {
  it('shows each section separately, keeps earlier closures apart, and says when nothing was recorded', async () => {
    await renderPool([
      bookingItem({
        id: 1, status: 'IN_PROGRESS',
        routed_sections: [
          { section_id: 8, section_code: 'M4-HR', section_name: 'M4-HR', assignment_source: 'AUTO_MAPPING',
            status: 'ATTENDED', attendance_remarks: 'Replaced gasket', previous_remarks: ['Cleaned only'] },
          { section_id: 9, section_code: 'M2-HR', section_name: 'M2-HR', assignment_source: 'AUTO_MAPPING',
            status: 'REOPENED', attendance_remarks: null, previous_remarks: ['Tightened bolts'] },
        ],
      }),
      bookingItem({ id: 2, description: 'Pending one' }),
      bookingItem({ id: 3, description: 'Old one', status: 'ATTENDED', attendance_remarks: 'Legacy remark',
        routed_sections: [{ section_id: 8, section_code: 'M4-HR', section_name: 'M4-HR',
          assignment_source: 'AUTO_MAPPING', status: 'ATTENDED' }] }),
    ])
    expect(screen.getByRole('columnheader', { name: 'Closing Remarks' })).toBeInTheDocument()
    const cells = Array.from(document.querySelectorAll('.booking-row-closing')).map((c) => c.textContent)
    const multi = cells.find((t) => t?.includes('Replaced gasket'))!
    expect(multi).toContain('M4-HR')
    expect(multi).toContain('Before reopen: Cleaned only')
    expect(multi).toContain('M2-HR')
    expect(multi).toContain('Before reopen: Tightened bolts')
    expect(cells).toContain('No remarks recorded')
    expect(cells).toContain('Legacy remark')
  })
})
