import { Fragment, useCallback, useEffect, useMemo, useState } from 'react'
import { ApiError, friendlyErrorMessage } from '../api/client'
import { assignInitialSchedule, getPlanningHistory, listPlanningVisits, listScheduleOptions } from '../api/planning'
import { useAuth } from '../auth/useAuth'
import { canAssignSchedule, canReviseSchedule, isPpioMember } from '../auth/permissions'
import { RevisionHistory } from '../components/planning/RevisionHistory'
import { ScheduleRevisionDialog } from '../components/planning/ScheduleRevisionDialog'
import { PageHeader } from '../components/ui/PageHeader'
import { IstDateTimeInput } from '../components/ui/IstDateTimeInput'
import { ButtonLabel, EmptyState, ErrorState, LoadingState } from '../components/ui/States'
import { Tag } from '../components/ui/StatusBadge'
import { formatDateTimeShort } from '../lib/format'
import { localDateTimeToIso, nowLocalDateTimeValue, toLocalDateTimeValue } from '../lib/localDateTime'
import type { PlanningHistoryEntry, PlanningVisit, ScheduleFamily, ScheduleOption, ScheduleVariant } from '../types'

type Filter = 'unplanned' | 'planned' | 'all'

const FILTERS: { value: Filter; label: string }[] = [
  { value: 'unplanned', label: 'Awaiting planning' },
  { value: 'planned', label: 'Planned' },
  { value: 'all', label: 'All in shed' },
]

/** A planning failure, in the user's terms. BL-DCMS unreachable is the common transient case. */
function planningError(err: unknown): string {
  if (err instanceof ApiError && (err.status === 502 || err.status === 503)) {
    return 'BL-DCMS could not be reached, so the work package could not be generated. Nothing was saved - the locomotive is still awaiting planning. Try again shortly.'
  }
  return friendlyErrorMessage(err)
}

/**
 * PPIO Schedule Planning (Phase 1).
 *
 * Shed In records only that a locomotive arrived. PPIO then assigns the schedule here: the server
 * writes the schedule, the workflow stages and the frozen checksheet work package in one
 * transaction (all or nothing) and records who planned it and when. The effective start may be
 * retrospective - never before Shed In - and is kept apart from the server's own audit time.
 *
 * Phase 2: PPIO (Supervisor or Technician) may REVISE an assigned schedule - preview the maintenance impact,
 * then confirm that exact preview. Admin may assign but never revise; SHIFT Supervisors read only.
 */
export function SchedulePlanningPage() {
  const { user } = useAuth()
  const mayAssign = canAssignSchedule(user)
  const mayRevise = canReviseSchedule(user)
  const [revising, setRevising] = useState<PlanningVisit | null>(null)
  const [filter, setFilter] = useState<Filter>('unplanned')
  const [rows, setRows] = useState<PlanningVisit[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<{ message: string; unauthorized: boolean } | null>(null)
  const [options, setOptions] = useState<ScheduleOption[]>([])
  const [assigning, setAssigning] = useState<PlanningVisit | null>(null)
  const [success, setSuccess] = useState<string | null>(null)
  const [history, setHistory] = useState<Record<number, PlanningHistoryEntry[] | 'loading' | { error: string }>>({})

  const load = useCallback(() => {
    setLoading(true)
    setError(null)
    listPlanningVisits(filter)
      .then(setRows)
      .catch((err) =>
        setError({ message: friendlyErrorMessage(err), unauthorized: err instanceof ApiError && err.status === 403 }),
      )
      .finally(() => setLoading(false))
  }, [filter])

  useEffect(() => {
    load()
  }, [load])

  useEffect(() => {
    listScheduleOptions().then(setOptions).catch(() => setOptions([]))
  }, [])

  function toggleHistory(visitId: number) {
    if (history[visitId]) {
      setHistory(({ [visitId]: _omit, ...rest }) => rest)
      return
    }
    setHistory((h) => ({ ...h, [visitId]: 'loading' }))
    getPlanningHistory(visitId)
      .then((entries) => setHistory((h) => ({ ...h, [visitId]: entries })))
      .catch((err) => setHistory((h) => ({ ...h, [visitId]: { error: friendlyErrorMessage(err) } })))
  }

  const unplannedCount = rows.filter((r) => r.planning_status === 'UNPLANNED').length

  return (
    <div className="schedule-planning-page">
      <PageHeader
        title="Schedule Planning"
        description="Assign the maintenance schedule for locomotives that have been shed in. Assigning a schedule creates the visit's checksheet work package and workflow stages together."
        meta={
          <span className="cell-muted">
            {mayAssign ? 'You can assign schedules (PPIO).' : 'Read-only: schedules are assigned by PPIO.'}
          </span>
        }
      />

      <div className="planning-note" role="note" data-testid="phase2-note">
        {mayRevise
          ? 'You can revise an assigned schedule or correct its effective start. Every revision is previewed first, needs a reason, and is recorded in the visit history.'
          : isPpioMember(user)
            ? 'Schedule revision is not enabled yet.'
            : 'Schedule revisions are made by PPIO. This page shows the current schedule and its revision history.'}
      </div>

      {success && (
        <div className="form-success" role="status">
          {success}
        </div>
      )}

      <div className="panel">
        <div className="planning-toolbar">
          <div className="segmented" role="group" aria-label="Filter by planning status">
            {FILTERS.map((f) => (
              <button
                key={f.value}
                type="button"
                className={`segmented-option${filter === f.value ? ' segmented-option-active' : ''}`}
                aria-pressed={filter === f.value}
                onClick={() => setFilter(f.value)}
              >
                {f.label}
              </button>
            ))}
          </div>
          {filter !== 'planned' && !loading && (
            <span className="cell-muted" data-testid="unplanned-count">
              {unplannedCount} awaiting planning
            </span>
          )}
        </div>

        {loading && <LoadingState label="Loading locomotives in shed…" />}
        {error && (
          <ErrorState message={error.message} variant={error.unauthorized ? 'unauthorized' : 'error'} onRetry={load} />
        )}
        {!loading && !error && rows.length === 0 && (
          <EmptyState
            title={filter === 'unplanned' ? 'No locomotive is awaiting planning.' : 'No locomotives match.'}
            description="Locomotives appear here as soon as they are shed in."
          />
        )}
        {!loading && !error && rows.length > 0 && (
          <div className="table-scroll">
            <table className="data-table planning-table">
              <thead>
                <tr>
                  <th scope="col">Loco</th>
                  <th scope="col">Model</th>
                  <th scope="col">Shed In</th>
                  <th scope="col">Schedule</th>
                  <th scope="col">Effective from</th>
                  <th scope="col">Planned by</th>
                  <th scope="col" className="planning-num">Checksheets</th>
                  <th scope="col">Actions</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => {
                  const h = history[r.id]
                  return (
                    <Fragment key={r.id}>
                      <tr className={r.planning_status === 'UNPLANNED' ? 'row-attention' : undefined}>
                        <td>
                          <span className="loco-number">{r.loco_number}</span>
                        </td>
                        <td className="cell-muted">{r.loco_model ?? '—'}</td>
                        <td className="cell-muted">{formatDateTimeShort(r.arrival_at)}</td>
                        <td>
                          {r.planning_status === 'UNPLANNED' ? (
                            <Tag tone="warn">Awaiting PPIO</Tag>
                          ) : (
                            <>
                              <strong>{r.schedule_variant}</strong>{' '}
                              {r.planned_via === 'SHED_IN_LEGACY' && (
                                <span className="cell-muted" title="Schedule chosen at Shed In, before PPIO planning">
                                  (set at Shed In)
                                </span>
                              )}
                            </>
                          )}
                        </td>
                        <td className="cell-muted">
                          {(r.current_effective_from ?? r.effective_from) ? formatDateTimeShort((r.current_effective_from ?? r.effective_from)!) : '—'}
                          {r.scope_revised && <div className="cell-subtle">revised scope v{r.package_version}</div>}
                          {!r.scope_revised && (r.schedule_revision ?? 0) > 1 && <div className="cell-subtle">revision {r.schedule_revision}</div>}
                        </td>
                        <td className="cell-muted">
                          {r.assigned_by ? (
                            <>
                              {r.assigned_by}
                              {r.assigned_at && <div className="cell-subtle">recorded {formatDateTimeShort(r.assigned_at)}</div>}
                            </>
                          ) : (
                            '—'
                          )}
                        </td>
                        <td className="planning-num">{r.planning_status === 'UNPLANNED' ? '—' : r.requirement_count}</td>
                        <td className="cell-actions">
                          <div className="shed-row-actions-buttons">
                            {mayAssign && r.can_assign && (
                              <button
                                type="button"
                                className="btn btn-primary btn-small"
                                onClick={() => {
                                  setSuccess(null)
                                  setAssigning(r)
                                }}
                              >
                                Assign schedule
                              </button>
                            )}
                            {mayRevise && r.can_revise && (
                              <button
                                type="button"
                                className="btn btn-primary btn-small"
                                onClick={() => {
                                  setSuccess(null)
                                  setRevising(r)
                                }}
                              >
                                Revise schedule
                              </button>
                            )}
                            <button
                              type="button"
                              className="btn btn-secondary btn-small"
                              aria-expanded={Boolean(h)}
                              onClick={() => toggleHistory(r.id)}
                            >
                              {h ? 'Hide history' : 'History'}
                            </button>
                          </div>
                        </td>
                      </tr>
                      {h && (
                        <tr className="planning-history-row">
                          <td colSpan={8}>
                            {h === 'loading' ? (
                              <LoadingState label="Loading planning history…" />
                            ) : 'error' in h ? (
                              <p className="form-error">{h.error}</p>
                            ) : (
                              <>
                                <PlanningHistoryList entries={h} />
                                {r.planning_status === 'PLANNED' && <RevisionHistory visitId={r.id} />}
                              </>
                            )}
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {revising && (
        <ScheduleRevisionDialog
          visit={revising}
          options={options}
          onCancel={() => setRevising(null)}
          onRevised={(result) => {
            setRevising(null)
            setSuccess(
              result.applied
                ? `${revising.loco_number}: ${result.kind === 'EFFECTIVE_START_CORRECTION' ? 'effective start corrected' : `schedule revised to ${result.to.schedule_variant}`} (revision ${result.revision}${result.package_version ? `, scope v${result.package_version}` : ''}).`
                : `${revising.loco_number}: nothing changed.`,
            )
            setHistory(({ [revising.id]: _omit, ...rest }) => rest)
            load()
          }}
        />
      )}

      {assigning && (
        <AssignScheduleDialog
          visit={assigning}
          options={options}
          onCancel={() => setAssigning(null)}
          onAssigned={(result) => {
            setAssigning(null)
            setSuccess(
              `${result.loco_number} planned as ${result.schedule_variant}: ${result.requirement_count} checksheet requirement(s)` +
                (result.stage_count ? ` and ${result.stage_count} workflow stage(s)` : '') +
                ' created.',
            )
            setHistory(({ [result.id]: _omit, ...rest }) => rest)
            load()
          }}
        />
      )}
    </div>
  )
}

function PlanningHistoryList({ entries }: { entries: PlanningHistoryEntry[] }) {
  if (entries.length === 0) return <p className="cell-muted">No planning history.</p>
  return (
    <ol className="planning-history" aria-label="Planning history">
      {entries.map((e) => (
        <li key={e.event_id}>
          <strong>{e.description}</strong>
          <span className="cell-muted">
            {' '}
            by {e.actor ?? 'system'}
            {e.actor_section ? ` (${e.actor_section}${e.actor_role ? `, ${e.actor_role}` : ''})` : ''}
          </span>
          <div className="cell-subtle">
            {e.effective_from && <>Effective from {formatDateTimeShort(e.effective_from)} · </>}
            Recorded {formatDateTimeShort(e.recorded_at)}
          </div>
          {e.remarks && <div className="cell-subtle">Remarks: {e.remarks}</div>}
        </li>
      ))}
    </ol>
  )
}

function AssignScheduleDialog({
  visit,
  options,
  onCancel,
  onAssigned,
}: {
  visit: PlanningVisit
  options: ScheduleOption[]
  onCancel: () => void
  onAssigned: (result: PlanningVisit) => void
}) {
  const [choice, setChoice] = useState<string>('')
  const [effective, setEffective] = useState(() => nowLocalDateTimeValue())
  const [remarks, setRemarks] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const arrivalValue = useMemo(() => toLocalDateTimeValue(new Date(visit.arrival_at)), [visit.arrival_at])

  function submit() {
    const [family, variant] = choice.split('/') as [ScheduleFamily, ScheduleVariant]
    if (!choice) {
      setError('Select a schedule.')
      return
    }
    const iso = localDateTimeToIso(effective)
    if (!iso) {
      setError('Enter a valid effective start date and a 24-hour time (HH:mm, IST).')
      return
    }
    if (new Date(iso).getTime() < new Date(visit.arrival_at).getTime() - 59_000) {
      setError('The effective start cannot be before the Shed In time.')
      return
    }
    setError(null)
    setBusy(true)
    assignInitialSchedule(visit.id, {
      schedule_family: family,
      schedule_variant: variant,
      effective_from: iso,
      remarks: remarks.trim() || null,
    })
      .then(onAssigned)
      .catch((err) => setError(planningError(err)))
      .finally(() => setBusy(false))
  }

  return (
    <div className="modal-backdrop" role="presentation" onClick={busy ? undefined : onCancel}>
      <div
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-label={`Assign schedule for ${visit.loco_number}`}
        onClick={(e) => e.stopPropagation()}
      >
        <h2 className="modal-title">Assign schedule - {visit.loco_number}</h2>
        <p className="modal-description">
          Shed In {formatDateTimeShort(visit.arrival_at)}
          {visit.loco_model ? ` · ${visit.loco_model}` : ''}. Assigning creates this visit's checksheet work package and
          workflow stages. It cannot be changed afterwards in this release.
        </p>

        <div className="field">
          <label className="field-label field-label-required" htmlFor="planning-schedule">
            Schedule
          </label>
          <select id="planning-schedule" value={choice} aria-required="true" onChange={(e) => setChoice(e.target.value)}>
            <option value="">-- Select schedule --</option>
            {options.map((o) => (
              <optgroup key={o.schedule_family} label={o.schedule_family === 'MINOR' ? 'Minor' : 'Major'}>
                {o.schedule_variants.map((v) => (
                  <option key={v} value={`${o.schedule_family}/${v}`}>
                    {v}
                  </option>
                ))}
              </optgroup>
            ))}
          </select>
        </div>

        <div className="field">
          <label className="field-label field-label-required" htmlFor="planning-effective">
            Effective maintenance start
          </label>
          <IstDateTimeInput id="planning-effective" value={effective} required onChange={setEffective} />
          <p className="field-hint">
            May be earlier than now (for example 08:00 when planned at 10:00), but not before Shed In. It does not
            start the schedule - SHIFT still records Start Schedule after Test Before. The time you assign is recorded
            separately.{' '}
            <button type="button" className="btn btn-secondary btn-small" onClick={() => setEffective(arrivalValue)}>
              Use Shed In time
            </button>
          </p>
        </div>

        <div className="field">
          <label className="field-label" htmlFor="planning-remarks">
            Remarks (optional)
          </label>
          <textarea
            id="planning-remarks"
            rows={2}
            maxLength={1000}
            value={remarks}
            onChange={(e) => setRemarks(e.target.value)}
          />
        </div>

        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}

        <div className="modal-actions">
          <button type="button" className="btn btn-secondary" onClick={onCancel} disabled={busy}>
            Cancel
          </button>
          <button type="button" className="btn btn-primary" onClick={submit} disabled={busy} aria-busy={busy}>
            <ButtonLabel busy={busy} label="Assign schedule" busyLabel="Assigning…" />
          </button>
        </div>
      </div>
    </div>
  )
}
