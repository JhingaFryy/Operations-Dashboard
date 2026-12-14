/**
 * Shared IST date/time handling for every shed lifecycle action
 * (Shed In, Start Schedule, Complete Schedule, Shed Out).
 *
 * All of them follow the same rule: the field is PRE-FILLED with the current time so the common
 * case is one click, but stays editable because shed staff routinely record an action after the
 * fact. The field's value is an Asia/Kolkata WALL-CLOCK string, "YYYY-MM-DDTHH:mm" on a 00-23
 * clock, and these helpers are the single place that converts between it and the ISO instants the
 * API exchanges - doing that conversion ad hoc per form is how timezone bugs get in.
 *
 * EXPLICITLY IST, NEVER THE BROWSER'S ZONE. These used to read and write the browser's own zone:
 * a laptop set to UTC pre-filled UTC "now" and sent 14:05 typed as 14:05 UTC (19:35 IST). The zone
 * is now the IANA Asia/Kolkata, resolved through Intl, so the device's setting cannot change the
 * instant recorded.
 */

import { IST_TIME_ZONE } from './format'

const pad = (n: number) => String(n).padStart(2, '0')
const WALL_CLOCK = /^(\d{4})-(\d{2})-(\d{2})T([01]\d|2[0-3]):([0-5]\d)$/

function istParts(value: Date): Record<string, number> {
  const out: Record<string, number> = {}
  for (const part of new Intl.DateTimeFormat('en-US', {
    timeZone: IST_TIME_ZONE,
    hourCycle: 'h23',
    year: 'numeric',
    month: 'numeric',
    day: 'numeric',
    hour: 'numeric',
    minute: 'numeric',
    second: 'numeric',
  }).formatToParts(value)) {
    if (part.type !== 'literal') out[part.type] = Number(part.value)
  }
  return out
}

/** Current IST time as a wall-clock value: "YYYY-MM-DDTHH:mm". */
export function nowLocalDateTimeValue(now: Date = new Date()): string {
  return toLocalDateTimeValue(now)
}

/** An instant as its IST wall-clock value: "YYYY-MM-DDTHH:mm" (00-23 hours). */
export function toLocalDateTimeValue(value: Date): string {
  const p = istParts(value)
  return `${p.year}-${pad(p.month)}-${pad(p.day)}T${pad(p.hour)}:${pad(p.minute)}`
}

/**
 * Converts an IST wall-clock value to an ISO instant for the API.
 * Returns null for an empty or malformed value, so callers validate rather than sending
 * "Invalid Date".
 */
export function localDateTimeToIso(value: string): string | null {
  const match = WALL_CLOCK.exec(value ?? '')
  if (!match) return null
  const [, y, mo, d, h, mi] = match.map(Number)
  // Treat the wall clock as if it were UTC, then subtract the zone's offset at that moment.
  const asUtc = Date.UTC(y, mo - 1, d, h, mi)
  const p = istParts(new Date(asUtc))
  const offset = Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) - asUtc
  const instant = new Date(asUtc - offset)
  // Reject impossible dates (31 Feb rolls over): the instant must render back as the same wall clock.
  return toLocalDateTimeValue(instant) === value ? instant.toISOString() : null
}

/** "2h 14m" / "38m" / "3d 4h". Used for every elapsed/duration figure on the shed cards. */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || seconds < 0) return '—'
  const totalMinutes = Math.floor(seconds / 60)
  if (totalMinutes < 1) return '<1m'
  const days = Math.floor(totalMinutes / 1440)
  const hours = Math.floor((totalMinutes % 1440) / 60)
  const minutes = totalMinutes % 60
  if (days > 0) return `${days}d ${hours}h`
  if (hours > 0) return `${hours}h ${minutes}m`
  return `${minutes}m`
}
