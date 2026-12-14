import { fireEvent, render, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { describe, expect, it, vi } from 'vitest'
import { server } from '../../mocks/server'
import { LocomotiveSelect } from './LocomotiveSelect'

// The Shed In locomotive picker. Since 2026-11-19 the backend answers from the rdcms locomotive
// master; these pin what the operator sees for each answer, so an outage can never look like
// "no such locomotive" (the 42275 incident was a genuine empty answer, not an error).
function type(value: string) {
  fireEvent.change(screen.getByRole('searchbox'), { target: { value } })
}

describe('LocomotiveSelect', () => {
  it('shows an rdcms-only locomotive with its model and lets it be selected', async () => {
    server.use(
      http.get('/api/locomotives/search', ({ request }) => {
        const url = new URL(request.url)
        expect(url.searchParams.get('q')).toBe('42275')
        expect(url.searchParams.get('limit')).toBe('20')
        return HttpResponse.json([{ loco_number: '42275', loco_type: 'WAG9HC', technology: '3_PHASE' }])
      }),
    )
    const onChange = vi.fn()
    render(<LocomotiveSelect value={null} onChange={onChange} />)
    type('42275')

    const option = await screen.findByRole('button', { name: /42275/ })
    expect(option).toHaveTextContent('WAG9HC')
    fireEvent.click(option)
    expect(onChange).toHaveBeenCalledWith({ loco_number: '42275', loco_type: 'WAG9HC', technology: '3_PHASE' })
  })

  it('says "No matching locomotives found" only for a successful empty answer', async () => {
    server.use(http.get('/api/locomotives/search', () => HttpResponse.json([])))
    render(<LocomotiveSelect value={null} onChange={vi.fn()} />)
    type('99999')
    expect(await screen.findByText('No matching locomotives found.')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('shows an error, not "no match", when the locomotive master cannot be read', async () => {
    server.use(
      http.get('/api/locomotives/search', () =>
        HttpResponse.json(
          { detail: { code: 'LOCOMOTIVE_MASTER_UNAVAILABLE', message: 'The locomotive master could not be read.' } },
          { status: 503 },
        ),
      ),
    )
    render(<LocomotiveSelect value={null} onChange={vi.fn()} />)
    type('42275')
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.queryByText('No matching locomotives found.')).not.toBeInTheDocument()
  })

  it('does not search below two characters', () => {
    const spy = vi.fn()
    server.use(http.get('/api/locomotives/search', () => { spy(); return HttpResponse.json([]) }))
    render(<LocomotiveSelect value={null} onChange={vi.fn()} />)
    type('4')
    expect(screen.getByText('Type at least 2 characters to search.')).toBeInTheDocument()
    expect(spy).not.toHaveBeenCalled()
  })

  describe('Add locomotive', () => {
    const MODELS = [
      { loco_model: 'WAG9HC', technology: '3_PHASE' },
      { loco_model: 'WAP-4', technology: 'CONVENTIONAL' },
    ]

    it('is not offered without the server capability', async () => {
      server.use(http.get('/api/locomotives/search', () => HttpResponse.json([])))
      render(<LocomotiveSelect value={null} onChange={vi.fn()} />)
      type('99999')
      await screen.findByText('No matching locomotives found.')
      expect(screen.queryByRole('button', { name: 'Add locomotive' })).not.toBeInTheDocument()
    })

    it('adds a locomotive with a consistent model and technology and selects it', async () => {
      let posted: unknown = null
      server.use(
        http.get('/api/locomotives/search', () => HttpResponse.json([])),
        http.get('/api/locomotives/models', () => HttpResponse.json(MODELS)),
        http.post('/api/locomotives', async ({ request }) => {
          posted = await request.json()
          return HttpResponse.json({ loco_number: '42999', loco_type: 'WAP-4', technology: 'CONVENTIONAL' })
        }),
      )
      const onChange = vi.fn()
      render(<LocomotiveSelect value={null} onChange={onChange} canAdd />)
      type('42999')
      await screen.findByText('No matching locomotives found.')
      fireEvent.click(screen.getByRole('button', { name: 'Add locomotive' }))

      expect(screen.getByLabelText(/Locomotive number/)).toHaveValue('42999')      // prefilled from the search
      const model = screen.getByLabelText(/Model/)
      await screen.findByRole('option', { name: 'WAP-4' })
      fireEvent.change(model, { target: { value: 'WAP-4' } })
      const tech = screen.getByLabelText(/Technology/) as HTMLSelectElement
      expect([...tech.options].map((o) => o.value).filter(Boolean)).toEqual(['CONVENTIONAL'])   // only the matching one
      expect(tech).toHaveValue('CONVENTIONAL')

      const add = screen.getAllByRole('button', { name: 'Add locomotive' }).find((b) => b.className.includes('btn-primary'))!
      fireEvent.click(add)
      await vi.waitFor(() => expect(onChange).toHaveBeenCalledWith({ loco_number: '42999', loco_type: 'WAP-4', technology: 'CONVENTIONAL' }))
      expect(posted).toEqual({ loco_number: '42999', loco_model: 'WAP-4', technology: 'CONVENTIONAL' })
    })

    it('shows the server reason when the locomotive is refused', async () => {
      server.use(
        http.get('/api/locomotives/search', () => HttpResponse.json([])),
        http.get('/api/locomotives/models', () => HttpResponse.json(MODELS)),
        http.post('/api/locomotives', () =>
          HttpResponse.json({ detail: { code: 'LOCOMOTIVE_ALREADY_EXISTS', message: 'Locomotive already exists' } }, { status: 409 }),
        ),
      )
      render(<LocomotiveSelect value={null} onChange={vi.fn()} canAdd />)
      type('42275')
      await screen.findByText('No matching locomotives found.')
      fireEvent.click(screen.getByRole('button', { name: 'Add locomotive' }))
      await screen.findByRole('option', { name: 'WAG9HC' })
      fireEvent.change(screen.getByLabelText(/Model/), { target: { value: 'WAG9HC' } })
      const add = screen.getAllByRole('button', { name: 'Add locomotive' }).find((b) => b.className.includes('btn-primary'))!
      fireEvent.click(add)
      expect(await screen.findByText('Locomotive already exists')).toBeInTheDocument()
    })
  })
})
