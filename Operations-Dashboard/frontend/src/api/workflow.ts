import { ApiError, apiFetch } from './client'
import type {
  ChecksheetIntegrationListResult,
  ChecksheetSummaryResult,
  ChecksheetWorkPackage,
  ScheduleStartReadiness,
  ScheduleStartResult,
  StageBlockedDetail,
  TestBeforeBooking,
  VisitChecksheetProgress,
  VisitReconciliationResult,
  Workflow,
  WorkflowStage,
} from '../types'

export type ScheduleInspectionBooking = TestBeforeBooking
export type TestAfterBooking = TestBeforeBooking

export function getWorkflow(visitId: number): Promise<Workflow> {
  return apiFetch<Workflow>(`/api/shed-visits/${visitId}/workflow`)
}

export function startTestBefore(visitId: number, occurredAt: string): Promise<WorkflowStage> {
  return apiFetch<WorkflowStage>(`/api/shed-visits/${visitId}/stages/test-before/start`, {
    method: 'POST',
    body: JSON.stringify({ occurred_at: occurredAt }),
  })
}

/** Skip THIS visit's Test Before (Admin / SHIFT Supervisor; reason required). Audited server-side;
 * the stage becomes SKIPPED - never completed - and Test After stays required. */
export function skipTestBefore(visitId: number, reason: string): Promise<WorkflowStage> {
  return apiFetch<WorkflowStage>(`/api/shed-visits/${visitId}/stages/test-before/skip`, {
    method: 'POST',
    body: JSON.stringify({ reason }),
  })
}

/** PPIO Phase 2D: the engineering-gated Test Before exception (server-disabled unless authorised). Sends the
 *  scope version the page rendered (X-Expected-Scope-Version): a revised-since scope is refused, nothing saved. */
export function conversionSkipTestBefore(
  visitId: number, reason: string, engineeringAuthorizationReference: string, scopeVersion: number | null,
): Promise<WorkflowStage> {
  return apiFetch<WorkflowStage>(`/api/shed-visits/${visitId}/stages/test-before/conversion-skip`, {
    method: 'POST',
    headers: scopeVersion ? { 'X-Expected-Scope-Version': String(scopeVersion) } : undefined,
    body: JSON.stringify({ reason, engineering_authorization_reference: engineeringAuthorizationReference }),
  })
}

export function completeTestBefore(visitId: number, occurredAt: string): Promise<WorkflowStage> {
  return apiFetch<WorkflowStage>(`/api/shed-visits/${visitId}/stages/test-before/complete`, {
    method: 'POST',
    body: JSON.stringify({ occurred_at: occurredAt }),
  })
}

export function listTestBeforeBookings(visitId: number): Promise<TestBeforeBooking[]> {
  return apiFetch<TestBeforeBooking[]>(`/api/shed-visits/${visitId}/test-before/bookings`)
}

// Starting the inspection: one rule for Shed Movement and this page (services/schedule_start_service.py).

/** What starting Schedule Inspection needs right now: the action to offer, or what is missing. */
export function getScheduleStart(visitId: number): Promise<ScheduleStartReadiness> {
  return apiFetch<ScheduleStartReadiness>(`/api/shed-visits/${visitId}/schedule-start`)
}

/** Completes Test Before when needed and starts Schedule Inspection (stage + phase) in one step.
 *  Safe to repeat: an already-started inspection answers outcome ALREADY_STARTED. */
export function beginScheduleInspection(visitId: number, startedAt: string): Promise<ScheduleStartResult> {
  return apiFetch<ScheduleStartResult>(`/api/shed-visits/${visitId}/schedule-start`, {
    method: 'POST',
    body: JSON.stringify({ started_at: startedAt }),
  })
}

// Schedule Inspection: start/complete, plus the read-only findings list. Minor Inspection checksheets do
// not raise bookings; the list can only show historical rows.

export function startScheduleInspection(visitId: number, occurredAt: string): Promise<WorkflowStage> {
  return apiFetch<WorkflowStage>(`/api/shed-visits/${visitId}/stages/schedule-inspection/start`, {
    method: 'POST',
    body: JSON.stringify({ occurred_at: occurredAt }),
  })
}

export function completeScheduleInspection(visitId: number, occurredAt: string): Promise<WorkflowStage> {
  return apiFetch<WorkflowStage>(`/api/shed-visits/${visitId}/stages/schedule-inspection/complete`, {
    method: 'POST',
    body: JSON.stringify({ occurred_at: occurredAt }),
  })
}

export function listScheduleInspectionBookings(visitId: number): Promise<ScheduleInspectionBooking[]> {
  return apiFetch<ScheduleInspectionBooking[]>(`/api/shed-visits/${visitId}/schedule-inspection/bookings`)
}

// Test After: start/complete, the read-only findings list, and the read-only Test Before recheck-reference
// list. Test Before / Test After findings are created only from the Android checksheet (via BL-DCMS).

export function startTestAfter(visitId: number, occurredAt: string): Promise<WorkflowStage> {
  return apiFetch<WorkflowStage>(`/api/shed-visits/${visitId}/stages/test-after/start`, {
    method: 'POST',
    body: JSON.stringify({ occurred_at: occurredAt }),
  })
}

export function completeTestAfter(visitId: number, occurredAt: string): Promise<WorkflowStage> {
  return apiFetch<WorkflowStage>(`/api/shed-visits/${visitId}/stages/test-after/complete`, {
    method: 'POST',
    body: JSON.stringify({ occurred_at: occurredAt }),
  })
}

export function listTestAfterBookings(visitId: number): Promise<TestAfterBooking[]> {
  return apiFetch<TestAfterBooking[]>(`/api/shed-visits/${visitId}/test-after/bookings`)
}

export function listTestAfterReferenceBookings(visitId: number): Promise<TestAfterBooking[]> {
  return apiFetch<TestAfterBooking[]>(`/api/shed-visits/${visitId}/test-after/reference-bookings`)
}

// Operations Dashboard Integration Phase 4: read-only BL-DCMS checksheet status/progress.
// Observation only - never starts/completes a stage. See ChecksheetProgress.tsx.

export function getVisitChecksheets(
  visitId: number,
  workflowStageType?: string,
): Promise<ChecksheetIntegrationListResult> {
  const query = workflowStageType ? `?workflow_stage_type=${encodeURIComponent(workflowStageType)}` : ''
  return apiFetch<ChecksheetIntegrationListResult>(`/api/shed-visits/${visitId}/checksheets${query}`)
}

export function getVisitChecksheetSummary(visitId: number): Promise<ChecksheetSummaryResult> {
  return apiFetch<ChecksheetSummaryResult>(`/api/shed-visits/${visitId}/checksheet-summary`)
}

// Operations Dashboard Integration Phase 5B.1: materialized checksheet work packages. Read is
// available to any authenticated Dashboard user under existing visit visibility rules;
// generation is Admin-only (enforced server-side, not just by hiding the button).

export function getChecksheetWorkPackage(visitId: number): Promise<ChecksheetWorkPackage> {
  return apiFetch<ChecksheetWorkPackage>(`/api/shed-visits/${visitId}/checksheet-work-package`)
}

export function generateChecksheetWorkPackage(visitId: number): Promise<ChecksheetWorkPackage> {
  return apiFetch<ChecksheetWorkPackage>(`/api/shed-visits/${visitId}/checksheet-work-package`, {
    method: 'POST',
  })
}

// Operations Dashboard Phase 5B.2: Required Checksheet vs BL-DCMS APPROVED correlation.
// Read-only, available under the same visit visibility rules as the work package itself. Never
// mutates a stage, a booking, Shed Out eligibility, or the work package.

export function getChecksheetRequirementProgress(visitId: number): Promise<VisitChecksheetProgress> {
  return apiFetch<VisitChecksheetProgress>(`/api/shed-visits/${visitId}/checksheet-requirement-progress`)
}

// Operations Dashboard Phase 5B.3: Authoritative Checksheet Stage Reconciliation. The sole
// mutation path that may transition a shed_visit_stage to COMPLETED - Admin-only, asks the
// system to evaluate evidence (digitally signed BL-DCMS checksheets + Booking.status) rather
// than manually overriding it. See app/services/checksheet_stage_reconciliation_service.py.

export function reconcileChecksheetStages(visitId: number): Promise<VisitReconciliationResult> {
  return apiFetch<VisitReconciliationResult>(`/api/shed-visits/${visitId}/reconcile-checksheet-stages`, {
    method: 'POST',
  })
}

/** Stage-completion failures carry a structured
 * {code, stage, open_bookings} detail (see backend
 * app/services/test_before_service.py:complete_test_before) so the UI can
 * show exactly which bookings/sections are still pending. */
export function asStageBlockedDetail(err: unknown): StageBlockedDetail | null {
  if (err instanceof ApiError && err.detail && typeof err.detail === 'object' && 'code' in err.detail) {
    return err.detail as StageBlockedDetail
  }
  return null
}
