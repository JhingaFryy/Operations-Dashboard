import { describe, expect, it } from 'vitest'

import {
  formatDateTime,
  formatDateTimeLines,
  formatDateTimeShort,
  formatDateTimeWithSeconds,
  parseTimestamp,
} from './format'

describe('IST timestamp formatting', () => {
  it('renders a UTC instant in Asia/Kolkata', () => {
    expect(formatDateTimeWithSeconds('2026-09-22T10:35:57.510919+00:00')).toBe('22 Sep 2026, 16:05:57 IST')
    expect(formatDateTime('2026-09-22T10:35:57+00:00')).toBe('22 Sep 2026, 16:05 IST')
    expect(formatDateTime('2026-09-22T10:35:57Z')).toBe('22 Sep 2026, 16:05 IST')
  })

  it('gets midnight, noon and afternoon right', () => {
    expect(formatDateTime('2026-09-23T00:05:00+05:30')).toBe('23 Sep 2026, 00:05 IST')
    expect(formatDateTime('2026-09-23T12:05:00+05:30')).toBe('23 Sep 2026, 12:05 IST')
    expect(formatDateTime('2026-09-23T13:05:00+05:30')).toBe('23 Sep 2026, 13:05 IST')
  })

  it('honours an explicit offset and never the browser timezone', () => {
    // 18:57 in Dubai (+04:00) is 20:27 IST.
    expect(formatDateTime('2026-09-22T18:57:00+04:00')).toBe('22 Sep 2026, 20:27 IST')
    expect(formatDateTime('2026-09-22T19:27:56+05:30')).toBe('22 Sep 2026, 19:27 IST')
  })

  it('reads an offset-less timestamp as UTC, the backends\' canonical storage', () => {
    expect(formatDateTime('2026-09-22T13:57:56')).toBe('22 Sep 2026, 19:27 IST')
    expect(formatDateTime('2026-09-22 13:57:56')).toBe('22 Sep 2026, 19:27 IST')
  })

  it('keeps the short form dense but still explicit', () => {
    expect(formatDateTimeShort('2026-09-22T10:35:57+00:00')).toBe('22 Sep, 16:05 IST')
  })

  it('returns the original text for unparseable input and a dash for nothing', () => {
    expect(formatDateTime(null)).toBe('—')
    expect(formatDateTime(undefined)).toBe('—')
    expect(formatDateTime('')).toBe('—')
    expect(formatDateTime('not-a-timestamp')).toBe('not-a-timestamp')
    expect(parseTimestamp('not-a-timestamp')).toBeNull()
  })

  it('parses both spellings to the same instant', () => {
    expect(parseTimestamp('2026-09-22T10:35:57')!.getTime()).toBe(
      parseTimestamp('2026-09-22T10:35:57+00:00')!.getTime(),
    )
  })
})

describe('formatDateTimeLines (two-line table cells)', () => {
  it('splits exactly what formatDateTime shows: IST date, then 24-hour IST time', () => {
    for (const iso of ['2026-10-22T18:30:00Z', '2026-10-23T06:30:00Z', '2026-10-23T08:35:00Z', '2026-10-22T20:45:00', '2026-10-23T18:29:00+00:00']) {
      const lines = formatDateTimeLines(iso)!
      expect(`${lines.date}, ${lines.time}`).toBe(formatDateTime(iso))
    }
    expect(formatDateTimeLines('2026-10-22T18:30:00Z')).toEqual({ date: '23 Oct 2026', time: '00:00 IST' })
    expect(formatDateTimeLines('2026-10-23T06:30:00Z')).toEqual({ date: '23 Oct 2026', time: '12:00 IST' })
    expect(formatDateTimeLines('2026-10-23T08:35:00Z')).toEqual({ date: '23 Oct 2026', time: '14:05 IST' })
  })

  it('returns null for nothing parseable, so callers fall back to formatDateTime', () => {
    expect(formatDateTimeLines(null)).toBeNull()
    expect(formatDateTimeLines('')).toBeNull()
    expect(formatDateTimeLines('not-a-timestamp')).toBeNull()
  })
})
