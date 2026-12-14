import { apiFetch } from './client'

/** Workflow v2 (migration 099): authorised, audited operational times. The backend validates everything. */
export type OperationalTimeTarget = 'INSPECTION_COMPLETED_AT' | 'TEST_AFTER_COMPLETED_AT' | 'ASSIGNMENT_RECTIFIED_AT'

export interface OperationalTimeCorrection {
  id: number
  shed_visit_id: number
  target: OperationalTimeTarget
  target_id: number | null
  old_value: string | null
  new_value: string
  actor_employee_id: string
  reason: string
  changed_at: string
}

export interface OperationalTimesView {
  workflow_version: number
  can_correct: boolean
  arrival_at: string
  departed_at: string | null
  inspection_completed_at: string | null
  test_after_completed_at: string | null
  assignments: {
    assignment_id: number
    booking_id: number
    section_code: string
    description: string | null
    attended_at: string | null
    rectified_at: string | null
  }[]
  history: OperationalTimeCorrection[]
}

export function getOperationalTimes(visitId: number): Promise<OperationalTimesView> {
  return apiFetch<OperationalTimesView>(`/api/shed-visits/${visitId}/operational-times`)
}

export function correctOperationalTime(
  visitId: number,
  payload: { target: OperationalTimeTarget; value: string; reason: string; assignment_id?: number },
): Promise<OperationalTimeCorrection> {
  return apiFetch<OperationalTimeCorrection>(`/api/shed-visits/${visitId}/operational-times`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}
