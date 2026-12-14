import { useState } from 'react'
import { ButtonLabel } from '../ui/States'
import { StageStatusBadge } from '../ui/StatusBadge'

export interface SkipTestBeforeDialogProps {
  locoNumber: string | number
  shedVisitId: number
  /** The stage's current status as last loaded (PENDING / IN_PROGRESS). */
  currentStatus: string
  busy?: boolean
  /** The server's own refusal, shown verbatim - never swallowed. */
  error?: string | null
  onConfirm: (reason: string) => void
  onCancel: () => void
}

/**
 * Confirmation for "Skip Test Before" (Admin / SHIFT Supervisor). States exactly what is being
 * skipped, requires a reason, and says the action is audited. The server re-checks who may skip
 * and every workflow rule; this dialog only collects consent and the reason.
 */
export function SkipTestBeforeDialog({
  locoNumber,
  shedVisitId,
  currentStatus,
  busy = false,
  error = null,
  onConfirm,
  onCancel,
}: SkipTestBeforeDialogProps) {
  const [reason, setReason] = useState('')
  const trimmed = reason.trim()

  return (
    <div className="modal-backdrop" role="presentation" onClick={busy ? undefined : onCancel}>
      <div
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-label="Skip Test Before"
        onClick={(e) => e.stopPropagation()}
      >
        <h2 className="modal-title">Skip Test Before?</h2>
        <dl className="stage-progress-facts">
          <div>
            <dt>Locomotive</dt>
            <dd>{locoNumber}</dd>
          </div>
          <div>
            <dt>Shed visit</dt>
            <dd>#{shedVisitId}</dd>
          </div>
          <div>
            <dt>Test Before</dt>
            <dd>
              <StageStatusBadge status={currentStatus} size="small" />
            </dd>
          </div>
        </dl>
        <p className="modal-description">
          Test Before will be recorded as <strong>Skipped</strong> for this shed visit only — not
          completed. No checksheet is created or signed, and existing Test Before checksheets and
          findings are kept. Test After is still required. This cannot be undone.
        </p>
        <p className="field-hint" role="note">
          This action is audited: your name, role, section, the time and the reason are recorded.
        </p>

        <label className="field">
          <span className="field-label field-label-required">Reason for skipping</span>
          <textarea
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            disabled={busy}
            rows={3}
            maxLength={1000}
            aria-label="Reason for skipping Test Before"
          />
        </label>

        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}

        <div className="modal-actions">
          <button type="button" className="btn btn-secondary" onClick={onCancel} disabled={busy}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-danger"
            onClick={() => onConfirm(trimmed)}
            disabled={busy || trimmed.length === 0}
            aria-busy={busy}
          >
            <ButtonLabel busy={busy} label="Confirm Skip" busyLabel="Skipping…" />
          </button>
        </div>
      </div>
    </div>
  )
}
