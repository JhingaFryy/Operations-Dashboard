import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it } from 'vitest'
import { IstDateTimeInput, normalizeTime } from './IstDateTimeInput'

function Harness({ initial, onValue }: { initial: string; onValue: (v: string) => void }) {
  const [value, setValue] = useState(initial)
  return (
    <>
      <label htmlFor="at">Arrival</label>
      <IstDateTimeInput id="at" value={value} onChange={(v) => { setValue(v); onValue(v) }} />
    </>
  )
}

describe('IstDateTimeInput', () => {
  it('shows an existing value as date + 24-hour time, labelled IST', () => {
    render(<Harness initial="2026-10-23T14:05" onValue={() => {}} />)
    expect(screen.getByLabelText('Arrival')).toHaveValue('2026-10-23')
    expect(screen.getByLabelText(/time, 24-hour clock, ist/i)).toHaveValue('14:05')
    expect(screen.getByText('IST')).toBeInTheDocument()
    expect(screen.getByText(/24-hour clock \(00:00-23:59\), IST/)).toBeInTheDocument()
  })

  it('emits the wall clock only when both halves are valid', () => {
    const seen: string[] = []
    render(<Harness initial="2026-10-23T14:05" onValue={(v) => seen.push(v)} />)
    const time = screen.getByLabelText(/time, 24-hour clock, ist/i)
    fireEvent.change(time, { target: { value: '00:0' } })
    fireEvent.change(time, { target: { value: '00:00' } })
    fireEvent.change(screen.getByLabelText('Arrival'), { target: { value: '2026-10-24' } })
    expect(seen).toEqual(['', '2026-10-23T00:00', '2026-10-24T00:00'])
  })

  it('normalizes typed digits on blur and flags an out-of-range time', () => {
    const seen: string[] = []
    render(<Harness initial="2026-10-23T14:05" onValue={(v) => seen.push(v)} />)
    const time = screen.getByLabelText(/time, 24-hour clock, ist/i)
    fireEvent.change(time, { target: { value: '905' } })
    fireEvent.blur(time)
    expect(time).toHaveValue('09:05')
    expect(seen.at(-1)).toBe('2026-10-23T09:05')
    fireEvent.change(time, { target: { value: '24:00' } })
    expect(time).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByText(/00:00 to 23:59/)).toBeInTheDocument()
    expect(seen.at(-1)).toBe('')
  })

  it.each([['1405', '14:05'], ['905', '09:05'], ['9:05', '09:05'], ['00:00', '00:00'], ['abc', 'abc']])(
    'normalizeTime(%j) -> %j',
    (input, expected) => {
      expect(normalizeTime(input)).toBe(expected)
    },
  )
})
