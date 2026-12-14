import { useState } from 'react'

/**
 * Date + 24-hour time entry in IST, for every shed action that records when something happened.
 *
 * Why not `<input type="datetime-local">`: its time half follows the BROWSER's locale - Chrome on an
 * en-US machine shows 02:05 PM - and its value is read in the browser's own timezone. Here the date
 * stays a native date picker (date only, no clock) and the time is a plain text field that only
 * accepts 00:00-23:59, labelled IST. The value is the IST wall clock "YYYY-MM-DDTHH:mm"
 * (lib/localDateTime converts it to an instant), or '' while either half is missing or invalid.
 */
export interface IstDateTimeInputProps {
  /** id of the date input - what the visible <label htmlFor> points at. */
  id: string
  value: string
  onChange: (value: string) => void
  required?: boolean
  invalid?: boolean
}

const TIME = /^([01]\d|2[0-3]):([0-5]\d)$/

/** "1405" / "905" / "9:05" -> "14:05" / "09:05" / "09:05"; anything else is returned unchanged. */
export function normalizeTime(text: string): string {
  const t = text.trim()
  const digits = /^(\d{1,2}):?(\d{2})$/.exec(t)
  if (!digits) return t
  return `${digits[1].padStart(2, '0')}:${digits[2]}`
}

export function IstDateTimeInput({ id, value, onChange, required = false, invalid = false }: IstDateTimeInputProps) {
  const [date, setDate] = useState(() => value.slice(0, 10))
  const [time, setTime] = useState(() => value.slice(11, 16))
  const [seenValue, setSeenValue] = useState(value)

  // Follow the parent when it sets a new complete value (e.g. a dialog re-seeded to "now") - the
  // render-time "adjust state on prop change" pattern, not an effect. A value this component itself
  // emitted (or '' while the user is mid-typing) leaves the typed text alone.
  if (value !== seenValue) {
    setSeenValue(value)
    if (value && value !== `${date}T${time}`) {
      setDate(value.slice(0, 10))
      setTime(value.slice(11, 16))
    }
  }

  const emit = (nextDate: string, nextTime: string) => {
    onChange(/^\d{4}-\d{2}-\d{2}$/.test(nextDate) && TIME.test(nextTime) ? `${nextDate}T${nextTime}` : '')
  }

  const timeInvalid = time !== '' && !TIME.test(time)
  const hintId = `${id}-hint`

  return (
    <div className="ist-datetime-input">
      <input
        id={id}
        type="date"
        value={date}
        aria-required={required ? 'true' : undefined}
        aria-invalid={invalid && !date ? 'true' : undefined}
        aria-describedby={hintId}
        onChange={(e) => {
          setDate(e.target.value)
          emit(e.target.value, time)
        }}
      />
      <input
        id={`${id}-time`}
        type="text"
        inputMode="numeric"
        autoComplete="off"
        placeholder="HH:mm"
        maxLength={5}
        value={time}
        aria-label="Time, 24-hour clock, IST"
        aria-required={required ? 'true' : undefined}
        aria-invalid={timeInvalid || (invalid && !time) ? 'true' : undefined}
        aria-describedby={hintId}
        className="ist-datetime-input-time"
        onChange={(e) => {
          setTime(e.target.value)
          emit(date, e.target.value)
        }}
        onBlur={() => {
          const normalized = normalizeTime(time)
          if (normalized !== time) {
            setTime(normalized)
            emit(date, normalized)
          }
        }}
      />
      <span className="ist-datetime-input-zone">IST</span>
      <p id={hintId} className={`field-hint${timeInvalid ? ' form-error' : ''}`}>
        {timeInvalid ? 'Enter the time as HH:mm, 00:00 to 23:59.' : 'Time on the 24-hour clock (00:00-23:59), IST.'}
      </p>
    </div>
  )
}
