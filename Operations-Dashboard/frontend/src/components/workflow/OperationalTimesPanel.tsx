import { useCallback, useEffect, useState } from 'react'
import { correctOperationalTime, getOperationalTimes } from '../../api/operationalTimes'
import type { OperationalTimeTarget, OperationalTimesView } from '../../api/operationalTimes'
import { friendlyErrorMessage } from '../../api/client'
import { formatDateTime } from '../../lib/format'
import { localDateTimeToIso, nowLocalDateTimeValue, toLocalDateTimeValue } from '../../lib/localDateTime'
import { IstDateTimeInput } from '../ui/IstDateTimeInput'
import { ConfirmActionDialog } from '../ui/ConfirmActionDialog'

const TARGET_LABEL: Record<OperationalTimeTarget, string> = {
  INSPECTION_COMPLETED_AT: 'Physical schedule completion',
  TEST_AFTER_COMPLETED_AT: 'Test After performed',
  ASSIGNMENT_RECTIFIED_AT: 'Defect rectified',
}

interface Editing {
  target: OperationalTimeTarget
  assignmentId?: number
  label: string
  current: string | null
}

/** Workflow v2: operational (physical) times of one visit, their authorised correction and the audit trail.
 *  Presentation only - bounds, roles and consequences (e.g. a Test After retest) are decided by the backend. */
export function OperationalTimesPanel({ visitId, onChanged }: { visitId: number; onChanged?: () => void }) {
  const [view, setView] = useState<OperationalTimesView | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [editing, setEditing] = useState<Editing | null>(null)
  const [value, setValue] = useState('')
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)

  const load = useCallback(() => {
    getOperationalTimes(visitId).then(setView).catch((e) => setError(friendlyErrorMessage(e)))
  }, [visitId])
  useEffect(load, [load])

  const open = (e: Editing) => {
    setEditing(e)
    setValue(e.current ? toLocalDateTimeValue(new Date(e.current)) : nowLocalDateTimeValue())
    setReason('')
    setFormError(null)
  }

  const submit = async () => {
    if (!editing) return
    const iso = localDateTimeToIso(value)
    if (!iso) {
      setFormError('Enter a complete date and time (IST).')
      return
    }
    setBusy(true)
    setFormError(null)
    try {
      await correctOperationalTime(visitId, {
        target: editing.target, value: iso, reason: reason.trim(),
        ...(editing.assignmentId ? { assignment_id: editing.assignmentId } : {}),
      })
      setEditing(null)
      load()
      onChanged?.()
    } catch (e) {
      setFormError(friendlyErrorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  if (error) return <p className="form-error" role="alert">{error}</p>
  if (!view || view.workflow_version !== 2) return null

  const rows: (Editing & { key: string; extra?: string })[] = [
    { key: 'ic', target: 'INSPECTION_COMPLETED_AT', label: TARGET_LABEL.INSPECTION_COMPLETED_AT, current: view.inspection_completed_at },
    { key: 'ta', target: 'TEST_AFTER_COMPLETED_AT', label: TARGET_LABEL.TEST_AFTER_COMPLETED_AT, current: view.test_after_completed_at },
    ...view.assignments.map((a) => ({
      key: `a${a.assignment_id}`, target: 'ASSIGNMENT_RECTIFIED_AT' as OperationalTimeTarget, assignmentId: a.assignment_id,
      label: `${TARGET_LABEL.ASSIGNMENT_RECTIFIED_AT} - booking #${a.booking_id} (${a.section_code})`,
      current: a.rectified_at ?? a.attended_at,
      extra: a.rectified_at ? `recorded ${formatDateTime(a.attended_at)}` : 'same as recorded time',
    })),
  ]

  return (
    <section className="workflow-section" aria-labelledby={`optimes-${visitId}`}>
      <h2 id={`optimes-${visitId}`}>Operational times (IST)</h2>
      <p className="field-hint">
        Physical times may be recorded or corrected later, in any order. Every change is audited. They cannot be before
        Shed In, in the future, or after Shed Out.
      </p>
      <table className="data-table">
        <thead>
          <tr><th scope="col">Event</th><th scope="col">Time</th><th scope="col"><span className="visually-hidden">Action</span></th></tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.key}>
              <td>{r.label}</td>
              <td>{r.current ? formatDateTime(r.current) : 'Not recorded'}{r.extra ? <span className="field-hint"> ({r.extra})</span> : null}</td>
              <td>
                {view.can_correct && r.current && (
                  <button type="button" className="btn btn-secondary" onClick={() => open(r)}>Correct</button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <h3>Correction history</h3>
      {view.history.length === 0 ? (
        <p className="field-hint">No corrections recorded.</p>
      ) : (
        <ul className="correction-history">
          {view.history.map((h) => (
            <li key={h.id}>
              {TARGET_LABEL[h.target]}{h.target_id && h.target === 'ASSIGNMENT_RECTIFIED_AT' ? ` (assignment ${h.target_id})` : ''}:{' '}
              {h.old_value ? formatDateTime(h.old_value) : 'not recorded'} → {formatDateTime(h.new_value)} · by {h.actor_employee_id} on{' '}
              {formatDateTime(h.changed_at)} · “{h.reason}”
            </li>
          ))}
        </ul>
      )}

      {editing && (
        <ConfirmActionDialog
          title={`Correct: ${editing.label}`}
          description={<>Existing value: <strong>{editing.current ? formatDateTime(editing.current) : 'not recorded'}</strong></>}
          confirmLabel="Save correction"
          busy={busy}
          disabled={reason.trim().length < 5 || localDateTimeToIso(value) === null}
          reason={{ id: `optime-reason-${visitId}`, label: 'Reason for the correction', value: reason, onChange: setReason, required: true }}
          onConfirm={submit}
          onCancel={() => setEditing(null)}
        >
          <div className="form-field">
            <label htmlFor={`optime-value-${visitId}`}>Corrected time (IST)</label>
            <IstDateTimeInput id={`optime-value-${visitId}`} value={value} onChange={setValue} required />
          </div>
          {formError && <p className="form-error" role="alert">{formError}</p>}
        </ConfirmActionDialog>
      )}
    </section>
  )
}
