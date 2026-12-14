import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { beginScheduleInspection, getScheduleStart } from '../../api/workflow'
import { friendlyErrorMessage } from '../../api/client'
import { localDateTimeToIso, nowLocalDateTimeValue } from '../../lib/localDateTime'
import { formatDateTime } from '../../lib/format'
import type { ScheduleStartReadiness, ScheduleStartResult } from '../../types'
import { IstDateTimeInput } from '../ui/IstDateTimeInput'
import { ButtonLabel, LoadingState } from '../ui/States'

export interface ScheduleStartDialogProps {
  visitId: number
  locoNumber: string
  /** Where "what is missing" lives: the workflow page from Shed Movement, an anchor on the
   *  workflow page itself. */
  detailsHref: string
  /** Shown as a router Link when true (another page), a plain anchor when false (same page). */
  detailsIsRoute?: boolean
  onDone: (result: ScheduleStartResult) => void
  onCancel: () => void
}

/**
 * Starting a MINOR visit's Schedule Inspection - the same dialog on Shed Movement and on the
 * Workflow page, so both offer exactly the same thing.
 *
 * It asks the server first (GET /schedule-start, which checks Test Before's checksheets in
 * BL-DCMS) and renders only what that answer allows:
 *   * "Complete Test Before & Start Schedule Inspection" - one confirm does both;
 *   * "Start Schedule Inspection" - Test Before is already done;
 *   * otherwise, what is missing and where to see it - with no start button at all.
 * Confirming records one date/time (defaulted to now, editable) for whatever the action does.
 */
export function ScheduleStartDialog({
  visitId,
  locoNumber,
  detailsHref,
  detailsIsRoute = false,
  onDone,
  onCancel,
}: ScheduleStartDialogProps) {
  const [readiness, setReadiness] = useState<ScheduleStartReadiness | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [value, setValue] = useState(() => nowLocalDateTimeValue())
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(() => {
    setLoading(true)
    setLoadError(null)
    getScheduleStart(visitId)
      .then(setReadiness)
      .catch((err) => setLoadError(friendlyErrorMessage(err)))
      .finally(() => setLoading(false))
  }, [visitId])

  useEffect(() => {
    // First answer for this visit. `loading` starts true, so nothing is set synchronously here;
    // load() above is the re-check after a refusal.
    let current = true
    getScheduleStart(visitId)
      .then((r) => current && setReadiness(r))
      .catch((err) => current && setLoadError(friendlyErrorMessage(err)))
      .finally(() => current && setLoading(false))
    return () => {
      current = false
    }
  }, [visitId])

  const submit = () => {
    // Filling a half-recorded start: the server uses the recorded instant; send it, not a new one.
    const iso = readiness?.fills && readiness.existing_start_at ? readiness.existing_start_at : localDateTimeToIso(value)
    if (!iso) {
      setError('Enter a valid date and a 24-hour time (HH:mm, IST).')
      return
    }
    // A second click while the first is in flight is ignored here; the server also answers a
    // repeat with ALREADY_STARTED rather than starting anything twice.
    if (busy) return
    setBusy(true)
    setError(null)
    beginScheduleInspection(visitId, iso)
      .then(onDone)
      .catch((err) => {
        setError(friendlyErrorMessage(err))
        load() // the refusal may mean the state changed - show the current answer
      })
      .finally(() => setBusy(false))
  }

  const action = readiness?.action ?? null
  const title = readiness?.action_label ?? 'Start Schedule Inspection'
  const details = detailsIsRoute ? (
    <Link to={detailsHref}>Open the workflow details</Link>
  ) : (
    <a href={detailsHref}>See Required Checksheets</a>
  )

  return (
    <div className="modal-backdrop" role="presentation" onClick={busy ? undefined : onCancel}>
      <div className="modal" role="dialog" aria-modal="true" aria-label={`${title} — ${locoNumber}`} onClick={(e) => e.stopPropagation()}>
        <h2 className="modal-title">
          {title} — {locoNumber}
        </h2>

        {loading && <LoadingState label="Checking Test Before…" />}
        {loadError && (
          <p className="form-error" role="alert">
            {loadError}
          </p>
        )}

        {!loading && readiness && action === 'COMPLETE_TEST_BEFORE_AND_START_SCHEDULE_INSPECTION' && (
          <p className="modal-description">
            Every required Test Before checksheet is submitted. Confirming completes Test Before and starts the
            Schedule Inspection together, at the date and time below. Open Test Before findings stay open for
            their sections and are still checked at Shed Out.
          </p>
        )}
        {!loading && readiness && action === 'START_SCHEDULE_INSPECTION' && readiness.fills && (
          <p className="modal-description">
            {readiness.fills === 'SCHEDULE_START'
              ? 'The Schedule Inspection stage was started on the workflow page, but the schedule start was never recorded for Shed Movement.'
              : 'The schedule was started on Shed Movement, but the Schedule Inspection stage was never started on the workflow page.'}{' '}
            Confirming records the missing half with the start already recorded
            {readiness.existing_start_at ? ` (${formatDateTime(readiness.existing_start_at)})` : ''} - no new time, and
            nothing already recorded changes.
          </p>
        )}
        {!loading && readiness && action === 'START_SCHEDULE_INSPECTION' && !readiness.fills && (
          <p className="modal-description">
            Test Before is {readiness.test_before_status === 'SKIPPED' ? 'skipped' : 'complete'}. Confirming starts the
            Schedule Inspection at the date and time below.
          </p>
        )}
        {!loading && readiness && readiness.state === 'STARTED' && (
          <p className="modal-description" role="status">
            Schedule Inspection has already started for this visit. Nothing more to do here.
          </p>
        )}
        {!loading && readiness && !action && readiness.blockers.length > 0 && (
          <div className="form-error" role="alert">
            <p>Schedule Inspection cannot start yet:</p>
            <ul>
              {readiness.blockers.map((b) => (
                <li key={b.code}>{b.message}</li>
              ))}
            </ul>
            <p>{details}</p>
          </div>
        )}

        {!loading && action && !readiness?.fills && (
          <div className="field">
            <label className="field-label field-label-required" htmlFor="schedule-start-at">
              Start date and time
            </label>
            <IstDateTimeInput id="schedule-start-at" value={value} required onChange={setValue} />
            <p className="field-hint">Defaults to now. Edit it if you are recording this later.</p>
          </div>
        )}

        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}

        <div className="modal-actions">
          <button type="button" className="btn btn-secondary" onClick={onCancel} disabled={busy}>
            {action ? 'Cancel' : 'Close'}
          </button>
          {action && (
            <button type="button" className="btn btn-primary" onClick={submit} disabled={busy} aria-busy={busy}>
              <ButtonLabel busy={busy} label={title} busyLabel="Saving…" />
            </button>
          )}
        </div>
      </div>
    </div>
  )
}
