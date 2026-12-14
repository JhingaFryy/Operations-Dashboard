import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  asChecksheetsIncompleteDetail,
  asShedOutBlockedDetail,
  completeSchedule,
  listCurrentShedVisits,
  markReady,
  shedOut,
  startSchedule,
  type ChecksheetsIncompleteDetail,
  type ShedOutBlockedDetail,
} from '../api/shedVisits'
import { ChecksheetBlockerNotice } from '../components/shed/ChecksheetBlockerNotice'
import { ShedOutBlockerNotice } from '../components/shed/ShedOutBlockerNotice'
import { ApiError, friendlyErrorMessage } from '../api/client'
import { orderShedVisitsByArrivalDesc } from '../lib/shedVisitOrder'
import { ScheduleActionDialog } from '../components/shed/ScheduleActionDialog'
import { ScheduleStartDialog } from '../components/shed/ScheduleStartDialog'
import { useAuth } from '../auth/useAuth'
import { canManageLocoMovement, canManageLocomotives, canShedIn } from '../auth/permissions'
import { ShedInForm } from '../components/shed/ShedInForm'
import { PageHeader } from '../components/ui/PageHeader'
import { EmptyState, ErrorState, LoadingState, RefreshIndicator } from '../components/ui/States'
import { formatDateTime, formatDateTimeLines, formatSchedule } from '../lib/format'
import { formatDuration } from '../lib/localDateTime'
import type { CurrentShedVisit, OperationalPhase, ShedVisitAction } from '../types'

/** The shed movement register: what is in the shed right now, plus Shed In
 * entry. Presented as a dense table because this is the register operators
 * scan and compare down a column; the card presentation of the same data
 * lives on the Overview page. */

const PHASE_CLASS: Record<OperationalPhase, string> = {
  SPARE: 'phase-chip-spare',
  SCHEDULE_IN_PROGRESS: 'phase-chip-in-progress',
  INSPECTION_COMPLETED: 'phase-chip-inspection-complete',
  READY: 'phase-chip-ready',
  SHED_OUT: 'phase-chip-shed-out',
}

const ACTION_LABEL: Record<ShedVisitAction, string> = {
  START_SCHEDULE: 'Start Schedule',
  COMPLETE_SCHEDULE: 'Complete Schedule',
  MARK_READY: 'Mark Ready',
  SHED_OUT: 'Shed Out',
}

/** A MINOR visit's start is the inspection start: it goes through ScheduleStartDialog (which asks
 *  the server first) and is labelled by the server, never the plain Start Schedule dialog. */
function isMinorStart(visit: CurrentShedVisit, action: ShedVisitAction): boolean {
  return action === 'START_SCHEDULE' && visit.schedule_family === 'MINOR'
}

/** Each phase has exactly one timing worth showing in a dense table row. The duration's own
 *  spaces are non-breaking: the cell may wrap after the label, never inside "2h 14m". */
function phaseTimingSummary(visit: CurrentShedVisit): string {
  const t = visit.timings
  const whole = (seconds: number | null) => formatDuration(seconds).replace(/ /g, '\u00A0')
  switch (visit.operational_phase) {
    case 'SPARE':
      return `Waiting ${whole(t.waiting_seconds)}`
    case 'SCHEDULE_IN_PROGRESS':
      return `Elapsed ${whole(t.schedule_seconds)}`
    case 'INSPECTION_COMPLETED':
      return `Inspection ${whole(t.schedule_seconds)}`
    case 'READY':
      return `Schedule ${whole(t.schedule_seconds)}`
    default:
      return `Total ${whole(t.total_seconds)}`
  }
}

/** Arrival on two lines - "23 Oct 2026" over "10:00 IST" - so the column stays narrow without the
 *  time breaking mid-value. Same IST conversion and 24-hour clock as formatDateTime. */
function ArrivalTime({ iso }: { iso: string }) {
  const lines = formatDateTimeLines(iso)
  if (!lines) return <>{formatDateTime(iso)}</>
  return (
    <time className="cell-datetime" dateTime={iso}>
      <span>{lines.date}</span> <span>{lines.time}</span>
    </time>
  )
}

/** Copy for the shared confirmation dialog, per action. */
const ACTION_DIALOG: Record<
  ShedVisitAction,
  { title: string; description: string; label: string; confirmLabel: string }
> = {
  START_SCHEDULE: {
    title: 'Start Schedule',
    description: 'Records the authoritative start of schedule work for this locomotive.',
    label: 'Schedule Start Date/Time',
    confirmLabel: 'Start Schedule',
  },
  COMPLETE_SCHEDULE: {
    title: 'Complete Schedule',
    description:
      'Minor schedule: records that the actual inspection is complete - Test After comes next, and the locomotive is not Ready yet. Major schedule: records that the schedule is complete. Shed Out still checks bookings and checksheets separately.',
    label: 'Schedule Completion Date/Time',
    confirmLabel: 'Complete Schedule',
  },
  MARK_READY: {
    title: 'Mark Ready',
    description:
      'Records that the locomotive is Ready after Test After. Test After must already be completed - it is always required for a Minor schedule.',
    label: 'Ready Date/Time',
    confirmLabel: 'Mark Ready',
  },
  SHED_OUT: {
    title: 'Shed Out',
    description: 'Closes this visit and records the departure.',
    label: 'Departure Date/Time',
    confirmLabel: 'Shed Out',
  },
}

export function ShedMovementPage() {
  const { user } = useAuth()
  // EVERY mutation on this page is a locomotive MOVEMENT action - Shed In, Start Schedule,
  // Complete Schedule, Mark Ready, Shed Out - so one capability gates all of them. Read from the
  // server's resolved answer (capabilities.can_manage_loco_movement), never from a section code:
  // a planning account like PPIO is read-only here, and so is any Supervisor outside a movement
  // section. The routes behind these controls each return 403 independently
  // (app/core/authz.require_loco_movement), so this is about not offering an action that would
  // be refused - not about security.
  const mayMove = canManageLocoMovement(user)
  // PPIO centralized planning (D8): Shed In is its own capability. SHIFT and Admin have both; a
  // PPIO member (Supervisor or Technician) may Shed In and nothing else on this page.
  const mayShedIn = canShedIn(user)
  const [visits, setVisits] = useState<CurrentShedVisit[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<{ message: string; unauthorized: boolean } | null>(null)
  const [showForm, setShowForm] = useState(false)
  const [successMessage, setSuccessMessage] = useState<string | null>(null)
  const [search, setSearch] = useState('')
  const [pendingAction, setPendingAction] = useState<
    { visit: CurrentShedVisit; action: ShedVisitAction } | null
  >(null)
  const [actionBusy, setActionBusy] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  // MINOR schedule start: the shared dialog that asks the server what is allowed first.
  const [startVisit, setStartVisit] = useState<CurrentShedVisit | null>(null)
  // Ready refused because required checksheets are outstanding: kept as its own structured state
  // so the dialog can say which ones, instead of a generic "that conflicts with existing data".
  const [checksheetBlocker, setChecksheetBlocker] = useState<ChecksheetsIncompleteDetail | null>(null)
  // Shed Out refused by one of its gates: shown gate by gate, never as a bare "not eligible".
  const [shedOutBlocker, setShedOutBlocker] = useState<ShedOutBlockedDetail | null>(null)

  const runPendingAction = async (isoTimestamp: string) => {
    if (!pendingAction) return
    const { visit, action } = pendingAction
    setActionBusy(true)
    setActionError(null)
    setChecksheetBlocker(null)
    setShedOutBlocker(null)
    try {
      if (action === 'START_SCHEDULE') {
        await startSchedule(visit.id, isoTimestamp)
        setSuccessMessage(`Schedule started for ${visit.loco_number}.`)
      } else if (action === 'COMPLETE_SCHEDULE') {
        const result = await completeSchedule(visit.id, isoTimestamp)
        setSuccessMessage(
          result.operational_phase === 'INSPECTION_COMPLETED'
            ? `Inspection completed for ${visit.loco_number}. Test After is next.`
            : `Schedule completed for ${visit.loco_number}.`,
        )
      } else if (action === 'MARK_READY') {
        await markReady(visit.id, isoTimestamp)
        setSuccessMessage(`${visit.loco_number} is Ready.`)
      } else {
        await shedOut(visit.id, { departed_at: isoTimestamp })
        setSuccessMessage(`${visit.loco_number} has been shed out.`)
      }
      setPendingAction(null)
      // Refetch: phase, available actions and every timing are server-derived, so the server's
      // answer is the only correct post-action state.
      loadVisits()
    } catch (err) {
      const blocker = asChecksheetsIncompleteDetail(err)
      const shedOutBlocked = asShedOutBlockedDetail(err)
      setChecksheetBlocker(blocker)
      setShedOutBlocker(shedOutBlocked)
      // The specific message whenever the backend gave one; the generic wording is reserved for
      // failures that genuinely carry nothing more specific.
      setActionError(blocker?.message ?? shedOutBlocked?.message ?? friendlyErrorMessage(err))
    } finally {
      setActionBusy(false)
    }
  }


  // After the first successful load, a refetch (e.g. following a Shed In or schedule action) keeps
  // the register on screen with a small "Updating…" indicator instead of blanking to a loader.
  const [loaded, setLoaded] = useState(false)

  const loadVisits = useCallback(() => {
    setLoading(true)
    setError(null)
    listCurrentShedVisits()
      .then((result) => {
        setVisits(result)
        setLoaded(true)
      })
      .catch((err) =>
        setError({
          message: friendlyErrorMessage(err),
          unauthorized: err instanceof ApiError && err.status === 403,
        }),
      )
      .finally(() => setLoading(false))
  }, [])

  useEffect(() => {
    loadVisits()
  }, [loadVisits])

  const initialLoading = loading && !loaded
  const refreshing = loading && loaded

  // Client-side narrowing of the already-loaded register only; the request
  // takes no query parameters and is unchanged.
  //
  // ORDERED EXPLICITLY, newest arrival first, AFTER filtering - so the visible rows are in Shed-In
  // chronology whether or not a search is active. This page was already correct, but only because it
  // rendered the response in the order it arrived; stating the rule here means it cannot quietly
  // change if the endpoint's ordering ever does, and it is the same shared comparator the Overview
  // uses so the two pages cannot disagree about the same data.
  const filtered = useMemo(() => {
    const term = search.trim().toLowerCase()
    const matching = term
      ? visits.filter((v) => v.loco_number.toLowerCase().includes(term))
      : visits
    return orderShedVisitsByArrivalDesc(matching)
  }, [visits, search])

  return (
    <div className="shed-movement-page">
      <PageHeader
        title="Shed Movement"
        description="Locomotives currently in the shed, and Shed In entry."
        actions={
          mayShedIn ? (
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => {
                setSuccessMessage(null)
                setShowForm((v) => !v)
              }}
            >
              {showForm ? 'Close' : 'Shed In'}
            </button>
          ) : undefined
        }
      />

      {successMessage && (
        <div className="form-success" role="status">
          {successMessage}
        </div>
      )}

      {mayShedIn && showForm && (
        <div className="panel">
          <ShedInForm
            canAddLocomotive={canManageLocomotives(user)}
            onSuccess={(message) => {
              setSuccessMessage(message)
              loadVisits()
              setShowForm(false)
            }}
          />
        </div>
      )}

      <div className="panel">
        {/* Toolbar: heading, live count and the search control on one row,
            flush above the table rather than a control floating in its own
            box. Search narrows the already-loaded register client-side. */}
        <div className="table-toolbar">
          <div className="table-toolbar-heading">
            <h2 className="section-title">Currently In Shed</h2>
            {refreshing && <RefreshIndicator />}
            {!initialLoading && !error && visits.length > 0 && (
              <span className="table-toolbar-count">
                {filtered.length === visits.length
                  ? `${visits.length} locomotive${visits.length === 1 ? '' : 's'}`
                  : `${filtered.length} of ${visits.length} shown`}
              </span>
            )}
          </div>

          {!initialLoading && !error && visits.length > 0 && (
            <div className="table-toolbar-controls">
              <div className="field field-inline">
                <label className="field-label" htmlFor="shed-movement-search">
                  Find locomotive
                </label>
                <input
                  id="shed-movement-search"
                  type="search"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Loco number…"
                />
              </div>
            </div>
          )}
        </div>

        {initialLoading && <LoadingState layout="list" label="Loading current shed visits…" />}

        {error && (
          <ErrorState
            message={error.message}
            variant={error.unauthorized ? 'unauthorized' : 'error'}
            onRetry={loadVisits}
          />
        )}

        {!initialLoading && !error && visits.length === 0 && (
          <EmptyState
            title="No locomotives are currently in the shed."
            description={
              mayShedIn
                ? 'Use Shed In above to record an arrival.'
                : 'Locomotives appear here once they are shed in.'
            }
          />
        )}

        {!initialLoading && !error && visits.length > 0 && filtered.length === 0 && (
          <EmptyState title="No locomotive matches that number" description="Clear the search to see the full register." />
        )}

        {!initialLoading && !error && filtered.length > 0 && (
          // Below the width the register needs (narrow windows, high zoom) this region scrolls
          // sideways - explicitly, never clipping: it is focusable so the keyboard can scroll it too.
          <div className="table-scroll shed-visits-scroll" role="region" aria-label="Currently in shed" tabIndex={0}>
            <table className="data-table shed-visits-table">
              <thead>
                <tr>
                  <th scope="col">Locomotive</th>
                  <th scope="col">Schedule</th>
                  <th scope="col">Arrival Condition</th>
                  <th scope="col">Arrival</th>
                  <th scope="col">Phase</th>
                  <th scope="col">Timing</th>
                  <th scope="col" className="shed-col-count">Bookings</th>
                  <th scope="col" className="shed-col-count">Pending Bookings</th>
                  <th scope="col" className="shed-col-actions">Actions</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((v) => (
                  <tr key={v.id} className={v.pending_booking_count > 0 ? 'row-attention' : undefined}>
                    <td>
                      <span className="loco-number">{v.loco_number}</span>
                    </td>
                    <td>
                      {v.planning_status === 'UNPLANNED' ? (
                        <span className="planning-chip planning-chip-unplanned" title="Awaiting schedule assignment by PPIO.">
                          Awaiting PPIO
                        </span>
                      ) : (
                        formatSchedule(v.schedule_family, v.schedule_variant)
                      )}
                    </td>
                    <td className="cell-muted shed-col-condition">{v.arrival_condition ?? '—'}</td>
                    <td className="cell-muted">
                      <ArrivalTime iso={v.arrival_at} />
                    </td>
                    <td>
                      {/* Phase and its label come from the server's single derivation
                          (app/services/shed_visit_phase.py) - never recomputed here. */}
                      <span className={`phase-chip ${PHASE_CLASS[v.operational_phase]}`}>
                        {v.display_label}
                      </span>
                    </td>
<td className="cell-muted">{phaseTimingSummary(v)}</td>
                    <td className="numeric">{v.booking_total}</td>
                    <td className="numeric">
                      <span className={v.pending_booking_count > 0 ? 'count-attention' : undefined}>
                        {v.pending_booking_count}
                      </span>
                    </td>
                    <td className="cell-actions shed-col-actions">
                      {/* One vertical stack: the status message (when there is one), then the
                          buttons. The buttons wrap - Open Workflow sits beside the action only
                          when both fit, otherwise beneath it - so none is ever pushed out of view. */}
                      <div className="shed-row-actions">
                        {/* MINOR, Test Before not done: no start button - say why, and where to look.
                            "Check Test Before" asks the server, which offers "Complete Test Before &
                            Start Schedule Inspection" only if every required checksheet is in. */}
                        {v.schedule_start?.state === 'TEST_BEFORE_INCOMPLETE' && (
                          <p className="shed-row-actions-status">Test Before not complete</p>
                        )}
                        <div className="shed-row-actions-buttons">
                          {/* Straight from available_actions: an action invalid for this phase is
                              never rendered, so Complete Schedule cannot appear on a Spare loco.
                              And none of them is offered at all without movement capability - the
                              register stays fully readable, it simply has no actions. */}
                          {mayMove &&
                            v.available_actions.map((action) => (
                              <button
                                key={action}
                                type="button"
                                className={`btn btn-small ${action === 'SHED_OUT' ? 'btn-secondary' : 'btn-primary'}`}
                                disabled={actionBusy}
                                onClick={() =>
                                  isMinorStart(v, action) ? setStartVisit(v) : setPendingAction({ visit: v, action })
                                }
                              >
                                {isMinorStart(v, action)
                                  ? v.schedule_start?.action_label ?? 'Start Schedule Inspection'
                                  : ACTION_LABEL[action]}
                              </button>
                            ))}
                          {mayMove && v.schedule_start?.state === 'TEST_BEFORE_INCOMPLETE' && (
                            <button
                              type="button"
                              className="btn btn-secondary btn-small"
                              disabled={actionBusy}
                              onClick={() => setStartVisit(v)}
                            >
                              Check Test Before
                            </button>
                          )}
                          {/* Read-only navigation, deliberately NOT gated: the workflow page is
                              something PPIO should be able to open. MINOR and MAJOR visits both have a
                              workflow page (MAJOR: no stages - its work package and checksheets, plus the
                              Admin-only, password-verified Delete Shed In). Only an unclassified visit has
                              none. */}
                          {v.schedule_family === 'MINOR' || v.schedule_family === 'MAJOR' ? (
                            <Link className="btn btn-secondary btn-small" to={`/shed-visits/${v.id}/workflow`}>
                              Open Workflow
                            </Link>
                          ) : (
                            <button
                              type="button"
                              className="btn btn-secondary btn-small"
                              disabled
                              title="This visit has no schedule family, so there is no workflow to open."
                            >
                              Open Workflow
                            </button>
                          )}
                        </div>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {mayMove && startVisit && (
        <ScheduleStartDialog
          visitId={startVisit.id}
          locoNumber={startVisit.loco_number}
          detailsHref={`/shed-visits/${startVisit.id}/workflow`}
          detailsIsRoute
          onDone={(result) => {
            setSuccessMessage(
              result.outcome === 'ALREADY_STARTED'
                ? `Schedule Inspection had already started for ${startVisit.loco_number}.`
                : result.test_before_completed
                  ? `Test Before completed and Schedule Inspection started for ${startVisit.loco_number}.`
                  : `Schedule Inspection started for ${startVisit.loco_number}.`,
            )
            setStartVisit(null)
            // Phase, label, actions and timings are server-derived - refetch, never patch locally.
            loadVisits()
          }}
          onCancel={() => setStartVisit(null)}
        />
      )}

      {/* Belt and braces: the only way to set pendingAction is a button that `mayMove` already
          gates, so this can never be reached without it - but a confirm dialog for an action the
          account cannot perform is not a thing that should be constructible at all. */}
      {mayMove && pendingAction && (
        <ScheduleActionDialog
          title={`${ACTION_DIALOG[pendingAction.action].title} — ${pendingAction.visit.loco_number}`}
          description={ACTION_DIALOG[pendingAction.action].description}
          label={ACTION_DIALOG[pendingAction.action].label}
          confirmLabel={ACTION_DIALOG[pendingAction.action].confirmLabel}
          busy={actionBusy}
          error={actionError}
          errorDetail={
            shedOutBlocker ? (
              <ShedOutBlockerNotice detail={shedOutBlocker} />
            ) : checksheetBlocker ? (
              <ChecksheetBlockerNotice detail={checksheetBlocker} />
            ) : null
          }
          onConfirm={runPendingAction}
          onCancel={() => {
            setPendingAction(null)
            setActionError(null)
            setChecksheetBlocker(null)
            setShedOutBlocker(null)
          }}
        />
      )}
    </div>
  )
}
