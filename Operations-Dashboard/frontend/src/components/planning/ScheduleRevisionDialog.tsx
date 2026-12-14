import { useMemo, useState } from 'react'
import { ApiError, friendlyErrorMessage } from '../../api/client'
import { confirmScheduleRevision, getPlanningVisit, previewScheduleRevision } from '../../api/planning'
import { formatDateTimeShort } from '../../lib/format'
import type { StatusTone } from '../../lib/status'
import { localDateTimeToIso, toLocalDateTimeValue } from '../../lib/localDateTime'
import type {
  PlanningVisit, RequirementClass, RevisionPreview, RevisionRequest, RevisionResult, ScheduleFamily, ScheduleOption,
  ScheduleVariant,
} from '../../types'
import { IstDateTimeInput } from '../ui/IstDateTimeInput'
import { ButtonLabel } from '../ui/States'
import { Tag } from '../ui/StatusBadge'

/**
 * PPIO Phase 2 - revise an assigned schedule: PREVIEW the maintenance impact, then CONFIRM exactly that
 * preview (its token). The server recomputes under the visit's exclusive lock and refuses any difference
 * (409 PREVIEW_STALE); this dialog then refreshes the preview and asks for confirmation AGAIN - it never
 * resubmits a revision on its own.
 */

const CLASS_LABEL: Record<RequirementClass, string> = {
  COMMON_COMPATIBLE: 'Common (carried forward)',
  NEW: 'New',
  RETIRED: 'Retired',
  INCOMPATIBLE: 'Incompatible (fresh checksheet required)',
}
const CLASS_TONE: Record<RequirementClass, StatusTone> = {
  COMMON_COMPATIBLE: 'success', NEW: 'info', RETIRED: 'neutral', INCOMPATIBLE: 'warn',
}
const STAGE_LABEL: Record<string, string> = {
  TEST_BEFORE: 'Test Before', SCHEDULE_INSPECTION: 'Inspection', TEST_AFTER: 'Test After',
}

function code(err: unknown): string | null {
  if (err instanceof ApiError && err.detail && typeof err.detail === 'object') {
    return ((err.detail as { code?: string }).code) ?? null
  }
  return null
}

export function ScheduleRevisionDialog({
  visit: initialVisit,
  options,
  onCancel,
  onRevised,
}: {
  visit: PlanningVisit
  options: ScheduleOption[]
  onCancel: () => void
  onRevised: (result: RevisionResult) => void
}) {
  const [visit, setVisit] = useState(initialVisit)
  const [choice, setChoice] = useState(`${initialVisit.schedule_family}/${initialVisit.schedule_variant}`)
  const startValue = initialVisit.current_effective_from ?? initialVisit.effective_from
  // A visit planned before PPIO (schedule set at Shed In) has no recorded effective start: default to Shed In.
  const [effective, setEffective] = useState(() => toLocalDateTimeValue(new Date(startValue ?? initialVisit.arrival_at)))
  const [reason, setReason] = useState('')
  const [preview, setPreview] = useState<RevisionPreview | null>(null)
  const [previewedInput, setPreviewedInput] = useState<string | null>(null)
  const [acknowledged, setAcknowledged] = useState(false)
  const [busy, setBusy] = useState<'preview' | 'confirm' | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  function request(): RevisionRequest | string {
    if (!choice || choice.includes('null')) return 'Select a schedule.'
    const [family, variant] = choice.split('/') as [ScheduleFamily, ScheduleVariant]
    const iso = localDateTimeToIso(effective)
    if (!iso) return 'Enter a valid effective start date and a 24-hour time (HH:mm, IST).'
    if (new Date(iso).getTime() < new Date(visit.arrival_at).getTime() - 59_000) {
      return 'The effective start cannot be before the Shed In time.'
    }
    if (!reason.trim()) return 'A reason is required for every schedule revision.'
    if (visit.schedule_revision == null) return 'This server does not support schedule revision yet.'
    return { schedule_family: family, schedule_variant: variant, effective_from: iso, reason: reason.trim(),
      expected_revision: visit.schedule_revision }
  }
  const inputKey = JSON.stringify([choice, effective, reason.trim(), visit.schedule_revision])
  const previewCurrent = preview !== null && previewedInput === inputKey

  async function runPreview(body: RevisionRequest, staleMessage: string | null = null) {
    setBusy('preview')
    setError(null)
    try {
      const p = await previewScheduleRevision(visit.id, body)
      setPreview(p)
      setPreviewedInput(JSON.stringify([choice, effective, reason.trim(), body.expected_revision]))
      setAcknowledged(false)
      setNotice(staleMessage)
    } catch (err) {
      setPreview(null)
      setError(friendlyErrorMessage(err))
    } finally {
      setBusy(null)
    }
  }

  function onPreview() {
    const body = request()
    if (typeof body === 'string') {
      setError(body)
      return
    }
    void runPreview(body)
  }

  async function onConfirm() {
    const body = request()
    if (typeof body === 'string' || !preview) {
      setError(typeof body === 'string' ? body : 'Preview the impact first.')
      return
    }
    setBusy('confirm')
    setError(null)
    try {
      const result = await confirmScheduleRevision(visit.id, { ...body, preview_token: preview.token })
      onRevised(result)
    } catch (err) {
      const c = code(err)
      setBusy(null)
      if (c === 'PREVIEW_STALE') {
        // Refresh the impact; the planner must review and confirm again. Never resubmitted automatically.
        await runPreview(body, 'Something changed since your preview (schedule, requirements or maintenance evidence). ' +
          'The impact below has been refreshed - review it and confirm again.')
        return
      }
      if (c === 'STALE_REVISION') {
        try {
          const fresh = await getPlanningVisit(visit.id)
          setVisit(fresh)
        } catch { /* keep the old row; the next preview reports the problem */ }
        setPreview(null)
        setNotice('Another schedule revision was recorded for this visit since you opened it. Review the current ' +
          'schedule and preview again.')
        return
      }
      setError(c === 'SCOPE_LOCK_UNAVAILABLE'
        ? 'Maintenance work on this visit is being saved right now. Nothing was revised - try again in a moment.'
        : friendlyErrorMessage(err))
      return
    }
    setBusy(null)
  }

  const needsAck = Boolean(preview && (preview.blockers.length > 0 || preview.kind === 'SCOPE_REVISION'))
  const canConfirm = previewCurrent && preview!.kind !== 'NO_OP' && (!needsAck || acknowledged) && busy === null

  return (
    <div className="modal-backdrop" role="presentation" onClick={busy ? undefined : onCancel}>
      <div
        className="modal modal-wide"
        role="dialog"
        aria-modal="true"
        aria-label={`Revise schedule for ${visit.loco_number}`}
        onClick={(e) => e.stopPropagation()}
      >
        <h2 className="modal-title">Revise schedule - {visit.loco_number}</h2>
        <p className="modal-description">
          Current: <strong>{visit.schedule_variant}</strong>
          {visit.package_version ? ` · scope v${visit.package_version}` : ''}
          {visit.schedule_revision ? ` · revision ${visit.schedule_revision}` : ''} · effective from{' '}
          {startValue ? formatDateTimeShort(startValue) : '—'}. Shed In {formatDateTimeShort(visit.arrival_at)}.
        </p>

        <div className="field">
          <label className="field-label field-label-required" htmlFor="revision-schedule">Schedule</label>
          <select id="revision-schedule" value={choice} onChange={(e) => setChoice(e.target.value)}>
            {options.map((o) => (
              <optgroup key={o.schedule_family} label={o.schedule_family === 'MINOR' ? 'Minor' : 'Major'}>
                {o.schedule_variants.map((v) => (
                  <option key={v} value={`${o.schedule_family}/${v}`}>{v}</option>
                ))}
              </optgroup>
            ))}
          </select>
          <p className="field-hint">Keep the schedule unchanged to correct only the effective start.</p>
        </div>

        <div className="field">
          <label className="field-label field-label-required" htmlFor="revision-effective">Effective maintenance start</label>
          <IstDateTimeInput id="revision-effective" value={effective} required onChange={setEffective} />
        </div>

        <div className="field">
          <label className="field-label field-label-required" htmlFor="revision-reason">Reason for the revision</label>
          <textarea id="revision-reason" rows={2} maxLength={1000} value={reason} aria-required="true"
            onChange={(e) => setReason(e.target.value)} />
        </div>

        {notice && <div className="planning-note" role="status" data-testid="revision-notice">{notice}</div>}
        {error && <p className="form-error" role="alert">{error}</p>}

        {preview && <RevisionImpact preview={preview} stale={!previewCurrent} />}

        {preview && previewCurrent && needsAck && (
          <label className="checkbox-row">
            <input type="checkbox" checked={acknowledged} onChange={(e) => setAcknowledged(e.target.checked)} />
            {preview.blockers.length > 0
              ? ' I understand this revision leaves the visit blocked as described above.'
              : ' I have reviewed the maintenance impact above.'}
          </label>
        )}

        <div className="modal-actions">
          <button type="button" className="btn btn-secondary" onClick={onCancel} disabled={busy !== null}>Cancel</button>
          <button type="button" className="btn btn-secondary" onClick={onPreview} disabled={busy !== null}>
            <ButtonLabel busy={busy === 'preview'} label={preview ? 'Preview again' : 'Preview impact'} busyLabel="Previewing…" />
          </button>
          <button type="button" className="btn btn-primary" onClick={onConfirm} disabled={!canConfirm}
            aria-busy={busy === 'confirm'}>
            <ButtonLabel busy={busy === 'confirm'} label="Confirm revision" busyLabel="Confirming…" />
          </button>
        </div>
      </div>
    </div>
  )
}

export function RevisionImpact({ preview, stale }: { preview: RevisionPreview; stale: boolean }) {
  const byClass = useMemo(() => {
    const m = new Map<RequirementClass, RevisionPreview['requirements']>()
    for (const r of preview.requirements) m.set(r.classification, [...(m.get(r.classification) ?? []), r])
    return m
  }, [preview.requirements])
  const affectedSections = useMemo(
    () => [...new Set(preview.requirements.filter((r) => r.classification !== 'COMMON_COMPATIBLE' && r.stage !== 'TEST_BEFORE'
      && r.stage !== 'TEST_AFTER').map((r) => r.section_name ?? 'Unassigned section'))].sort(),
    [preview.requirements],
  )
  const effects = Object.entries(preview.visit_effects ?? {})

  return (
    <section className={`revision-impact${stale ? ' revision-impact-stale' : ''}`} aria-label="Maintenance impact"
      data-testid="revision-impact">
      {stale && <p className="form-error" role="alert">The inputs changed after this preview. Preview again before confirming.</p>}
      <h3 className="revision-impact-title">
        {preview.kind === 'NO_OP' && 'No change - nothing would be recorded.'}
        {preview.kind === 'EFFECTIVE_START_CORRECTION' &&
          'Effective-start correction only: the maintenance scope, evidence, sign-offs and Ready status are unchanged.'}
        {preview.kind === 'SCOPE_REVISION' &&
          `Scope revision ${preview.from.schedule_variant} → ${preview.to.schedule_variant} (scope v${preview.from_package_version} → v${preview.from_package_version + 1})`}
      </h3>

      {preview.blockers.map((b) => (
        <div key={b.code} className="form-error revision-blocker" role="alert" data-testid={`blocker-${b.code}`}>
          <strong>{b.code === 'TEST_BEFORE_POLICY_CONFLICT' ? 'Test Before conversion conflict' : b.code}</strong>: {b.message}
        </div>
      ))}

      {preview.kind === 'SCOPE_REVISION' && (
        <>
          <div className="revision-counts" data-testid="revision-counts">
            {(['COMMON_COMPATIBLE', 'NEW', 'RETIRED', 'INCOMPATIBLE'] as RequirementClass[]).map((c) => (
              <Tag key={c} tone={CLASS_TONE[c]}>{CLASS_LABEL[c]}: {preview.counts?.[c] ?? byClass.get(c)?.length ?? 0}</Tag>
            ))}
          </div>

          {preview.fresh_test_after_required && (
            <p className="planning-note" data-testid="fresh-test-after">
              A fresh Test After is required for the new scope. Previous Test After forms become history and do not count.
            </p>
          )}

          {effects.length > 0 && (
            <div data-testid="readiness-effects">
              <h4>Readiness</h4>
              <ul>{effects.map(([k, v]) => <li key={k}><strong>{k.replace(/_/g, ' ')}</strong>: {v}</li>)}</ul>
            </div>
          )}

          <div data-testid="affected-sections">
            <h4>Affected sections and sign-offs</h4>
            {affectedSections.length === 0 && preview.signoffs.length === 0 && <p className="cell-muted">No section is affected.</p>}
            {affectedSections.length > 0 && <p>Sections with changed requirements: {affectedSections.join(', ')}</p>}
            {preview.signoffs.length > 0 && (
              <ul>
                {preview.signoffs.map((s) => (
                  <li key={s.signoff_id}>
                    {s.section_name ?? `Section ${s.section_id}`}:{' '}
                    {s.action === 'CARRY_FORWARD'
                      ? <Tag tone="success">Sign-off carried forward (section unchanged)</Tag>
                      : <Tag tone="warn">Sign-off superseded - section must be signed again</Tag>}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </>
      )}

      <div data-testid="outstanding-defects">
        <h4>Outstanding defects</h4>
        {(preview.outstanding_defects ?? []).length === 0
          ? <p className="cell-muted">No unresolved defect bookings.</p>
          : (
            <>
              <p>These stay open after the revision and still block readiness:</p>
              <ul>
                {preview.outstanding_defects!.map((d) => (
                  <li key={d.booking_id}>#{d.booking_id} {d.description} <span className="cell-muted">({d.sections.join(', ') || d.booking_source})</span></li>
                ))}
              </ul>
            </>
          )}
      </div>

      {preview.kind === 'SCOPE_REVISION' && (
        <div data-testid="requirement-lists">
          {(['INCOMPATIBLE', 'NEW', 'RETIRED', 'COMMON_COMPATIBLE'] as RequirementClass[]).map((c) => {
            const rows = byClass.get(c) ?? []
            if (rows.length === 0) return null
            return (
              <details key={c} open={c !== 'COMMON_COMPATIBLE' && rows.length <= 25}>
                <summary>{CLASS_LABEL[c]} ({rows.length})</summary>
                <table className="data-table">
                  <thead><tr><th scope="col">Stage</th><th scope="col">Section</th><th scope="col">Item</th><th scope="col">Why</th></tr></thead>
                  <tbody>
                    {rows.map((r, i) => (
                      <tr key={`${c}-${i}`}>
                        <td>{STAGE_LABEL[r.stage ?? ''] ?? (r.stage || 'Major')}</td>
                        <td>{r.section_name ?? '—'}</td>
                        <td>{r.equipment ?? r.template_name ?? `Template ${r.template_id}`}{r.maintenance_type ? ` (${r.maintenance_type})` : ''}</td>
                        <td className="cell-muted">{r.reason.replace(/_/g, ' ').toLowerCase()}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </details>
            )
          })}
        </div>
      )}

      {preview.warnings.length > 0 && <ul className="cell-muted">{preview.warnings.map((w) => <li key={w}>{w}</li>)}</ul>}
    </section>
  )
}
