import { useState } from 'react'
import { friendlyErrorMessage } from '../../api/client'
import { conversionSkipTestBefore } from '../../api/workflow'
import type { Workflow } from '../../types'
import { ButtonLabel } from '../ui/States'

/**
 * PPIO Phase 2D: a revised Minor scope whose Test Before can no longer be satisfied (maintenance began under
 * the previous schedule). Fail closed by default. The engineering-gated conversion exception is offered ONLY
 * when the server reports it enabled and eligible, and only to a SHIFT Supervisor (the server re-checks all).
 */
export function TestBeforeConflictPanel({
  workflow,
  mayRecordException,
  onRecorded,
}: {
  workflow: Workflow
  mayRecordException: boolean
  onRecorded: () => void
}) {
  const ex = workflow.test_before_conversion_skip
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState('')
  const [reference, setReference] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const offer = Boolean(ex?.enabled && ex?.eligible && mayRecordException)

  function submit() {
    if (reason.trim().length < 20) return setError('Give a reason of at least 20 characters.')
    if (reference.trim().length < 3) return setError('The engineering authorisation reference is required.')
    setBusy(true)
    setError(null)
    conversionSkipTestBefore(workflow.shed_visit_id, reason.trim(), reference.trim(), workflow.scope_version ?? null)
      .then(() => {
        setOpen(false)
        onRecorded()
      })
      .catch((err) => setError(friendlyErrorMessage(err)))
      .finally(() => setBusy(false))
  }

  return (
    <div className="form-error" role="alert" data-testid="tb-policy-conflict">
      <p>
        <strong>Test Before cannot be satisfied for the revised scope.</strong> Maintenance began under the previous
        schedule, so a Test Before recorded now would not be a pre-maintenance test, and the ordinary skip is not allowed
        after Start Schedule. This visit stays blocked from Ready and Shed Out.
      </p>
      {!ex?.enabled && <p data-testid="tb-exception-disabled">No exception is authorised by engineering for this situation.</p>}
      {ex?.enabled && !ex.eligible && <p>The engineering exception does not apply: {ex.reasons.join(', ')}.</p>}
      {offer && !open && (
        <button type="button" className="btn btn-secondary" onClick={() => setOpen(true)}>
          Record engineering-authorised exception
        </button>
      )}
      {offer && open && (
        <div className="panel" role="group" aria-label="Engineering-authorised Test Before exception">
          <p>
            Records Test Before as SKIPPED (never completed) with your name, the time now and the reference below.
            Fresh Test After and every other requirement remain mandatory.
          </p>
          <div className="field">
            <label className="field-label field-label-required" htmlFor="tbx-ref">Engineering authorisation reference</label>
            <input id="tbx-ref" value={reference} maxLength={200} onChange={(e) => setReference(e.target.value)} />
          </div>
          <div className="field">
            <label className="field-label field-label-required" htmlFor="tbx-reason">Reason</label>
            <textarea id="tbx-reason" rows={2} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
          </div>
          {error && <p className="form-error">{error}</p>}
          <div className="modal-actions">
            <button type="button" className="btn btn-secondary" onClick={() => setOpen(false)} disabled={busy}>Cancel</button>
            <button type="button" className="btn btn-primary" onClick={submit} disabled={busy}>
              <ButtonLabel busy={busy} label="Record exception" busyLabel="Recording…" />
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
