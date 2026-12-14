import { apiFetch } from './client'
import type {
  AssignScheduleRequest, PackageVersion, PlanningHistoryEntry, PlanningVisit, RevisionPreview, RevisionRequest, RevisionResult,
  ScheduleOption, ScheduleRevisionEntry,
} from '../types'

/** PPIO Schedule Planning (Phase 1). Reads: Admin, PPIO, SHIFT Supervisors. Assignment: Admin and
 *  PPIO only - the server enforces both; the page only reflects them. */
export function listPlanningVisits(state: 'unplanned' | 'planned' | 'all' = 'all'): Promise<PlanningVisit[]> {
  return apiFetch<PlanningVisit[]>(`/api/planning/visits?state=${state}`)
}

export function getPlanningVisit(visitId: number): Promise<PlanningVisit> {
  return apiFetch<PlanningVisit>(`/api/planning/visits/${visitId}`)
}

export function getPlanningHistory(visitId: number): Promise<PlanningHistoryEntry[]> {
  return apiFetch<PlanningHistoryEntry[]>(`/api/planning/visits/${visitId}/history`)
}

export function listScheduleOptions(): Promise<ScheduleOption[]> {
  return apiFetch<ScheduleOption[]>('/api/planning/schedule-options')
}

export function assignInitialSchedule(visitId: number, payload: AssignScheduleRequest): Promise<PlanningVisit> {
  return apiFetch<PlanningVisit>(`/api/planning/visits/${visitId}/schedule`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

/** PPIO Phase 2: preview a schedule revision (read-only). PPIO only; disabled unless the server enables it. */
export function previewScheduleRevision(visitId: number, payload: RevisionRequest): Promise<RevisionPreview> {
  return apiFetch<RevisionPreview>(`/api/planning/visits/${visitId}/schedule/preview`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

/** Confirm exactly the previewed revision. The server recomputes under its lock and refuses any
 *  difference (409 PREVIEW_STALE). Never retried automatically. */
export function confirmScheduleRevision(
  visitId: number,
  payload: RevisionRequest & { preview_token: string },
): Promise<RevisionResult> {
  return apiFetch<RevisionResult>(`/api/planning/visits/${visitId}/schedule/revise`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function listScheduleRevisions(visitId: number): Promise<ScheduleRevisionEntry[]> {
  return apiFetch<ScheduleRevisionEntry[]>(`/api/planning/visits/${visitId}/revisions`)
}

export function getPackageVersion(visitId: number, version: number): Promise<PackageVersion> {
  return apiFetch<PackageVersion>(`/api/planning/visits/${visitId}/packages/${version}`)
}

/** PPIO Phase 3 (migration 097): what cancelling or deleting this visit would involve. PPIO only. */
export interface VisitCancellationPreview {
  shed_visit_id: number
  loco_number: string
  status: string
  schedule_family: string | null
  schedule_variant: string | null
  evidence: Record<string, unknown>
  cancel_refusals: string[]
  delete_refusals: string[]
  delete_confirmation: string
}

export interface VisitActionRecord {
  id: number
  action: 'CANCEL' | 'DELETE'
  shed_visit_id: number
  loco_number: string
  status_before: string
  actor_employee_id: string
  actor_name: string
  reason: string
  created_at: string
}

export function previewVisitCancellation(visitId: number): Promise<VisitCancellationPreview> {
  return apiFetch<VisitCancellationPreview>(`/api/planning/visits/${visitId}/cancellation-preview`)
}

export function cancelVisit(visitId: number, reason: string): Promise<VisitActionRecord> {
  return apiFetch<VisitActionRecord>(`/api/planning/visits/${visitId}/cancel`, {
    method: 'POST',
    body: JSON.stringify({ reason }),
  })
}

export function deleteEmptyVisit(visitId: number, reason: string, confirmation: string): Promise<VisitActionRecord> {
  return apiFetch<VisitActionRecord>(`/api/planning/visits/${visitId}/delete-empty`, {
    method: 'POST',
    body: JSON.stringify({ reason, confirmation }),
  })
}
