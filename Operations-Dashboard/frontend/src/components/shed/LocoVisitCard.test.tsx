import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { LocoVisitCard } from './LocoVisitCard'
import type { CurrentShedVisit } from '../../types'

const visit: CurrentShedVisit = {
  id: 114,
  loco_number: '43793',
  schedule_family: 'MINOR',
  schedule_variant: 'IA',
  arrival_condition: 'WORKING',
  arrival_at: '2026-10-22T05:30:00Z',
  status: 'IN_SHED',
  schedule_started_at: null,
  ready_at: null,
  departed_at: null,
  operational_phase: 'SPARE',
  display_label: 'Spare IA',
  available_actions: [],
  timings: {
    waiting_seconds: 9000, waiting_running: true, schedule_seconds: null, schedule_running: false,
    ready_delay_seconds: null, ready_delay_running: false, total_seconds: null, total_running: false,
  },
  booking_total: 19,
  pending_booking_count: 18,
  schedule_start: { state: 'TEST_BEFORE_INCOMPLETE', action: null, action_label: null, blockers: [] },
}

function actionTrack(container: HTMLElement): HTMLElement {
  const tracks = container.querySelectorAll('.loco-visit-card > .loco-visit-card-actions')
  expect(tracks).toHaveLength(1)
  return tracks[0] as HTMLElement
}

describe('LocoVisitCard action track', () => {
  it('keeps the NEXT note and Open workflow together in the one action container', () => {
    const { container } = render(<MemoryRouter><LocoVisitCard visit={visit} /></MemoryRouter>)
    const track = actionTrack(container)
    expect(within(track).getByText('Next')).toBeInTheDocument()
    expect(within(track).getByText('Test Before not complete')).toBeInTheDocument()
    const link = within(track).getByRole('link', { name: 'Open workflow' })
    expect(link).toHaveAttribute('href', '/shed-visits/114/workflow')
    // The note comes first, the button directly beneath it.
    expect(track.firstElementChild).toHaveClass('loco-visit-card-next')
    // The note is no longer a grid item of its own (which pushed the button onto a new row).
    expect(container.querySelectorAll('.loco-visit-card > .loco-visit-card-next')).toHaveLength(0)
  })

  it('a card without a NEXT note keeps only its Open workflow button in the track', () => {
    const { container } = render(
      <MemoryRouter>
        <LocoVisitCard visit={{ ...visit, schedule_start: { state: 'STARTED', action: null, action_label: null, blockers: [] } }} />
      </MemoryRouter>,
    )
    const track = actionTrack(container)
    expect(within(track).queryByText('Next')).not.toBeInTheDocument()
    expect(within(track).getByRole('link', { name: 'Open workflow' })).toBeInTheDocument()
  })

  it('a Major card opens its workflow too (and still has no NEXT note)', () => {
    render(
      <MemoryRouter>
        <LocoVisitCard visit={{ ...visit, schedule_family: 'MAJOR', schedule_variant: 'IOH', schedule_start: null }} />
      </MemoryRouter>,
    )
    expect(screen.getByRole('link', { name: 'Open workflow' })).toHaveAttribute('href', `/shed-visits/${visit.id}/workflow`)
    expect(screen.queryByText('Next')).not.toBeInTheDocument()
  })

  it('an unclassified card has no workflow link', () => {
    render(
      <MemoryRouter>
        <LocoVisitCard visit={{ ...visit, schedule_family: null, schedule_variant: null, schedule_start: null } as never} />
      </MemoryRouter>,
    )
    expect(screen.queryByRole('link', { name: 'Open workflow' })).not.toBeInTheDocument()
  })
})
