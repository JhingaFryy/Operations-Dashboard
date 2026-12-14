/**
 * The one place the Dashboard turns a backend timestamp into text for a person.
 *
 * Everything is rendered in Asia/Kolkata (IST, UTC+05:30) explicitly, via Intl with an explicit
 * `timeZone`. The browser's own timezone and the server's local timezone are never consulted, so a
 * laptop left on another timezone still shows shed time.
 *
 * TIMESTAMP POLICY (explicit, never a guess - this is the bug this module exists for):
 *
 *   * A string that carries an offset ("...Z", "+05:30", "+00:00") is authoritative and is used
 *     exactly as it stands. Operations Dashboard columns are `timestamp with time zone`, BL-DCMS's
 *     JSON logs are aware UTC ISO-8601, and BL-DCMS's pipe-format logs became aware UTC too, so
 *     nearly everything lands here.
 *   * A string with NO offset ("2026-09-22T13:57:56") is read as UTC, because that is BL-DCMS's
 *     canonical storage: its tables are `timestamp without time zone` holding UTC wall clock, and
 *     the backend now pins its database connection to UTC so they keep holding UTC
 *     (backend/app/database/database.py). The browser's own timezone is never used for this - a
 *     laptop left on another timezone must still render shed time.
 *   * `formatLogTimestamp` is the one deliberate exception: an offset-less LOG line is a legacy
 *     line written in the server's local time (Asia/Kolkata), so it is anchored to IST.
 *   * Anything unparseable is returned unchanged rather than rendered as "Invalid Date".
 *
 * KNOWN DEFECT IN HISTORICAL DATA - the rdcms database carries a database-level TimeZone of
 * Asia/Kolkata, so between roughly 22 Aug 2026 and the deployment of the connection pin, rows were
 * written as IST wall clock into those same naive columns. Under this (correct) policy they render
 * 5h30m late until a reviewed migration shifts them back to UTC. That is a storage defect; do not
 * "fix" it by flipping the policy here, which would only move the error onto every other row.
 */

export const IST_TIME_ZONE = 'Asia/Kolkata';

/** How to read a timestamp that carries no UTC offset. Callers state it; nothing is inferred. */
export type NaiveTimestampPolicy = 'utc' | 'ist';

const HAS_OFFSET = /(?:Z|[+-]\d{2}:?\d{2})$/i;

/**
 * Parses a backend timestamp into a real instant. Offset-bearing strings are used as they stand;
 * an offset-less string is anchored with the policy's offset (default UTC, the
 * backend's canonical storage), never with the browser's.
 */
export function parseBackendTimestamp(
  value?: string | null,
  naivePolicy: NaiveTimestampPolicy = 'utc',
): Date | null {
  if (!value) return null;
  const trimmed = String(value).trim();
  if (!trimmed) return null;

  const normalized = trimmed.includes('T') ? trimmed : trimmed.replace(' ', 'T');
  const anchored = HAS_OFFSET.test(normalized)
    ? normalized
    : `${normalized}${naivePolicy === 'ist' ? '+05:30' : 'Z'}`;

  const date = new Date(anchored);
  return Number.isNaN(date.getTime()) ? null : date;
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/**
 * Builds the string from explicit Intl parts rather than from a locale pattern: ICU renders the
 * short month differently per build and locale ("Sep" vs "Sept"). Reading the parts and assembling
 * them here keeps one exact output - "23 Oct 2026, 14:05 IST" - in every browser and in Node.
 *
 * 24-HOUR CLOCK: `hourCycle: 'h23'` is explicit 00-23, so midnight is "00:00". (`hour12: false`
 * is NOT used: some engines resolve it to the h24 cycle and print midnight as "24:00".)
 */
function parts(date: Date, withSeconds: boolean): string {
  const fields = new Intl.DateTimeFormat('en-US', {
    day: '2-digit',
    month: 'numeric',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    ...(withSeconds ? { second: '2-digit' } : {}),
    hourCycle: 'h23',
    timeZone: IST_TIME_ZONE,
  }).formatToParts(date);

  const get = (type: Intl.DateTimeFormatPartTypes): string =>
    fields.find((part) => part.type === type)?.value ?? '';

  const month = MONTHS[Number(get('month')) - 1] ?? get('month');
  const time = withSeconds
    ? `${get('hour')}:${get('minute')}:${get('second')}`
    : `${get('hour')}:${get('minute')}`;

  return `${get('day')} ${month} ${get('year')}, ${time} IST`;
}

/** "23 Oct 2026, 14:05 IST" - the default for tables, cards and detail panels. */
export function formatIST(value?: string | null, naivePolicy: NaiveTimestampPolicy = 'utc'): string {
  const date = parseBackendTimestamp(value, naivePolicy);
  if (!date) return value ? String(value) : '-';
  return parts(date, false);
}

/** "23 Oct 2026, 14:05:56 IST" - for logs and anywhere the second matters. */
export function formatISTWithSeconds(
  value?: string | null,
  naivePolicy: NaiveTimestampPolicy = 'utc',
): string {
  const date = parseBackendTimestamp(value, naivePolicy);
  if (!date) return value ? String(value) : '-';
  return parts(date, true);
}

/**
 * "16:05:57 IST" - just the clock, for a client-side moment such as "Last refreshed". Takes a
 * Date (something the browser itself created) as well as a backend string, and still renders in
 * IST rather than in whatever zone the viewing machine is set to.
 */
export function formatISTClockTime(value?: Date | string | null): string {
  const date = value instanceof Date ? value : parseBackendTimestamp(value);
  if (!date || Number.isNaN(date.getTime())) return '-';
  return parts(date, true).split(', ')[1] ?? '-';
}

/**
 * A timestamp taken from a raw log line, rendered in IST with seconds.
 *
 * Log lines are never rewritten - this only changes how an already-written line is displayed, and
 * the downloadable file keeps exactly the bytes the backend wrote. Current lines carry their own
 * offset (aware UTC ISO-8601, or the Vite logs' explicit " IST" suffix) and are read from it;
 * a legacy pipe-format line has no offset and was written in the server's local time, so it is
 * anchored to IST. Unparseable text is handed back untouched so an odd line still reads as written.
 */
export function formatLogTimestamp(value?: string | null): string {
  if (!value) return '';
  const cleaned = String(value).replace(/\s+IST$/i, '');
  const date = parseBackendTimestamp(cleaned, 'ist');
  return date ? parts(date, true) : String(value);
}
