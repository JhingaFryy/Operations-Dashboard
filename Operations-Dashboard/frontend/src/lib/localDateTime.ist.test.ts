import { afterEach, describe, expect, it, vi } from 'vitest'
import { formatDateTime } from './format'
import { localDateTimeToIso, nowLocalDateTimeValue, toLocalDateTimeValue } from './localDateTime'

/** Date/time entry is IST wall clock whatever the browser's own timezone is set to. */
const ZONES = ['UTC', 'America/New_York', 'Asia/Kolkata', 'Pacific/Kiritimati']
// vi.stubEnv sets process.env.TZ (which Node applies to Date at once) without the app's tsconfig
// needing Node's type definitions; unstubAllEnvs restores the original.
afterEach(() => {
  vi.unstubAllEnvs()
})

describe.each(ZONES)('IST wall clock with the browser in %s', (zone) => {
  it('pre-fills "now" as the IST wall clock', () => {
    vi.stubEnv('TZ', zone)
    // 22 Oct 2026 20:45 UTC is already 23 Oct in IST.
    expect(nowLocalDateTimeValue(new Date('2026-10-22T20:45:00Z'))).toBe('2026-10-23T02:15')
    expect(toLocalDateTimeValue(new Date('2026-10-22T18:30:00Z'))).toBe('2026-10-23T00:00')
    expect(toLocalDateTimeValue(new Date('2026-10-23T06:30:00Z'))).toBe('2026-10-23T12:00')
    expect(toLocalDateTimeValue(new Date('2026-10-23T08:35:00Z'))).toBe('2026-10-23T14:05')
  })

  it('reads an entered wall clock as IST', () => {
    vi.stubEnv('TZ', zone)
    expect(localDateTimeToIso('2026-10-23T02:15')).toBe('2026-10-22T20:45:00.000Z')
    expect(localDateTimeToIso('2026-10-23T00:00')).toBe('2026-10-22T18:30:00.000Z')
    expect(localDateTimeToIso('2026-10-23T23:59')).toBe('2026-10-23T18:29:00.000Z')
  })

  it('round-trips an existing instant without shifting it', () => {
    vi.stubEnv('TZ', zone)
    for (const iso of ['2026-10-22T20:45:00.000Z', '2026-12-31T18:30:00.000Z', '2026-01-01T00:00:00.000Z']) {
      expect(localDateTimeToIso(toLocalDateTimeValue(new Date(iso)))).toBe(iso)
    }
  })

  it('displays the same text whatever the browser timezone', () => {
    vi.stubEnv('TZ', zone)
    expect(formatDateTime('2026-10-22T20:45:00Z')).toBe('23 Oct 2026, 02:15 IST')
    expect(formatDateTime('2026-10-22T18:30:00+00:00')).toBe('23 Oct 2026, 00:00 IST')
    expect(formatDateTime('2026-10-23T06:30:00Z')).toBe('23 Oct 2026, 12:00 IST')
    expect(formatDateTime('2026-10-23T08:35:00Z')).toBe('23 Oct 2026, 14:05 IST')
    expect(formatDateTime(null)).toBe('—')
  })
})

describe('malformed entries are refused, never sent as a wrong instant', () => {
  it.each(['', '2026-10-23', '2026-10-23T24:00', '2026-10-23T9:05', '2026-02-31T10:00', '2026-10-23T14:05:00'])(
    '%j -> null',
    (value) => {
      expect(localDateTimeToIso(value)).toBeNull()
    },
  )
})
