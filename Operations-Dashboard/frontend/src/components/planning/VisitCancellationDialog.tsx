import { useEffect, useState } from 'react'
import { cancelVisit, deleteEmptyVisit, previewVisitCancellation } from '../../api/planning'
import type { VisitActionRecord, VisitCancellationPreview } from '../../api/planning'
import { friendlyErrorMessage } from '../../api/client'
import { ButtonLabel } from '../ui/States'

/** PPIO Phase 3: cancel a shed visit (audited; every record is kept) or delete an EMPTY one.
 *
 * The server decides everything - which action is allowed, the reason rule, the confirmation - and the
 * database enforces it again. This dialog only shows the preview's verdicts and collects the reason. */
export function VisitCancellationDialog({
  visitId,
  onDone,
  onCancel,
}: {
  visitId: number
  onDone: (record: VisitActionRecord) => void
  onCancel: () => void
}) {
  const [preview, setPreview] = useState<VisitCancellationPreview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reason, setReason] = useState('')
  const [confirmation, setConfirmation] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    previewVisitCancellation(visitId).then(setPreview).catch((e) => setError(friendlyErrorMessage(e)))
  }, [visitId])

  const canCancel = preview !== null && preview.cancel_refusals.length === 0
  const canDelete = preview !== null && preview.delete_refusals.length === 0
  const reasonOk = reason.trim().length >= 10

  async function run(action: 'CANCEL' | 'DELETE') {
    setBusy(true)
    setError(null)
    try {
      onDone(action === 'CANCEL' ? await cancelVisit(visitId, reason) : await deleteEmptyVisit(visitId, reason, confirmation))
    } catch (e) {
      setError(friendlyErrorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="visit-cancel-title">
      <div className="modal">
        <h2 id="visit-cancel-title">Cancel or delete this shed visit</h2>
        {!preview && !error && <p>Checking this visit…</p>}
        {preview && (
          <>
            <p>
              Locomotive <strong>{preview.loco_number}</strong> · {preview.status}
              {preview.schedule_variant ? ` · ${preview.schedule_family} ${preview.schedule_variant}` : ' · not planned'}
            </p>
            <p>
              <strong>Cancel</strong> ends the visit permanently. Every checksheet, signature, PDF, booking and
              revision is kept and stays traceable; no further maintenance can be recorded on it, and the
              locomotive can be shed in again.
            </p>
            {!canCancel && <p className="form-error" role="alert">Cannot cancel: {preview.cancel_refusals.join('; ')}.</p>}
            {canDelete ? (
              <p><strong>Delete</strong> is available because this visit holds no maintenance records.</p>
            ) : (
              <p>Delete is not available: {preview.delete_refusals.join('; ')}.</p>
            )}
            <label htmlFor="visit-cancel-reason">Reason (recorded permanently)</label>
            <textarea id="visit-cancel-reason" value={reason} maxLength={2000} onChange={(e) => setReason(e.target.value)} />
            {canDelete && (
              <>
                <label htmlFor="visit-delete-confirm">To delete, type the locomotive number: {preview.delete_confirmation}</label>
                <input id="visit-delete-confirm" value={confirmation} onChange={(e) => setConfirmation(e.target.value)} />
              </>
            )}
          </>
        )}
        {error && <p className="form-error" role="alert">{error}</p>}
        <div className="modal-actions">
          <button type="button" className="btn" onClick={onCancel} disabled={busy}>Close</button>
          {canCancel && (
            <button type="button" className="btn btn-danger" disabled={busy || !reasonOk} onClick={() => run('CANCEL')}>
              <ButtonLabel busy={busy} label="Cancel visit" busyLabel="Cancelling…" />
            </button>
          )}
          {canDelete && (
            <button type="button" className="btn btn-danger" disabled={busy || !reasonOk || confirmation.trim() === ''}
              onClick={() => run('DELETE')}>
              <ButtonLabel busy={busy} label="Delete empty visit" busyLabel="Deleting…" />
            </button>
          )}
        </div>
      </div>
    </div>
  )
}
