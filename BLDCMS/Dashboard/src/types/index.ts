export type UserRole = 'Admin' | 'Supervisor' | 'Technician' | 'MCP Reader';

export interface UserProfile {
  id: string;
  employeeId: string;
  name: string;
  email: string;
  mobile: string;
  role: UserRole;
  /** The STORED account role, for display. Differs from `role` only for a PPIO Technician, whose
   *  UI role is presented as Supervisor (utils/sectionCapability.presentationRole, decision D1). */
  account_role?: UserRole;
  status: 'Active' | 'Inactive' | 'Pending';
  section_id?: number | null;
  section_name?: string | null;
  /** The canonical cross-system section identity (sections.code). */
  section_code?: string | null;
  /**
   * SERVER-COMPUTED section capabilities, from GET /auth/me. The Dashboard reflects these and
   * never re-derives them - see utils/sectionCapability. Optional so a response from a build
   * predating them still parses.
   */
  capabilities?: {
    can_perform_checksheet_work?: boolean | null;
    is_planning_section?: boolean | null;
    /** Add/edit locomotives: Admin + SHIFT/PPIO Supervisors. */
    can_manage_locomotives?: boolean | null;
    /** Deactivate/reactivate/delete locomotives: Admin only. */
    can_administer_locomotives?: boolean | null;
    /** Skip Test Before for one shed visit: Admin, or SHIFT-code Supervisor. */
    can_skip_test_before?: boolean | null;
    /** Recheck provisional Test After readings after the inspection: SHIFT Supervisor/Technician. */
    can_recheck_test_after?: boolean | null;
    /** PPIO centralized planning (D1): identical for a PPIO Supervisor and a PPIO Technician. */
    is_ppio_member?: boolean | null;
    can_use_web_dashboard?: boolean | null;
    can_read_operations_org_wide?: boolean | null;
    can_open_operations_dashboard?: boolean | null;
    can_plan_schedules?: boolean | null;
  } | null;
}

export interface UserListItem {
  id: number;
  employee_id: string;
  name: string;
  mobile: string;
  email?: string | null;
  role: UserRole;
  is_active: boolean;
  created_at?: string;
  section_id?: number | null;
  section_name?: string | null;
}

export interface UserListResponse {
  items: UserListItem[];
  total: number;
}

export interface UserFormValues {
  employee_id: string;
  name: string;
  mobile: string;
  email: string;
  role: UserRole;
  is_active: boolean;
  password: string;
  section_id: number | '';
}

export interface UserCreatePayload {
  employee_id: string;
  name: string;
  mobile: string;
  email?: string | null;
  role: UserRole;
  is_active: boolean;
  password: string;
  section_id?: number | null;
}

export interface UserUpdatePayload {
  name?: string;
  mobile?: string;
  email?: string | null;
  role?: UserRole;
  is_active?: boolean;
  password?: string;
  section_id?: number | null;
}

export interface LoginPayload {
  employee_id: string;
  password: string;
  rememberMe?: boolean;
}

export interface AuthResponse {
  accessToken?: string;
  access_token?: string;
  token_type?: string;
  user?: UserProfile;
}

export interface ApiErrorShape {
  detail?: string;
  message?: string;
}

export interface SectionItem {
  id?: number;
  name?: string;
  status?: string;
  created_at?: string;
  [key: string]: unknown;
}

export interface SectionFormValues {
  name: string;
}

export interface LocomotiveItem {
  id?: number;
  loco_number?: string;
  loco_model?: string;
  technology?: string;
  is_active?: boolean;
  status?: string;
  [key: string]: unknown;
}

export interface LocomotiveFormValues {
  loco_number: string;
  loco_model: string;
  technology: string;
  is_active: boolean;
}

export interface EquipmentItem {
  id?: number;
  equipment_code?: string;
  equipment_name?: string;
  description?: string | null;
  is_active?: boolean;
  used_in?: string;
  status?: string;
  section_id?: number | null;
  [key: string]: unknown;
}

export interface EquipmentFormValues {
  equipment_code: string;
  equipment_name: string;
  is_active: boolean;
}

export interface TemplateItem {
  // backend 090 lifecycle: DRAFT / PUBLISHED / INACTIVE / ARCHIVED
  status?: string | null;
  lifecycle_status?: string | null;
  previous_version_id?: number | null;
  published_at?: string | null;
  display_name?: string | null;
  effective_is_active?: boolean | null;
  minor_inspection_equipment_id?: number | null;
  id?: number;
  template_code?: string;
  version?: number;
  template_name?: string;
  description?: string | null;
  // Module 29.5: equipment_id is now optional - a template with equipment_id unset and
  // section_id set is a section-wide "common page" template composed ahead of every equipment
  // template in that section, rather than an equipment-specific template.
  equipment_id?: number | null;
  equipment_name?: string;
  section_id?: number | null;
  section_name?: string;
  technology?: string;
  // Module 32: set only for a template disambiguated beyond equipment_id+technology (e.g.
  // Traction Motor's GC vs Overhaul checksheets) - null/undefined for the overwhelming majority.
  maintenance_type?: string | null;
  is_active?: boolean;
  created_at?: string;
  // "Source-generated": the template originated from an approved Minor Inspection source definition
  // (backend: template.minor_inspection_equipment_id is set). Provenance only - Admins edit it live;
  // live edits never update the source file or historical migrations.
  is_source_controlled?: boolean;
  // Derived, read-only, supplied by GET /templates so the admin page can narrow hundreds of
  // templates down to one. schedule_families is a readback of checksheet_template_applicability:
  // an EMPTY array is meaningful, not missing - it is exactly how a MAJOR template looks, because
  // Major resolution goes through section_equipment_map and writes no applicability rows.
  schedule_families?: string[];
  workflow_stage_types?: string[];
  [key: string]: unknown;
}

export interface TemplateFormValues {
  template_code: string;
  version: number;
  template_kind: 'equipment' | 'common' | 'minor';
  equipment_id: number | '';
  // backend 090 (Admin): create as a draft; a Minor performa always starts as one.
  as_draft?: boolean;
  minor_inspection_equipment_id?: number | '';
  minor_inspection_performa_variant?: string;
  section_id: number | '';
  technology: string;
  template_name: string;
  description: string;
  is_active: boolean;
}

export interface TemplateCreatePayload {
  as_draft?: boolean;
  minor_inspection_equipment_id?: number;
  minor_inspection_performa_variant?: string | null;
  template_code: string;
  version: number;
  equipment_id?: number;
  section_id?: number;
  technology: string;
  template_name: string;
  description?: string | null;
}

export interface TemplateUpdatePayload {
  template_code?: string;
  version?: number;
  equipment_id?: number;
  section_id?: number;
  technology?: string;
  template_name?: string;
  description?: string | null;
  is_active?: boolean;
}

export interface TemplateFieldItem {
  // backend 090
  min_inclusive?: boolean;
  max_inclusive?: boolean;
  validation_message?: string | null;
  retired_options?: string | null;
  revision_of_field_id?: number | null;
  id?: number;
  template_id?: number;
  template_name?: string;
  field_key?: string;
  field_label?: string;
  field_type?: string;
  display_order?: number;
  required?: boolean;
  unit?: string | null;
  default_value?: string | null;
  options?: string | null;
  help_text?: string | null;
  is_active?: boolean;
  // Archival status - set when a delete was blocked by real historical checksheet_value
  // references and the field was archived instead of removed. Archived fields are never
  // returned by the template-fields listing endpoint, so this is mostly informational.
  is_deleted?: boolean;
  deleted_at?: string | null;
  // --- Module 29.5: Dynamic Checksheet Template Engine ---
  min_value?: number | null;
  max_value?: number | null;
  decimal_precision?: number | null;
  standard_value?: string | null;
  authority_reference?: string | null;
  parent_field_id?: number | null;
  page_number?: number;
  // True when the owning template is source-generated - see TemplateItem.is_source_controlled.
  is_source_controlled?: boolean;
  // Minor Inspection only. Printed provenance of the original performa row (never changed by edits):
  source_serial_no?: string | null;
  source_schedule_label?: string | null;
  source_page?: number | null;
  // The live runtime schedule: explicit variants and the equivalent Sch. label ('IA/IB/IC', 'IC').
  schedule_variants?: string[] | null;
  runtime_schedule_label?: string | null;
  // Added live to a source-generated template: no printed source row exists for it.
  is_manually_added?: boolean;
  // Saved checksheet values reference this field: delete archives it, and its type may only change
  // within text / textarea / select / radio.
  has_checksheet_values?: boolean;
  instance_metadata?: boolean;
  // Per-field locomotive-model scope (backend migration 060). null/absent = the field applies to
  // every locomotive the template applies to, which is every field outside the 3_PHASE Bogie &
  // Underframe performa's "WAP7 / WAG9 / WAG9H LOCOS" subsection. A non-null list means the field
  // is only rendered, required and accepted for those canonical models (upper case, no hyphens).
  loco_models?: string[] | null;
  // Per-field model rule (backend migration 064). The models this row genuinely applies to, for
  // which "N/A" is refused at submit. null/absent = no restriction. It never hides the row.
  required_for_loco_models?: string[] | null;
  [key: string]: unknown;
}

export interface TemplateFieldFormValues {
  template_id: number | '';
  display_order: number;
  field_label: string;
  field_key: string;
  field_type: string;
  required: boolean;
  unit: string;
  default_value: string;
  options: string;
  help_text: string;
  is_active: boolean;
  min_value: string;
  max_value: string;
  decimal_precision: string;
  standard_value: string;
  authority_reference: string;
  parent_field_id: number | '';
  page_number: number;
  // Minor Inspection templates only: the runtime schedule label ('' = unchanged on edit).
  schedule_label: string;
  // backend 090
  min_inclusive: boolean;
  max_inclusive: boolean;
  validation_message: string;
  // Comma-separated locomotive models; '' = every model.
  loco_models: string;
}

export interface TemplateFieldCreatePayload {
  min_inclusive?: boolean;
  max_inclusive?: boolean;
  validation_message?: string | null;
  loco_models?: string[] | null;
  template_id: number;
  field_key: string;
  field_label: string;
  field_type: string;
  // Optional: send a position instead (insert_before_field_id / insert_after_field_id) and the
  // backend computes every display_order itself. Omitting all three appends to the end.
  display_order?: number;
  // Anchored placement - "add this checkpoint before / after that one".
  insert_before_field_id?: number | null;
  insert_after_field_id?: number | null;
  required: boolean;
  unit?: string | null;
  default_value?: string | null;
  options?: string | null;
  help_text?: string | null;
  min_value?: number | null;
  max_value?: number | null;
  decimal_precision?: number | null;
  standard_value?: string | null;
  authority_reference?: string | null;
  parent_field_id?: number | null;
  page_number?: number;
  schedule_label?: string;
}

export interface TemplateFieldDeleteResponse {
  message: string;
  archived: boolean;
}

export interface TemplateFieldUpdatePayload {
  min_inclusive?: boolean;
  max_inclusive?: boolean;
  validation_message?: string | null;
  loco_models?: string[] | null;
  template_id?: number;
  field_key?: string;
  field_label?: string;
  field_type?: string;
  display_order?: number;
  required?: boolean;
  unit?: string | null;
  default_value?: string | null;
  options?: string | null;
  help_text?: string | null;
  is_active?: boolean;
  min_value?: number | null;
  max_value?: number | null;
  decimal_precision?: number | null;
  standard_value?: string | null;
  authority_reference?: string | null;
  parent_field_id?: number | null;
  page_number?: number;
  schedule_label?: string;
}

export interface MappingItem {
  id?: number;
  section_id?: number;
  section_name?: string;
  equipment_id?: number;
  equipment_name?: string;
  technology?: string;
  template_id?: number;
  template_name?: string;
  template_code?: string;
  template_version?: number;
  is_active?: boolean;
  [key: string]: unknown;
}

// BL-DCMS Integration Phase 2: which schedule/stage combinations a checksheet template is
// required (or optional) for - see backend app/models/checksheet_template_applicability.py.
// Deliberately has no technology/section_id/equipment_id of its own: those are already fixed
// properties of the template it points to (template_id) - the Applicability page resolves them
// client-side via the same templates/equipment/sections lists TemplatesPage.tsx already uses,
// rather than the backend duplicating that data onto every mapping row.
export const APPLICABILITY_SCHEDULE_FAMILIES = ['MINOR'] as const;
export const APPLICABILITY_SCHEDULE_VARIANTS = ['IA', 'IA0', 'IB', 'IC', 'IC0'] as const;
// Deliberately excludes SPECIAL_CHECKING - legacy/inactive in the Operations Dashboard workflow
// this integration targets.
export const APPLICABILITY_WORKFLOW_STAGES = ['TEST_BEFORE', 'SCHEDULE_INSPECTION', 'TEST_AFTER'] as const;

export interface ApplicabilityItem {
  id?: number;
  template_id?: number;
  schedule_family?: string;
  schedule_variant?: string;
  workflow_stage_type?: string;
  is_required?: boolean;
  is_active?: boolean;
  created_at?: string;
  updated_at?: string;
  [key: string]: unknown;
}

export interface ApplicabilityCreatePayload {
  template_id: number;
  schedule_family: string;
  schedule_variant: string;
  workflow_stage_type: string;
  is_required: boolean;
}

export interface ApplicabilityUpdatePayload {
  is_required?: boolean;
  is_active?: boolean;
}

/** Every variant row of one (template, family, stage) - the multi-variant editor's state. */
export interface ApplicabilityConfig {
  template_id: number;
  schedule_family: string;
  workflow_stage_type: string;
  mappings: ApplicabilityItem[];
  signature: string;
}

/** Save several Minor schedule variants of one template/stage together (backend: one transaction). */
export interface ApplicabilityBulkPayload {
  template_id: number;
  schedule_family: string;
  workflow_stage_type: string;
  schedule_variants: string[];
  is_required: boolean;
  confirm_deactivate_removed?: boolean;
  acknowledge_open_visits?: boolean;
  expected_signature?: string | null;
  dry_run?: boolean;
}

export interface ApplicabilityVariantChange {
  schedule_variant: string;
  action: 'CREATE' | 'REACTIVATE' | 'UPDATE' | 'DEACTIVATE' | 'UNCHANGED';
  applicability_id?: number | null;
  before?: { is_required: boolean; is_active: boolean } | null;
  after?: { is_required: boolean; is_active: boolean } | null;
}

export interface ApplicabilityBulkResult {
  template_id: number;
  schedule_family: string;
  workflow_stage_type: string;
  dry_run: boolean;
  applied: boolean;
  changes: ApplicabilityVariantChange[];
  removals_needing_confirmation: string[];
  open_visits: { affected_variants: string[]; frozen_open_visits: number; unfrozen_open_visits: number };
  /** Review only: reasons the save would be refused - shown, and Save stays disabled. */
  problems?: string[];
  mappings: ApplicabilityItem[];
  signature: string;
}

export interface ChecksheetValueDetailItem {
  field_id: number;
  // Breadcrumb-flattened server-side (e.g. "Bearing Seat Dia. of Rotor Shaft (for 6313) > DE") -
  // never a bare, potentially-ambiguous leaf label like "DE" alone.
  field_label: string;
  field_key: string;
  field_type: string;
  display_order: number;
  required: boolean;
  unit?: string | null;
  default_value?: string | null;
  options?: string | null;
  help_text?: string | null;
  field_value?: string | null;
  standard_value?: string | null;
  authority_reference?: string | null;
  // "PASS" | "FAIL", decided entirely by the backend's validation_service - the SAME call whose
  // result pdf_service renders in red. Optional only so a response from a build predating it
  // still parses; a missing value means "the engine has no opinion", never "failed".
  validation_status?: string | null;
}

export interface DigitalSignatureItem {
  id: number;
  checksheet_id: number;
  supervisor_id?: number | null;
  supervisor_name: string;
  supervisor_employee_id: string;
  certificate_subject: string;
  certificate_issuer: string;
  certificate_serial_number: string;
  certificate_thumbprint: string;
  certificate_valid_from: string;
  certificate_valid_to: string;
  signing_timestamp: string;
  signature_hash: string;
  verification_status: string;
  provider: string;
  created_at: string;
}

// Module 40: shape of one certificate as listed by eMudhra emBridge's own
// POST /DSC/ListCertificate response, reached directly from the supervisor's browser at
// https://localhost.emudhra.com:26769 - never from the backend. See services/embridgeClient.ts.
// key_store_display_name is carried along so signHash() knows which token/provider to use - it's
// not part of emBridge's certificate response itself, but every certificate object handed around
// this module needs it to make a later PKCSSign call.
export interface SigningCertificateItemV2 {
  key_id: string;
  subject: string;
  issuer: string;
  serial_number: string;
  thumbprint: string;
  valid_from: string;
  valid_to: string;
  // emBridge's `certificateData` field (raw base64 DER, unconfirmed exact encoding), if present -
  // lets the backend do a precise SHA-256/DER-based certificate identity check instead of
  // falling back to a normalized serial+issuer comparison. See embridgeClient.ts.
  der_base64: string | null;
  key_store_display_name: string;
}

// Module 40: the certificate metadata the Dashboard declares to the backend BEFORE emBridge signs
// (POST .../signature-v2/prepare), and echoes back after signing so the backend can confirm the
// certificate actually embedded in the signed PDF matches what was declared (POST
// .../signature-v2/complete). Field names mirror the backend's PrepareSignatureRequestV2 schema.
export interface DeclaredCertificateV2 {
  certificate_subject: string;
  certificate_issuer: string;
  certificate_serial_number: string;
  certificate_valid_from: string;
  certificate_valid_to: string;
}

export interface ChecksheetItem {
  id?: number;
  status?: string;
  /** Migration 091 (parallel Test After): provisional readings and their post-inspection recheck. */
  ta_provisional_at?: string | null;
  ta_recheck_confirmed_at?: string | null;
  ta_recheck_confirmed_by?: number | null;
  ta_recheck_required?: boolean;
  /** Gate B3: maintenance-state digest the readings were taken / rechecked under, and at submission. */
  ta_values_basis?: string | null;
  ta_evidence_basis?: string | null;
  /** Single-checksheet read only: submitted readings invalidated by a later maintenance change (null = unknown). */
  ta_evidence_invalidated?: boolean | null;
  /** 2026-11-24: submitted before maintenance was complete - not final until a SHIFT Supervisor revalidates it. */
  ta_submission_provisional?: boolean;
  /** Fingerprint of the readings + maintenance state shown to a reviewing SHIFT Supervisor; echoed back so a
   *  confirmation made from a stale page is refused (gate B3). */
  ta_review_token?: string | null;
  /** Server: the ONE submitted Test After a SHIFT Supervisor may correct during revalidation (unsigned, SUBMITTED,
   *  provisional evidence). Everything else is confirm-only. */
  ta_supervisor_correctable?: boolean;
  technician_mobile?: string;
  technician_name?: string;
  technician_employee_id?: string;
  locomotive_id?: number;
  section_id?: number;
  equipment_id?: number;
  template_id?: number;
  template_name?: string;
  work_type?: string;
  // Module 32: null/absent for every equipment other than Traction Motor.
  traction_motor_number?: string;
  maintenance_type?: string;
  locomotive_number?: string;
  locomotive_type?: string;
  technology?: string;
  equipment_name?: string;
  section_name?: string;
  submitted_at?: string | null;
  approved_at?: string | null;
  rejected_at?: string | null;
  rejection_reason?: string | null;
  created_at?: string;
  values?: ChecksheetValueDetailItem[];
  // Module 39: present only once this checksheet has actually been digitally signed.
  digital_signature?: DigitalSignatureItem | null;
  // Production-reset phase: the owning shed visit and the schedule it was recorded under. The
  // backend has always returned these (ChecksheetHeaderResponse); they are declared here now
  // that every new checksheet is guaranteed to carry them.
  shed_visit_id?: number | null;
  schedule_family?: string | null;
  schedule_variant?: string | null;
  workflow_stage_type?: string | null;
  // Minor Inspection section sign-off (migration 076), returned by the checksheet DETAIL
  // endpoints only. `signoff_mode` is null for anything that is not a Minor Inspection equipment
  // checksheet; `individual_dsc_allowed` is false only under SECTION_SIGNOFF, where one combined
  // section signature replaces the per-checksheet ones. Both are optional because a detail
  // response from a backend predating them must still parse - see utils/individualDsc.ts for
  // why a missing field deliberately means "legacy behaviour", not "section sign-off".
  signoff_mode?: string | null;
  individual_dsc_allowed?: boolean | null;
  [key: string]: unknown;
}

// Distinct Technician/Loco Number/Equipment values present among the checksheets the current
// user is allowed to see - used to populate the Checksheets page filter dropdowns. See
// GET /checksheet/filter-options.
export interface ChecksheetFilterOptions {
  technicians: { technician_mobile: string; technician_name: string | null }[];
  loco_numbers: string[];
  equipment: { equipment_id: number; equipment_name: string }[];
}

export interface SystemSettingItem {
  key: string;
  value?: string | null;
  category: string;
  description?: string | null;
}

export interface ChecksheetAnalyticsFilters {
  section_id?: number;
  equipment_id?: number;
  locomotive_id?: number;
  locomotive_type?: string;
  technology?: string;
  work_type?: string;
  date_from?: string;
  date_to?: string;
  supervisor_id?: number;
  // Production-reset phase: operational dimensions. Schedule comes from the checksheet's
  // shed-visit-derived columns; it is never parsed out of a template name.
  shed_visit_id?: number;
  schedule_family?: string;
  schedule_variant?: string;
  status?: string;
  technician_mobile?: string;
  /** Restrict to checksheets belonging to a locomotive currently in shed. */
  active_only?: boolean;
}

export interface DailyTrendPoint {
  date: string;
  count: number;
}

export interface SectionCount {
  section_id: number | null;
  section_name: string | null;
  count: number;
}

export interface EquipmentCount {
  equipment_id: number | null;
  equipment_name: string | null;
  count: number;
}

export interface StatusDistribution {
  DRAFT: number;
  SUBMITTED: number;
  UNDER_REVIEW: number;
  APPROVED: number;
  REJECTED: number;
}

export interface RecentActivityItem {
  checksheet_id: number;
  event: 'SUBMITTED' | 'APPROVED' | 'REJECTED' | 'CREATED';
  at: string;
  actor_name?: string | null;
  actor_role?: string | null;
  locomotive_number?: string | null;
  equipment_name?: string | null;
  section_name?: string | null;
}

export interface ChecksheetAnalyticsSummary {
  total_locomotives: number;
  total_equipment: number;
  total_technicians: number;
  total_supervisors: number;
  today_submitted: number;
  pending_review: number;
  signed: number;
  rejected: number;
  needs_correction: number;
  daily_trend: DailyTrendPoint[];
  by_section: SectionCount[];
  by_equipment: EquipmentCount[];
  status_distribution: StatusDistribution;
  recent_activity: RecentActivityItem[];

  // Production-reset phase operational aggregates.
  by_schedule: ScheduleCount[];
  by_locomotive: LocomotiveCount[];
  by_technician: TechnicianCount[];
  active_visit_workload: ActiveVisitWorkload[];
  /** False when Operations Dashboard was unreachable - distinct from "no locos in shed". */
  active_visits_available: boolean;
}

export interface ScheduleCount {
  schedule_family?: string | null;
  schedule_variant?: string | null;
  count: number;
}

export interface LocomotiveCount {
  locomotive_id?: number | null;
  loco_number?: string | null;
  count: number;
}

export interface TechnicianCount {
  technician_mobile?: string | null;
  technician_name?: string | null;
  count: number;
}

export interface ActiveVisitWorkload {
  shed_visit_id: number;
  loco_number: string;
  locomotive_id?: number | null;
  schedule_family?: string | null;
  schedule_variant?: string | null;
  arrival_at?: string | null;
  total: number;
  draft: number;
  submitted: number;
  under_review: number;
  approved: number;
  rejected: number;
}

export interface ServiceStatusItem {
  name: string;
  status: 'Online' | 'Offline';
  response_time_ms: number;
  last_checked: string;
  detail?: string | null;
}

export interface ServerInfo {
  cpu_usage_percent: number;
  memory_usage_percent: number;
  memory_used_gb: number;
  memory_total_gb: number;
  disk_usage_percent: number;
  disk_used_gb: number;
  disk_total_gb: number;
  uptime: string;
  python_version: string;
  fastapi_version: string;
  postgresql_version?: string | null;
  operating_system: string;
}

export interface ApplicationInfo {
  backend_version: string;
  android_version?: string | null;
  build_date?: string | null;
}

export interface DatabaseStats {
  total_users: number;
  total_technicians: number;
  total_supervisors: number;
  total_locomotives: number;
  total_equipment: number;
  total_checksheets: number;
  pending_reviews: number;
  approved: number;
  rejected: number;
}

export interface ActiveUserItem {
  employee_id: string;
  name: string;
  role: UserRole;
  login_time: string;
  last_activity: string;
}

export interface DailyCounts {
  date: string;
  signature_count: number;
  checksheet_submission_count: number;
  approval_count: number;
}

export interface SlowestEndpointItem {
  endpoint: string;
  avg_duration_ms: number;
  count: number;
}

export interface FrequentEndpointItem {
  endpoint: string;
  count: number;
}

export interface FailedRequestItem {
  timestamp: string;
  method: string;
  endpoint: string;
  status_code: number;
  duration_ms: number;
}

export interface RecentExceptionItem {
  timestamp: string;
  method: string;
  endpoint: string;
  duration_ms: number;
}

export interface RequestMetrics {
  avg_response_time_ms?: number | null;
  slowest_endpoints: SlowestEndpointItem[];
  most_frequent_endpoints: FrequentEndpointItem[];
  recent_failed_requests: FailedRequestItem[];
  recent_exceptions: RecentExceptionItem[];
}

export interface DigitalSignatureStatus {
  recent_success_count: number;
  recent_failure_count: number;
  last_signature_at?: string | null;
}

export interface PdfGenerationStats {
  average_duration_ms?: number | null;
  count_today: number;
}

export interface DatabaseConnectionInfo {
  checked_out: number;
  pool_size: number;
}

export interface SystemHealthOverview {
  service_status: ServiceStatusItem[];
  server_info: ServerInfo;
  application_info: ApplicationInfo;
  database_stats: DatabaseStats;
  active_users: ActiveUserItem[];
  daily_counts: DailyCounts;
  request_metrics: RequestMetrics;
  digital_signature_status: DigitalSignatureStatus;
  pdf_generation_stats: PdfGenerationStats;
  database_connection_info: DatabaseConnectionInfo;
}

export interface LogFileInfo {
  key: string;
  label: string;
  exists: boolean;
  size_bytes: number;
  last_modified?: string | null;
}

export interface LogTailResponse {
  key: string;
  label: string;
  lines: string[];
}

export interface SearchResultItem {
  id: number;
  label: string;
  subtitle?: string | null;
  nav_key: string;
}

export interface GlobalSearchResults {
  locomotives: SearchResultItem[];
  equipment: SearchResultItem[];
  sections: SearchResultItem[];
  users: SearchResultItem[];
  checksheets: SearchResultItem[];
  templates: SearchResultItem[];
}

export interface ActivityLogItem {
  id: number;
  action: string;
  entity_type?: string | null;
  entity_id?: number | null;
  description?: string | null;
  user_id?: number | null;
  user_name?: string | null;
  employee_id?: string | null;
  role?: string | null;
  section_id?: number | null;
  section_name?: string | null;
  old_value?: Record<string, unknown> | null;
  new_value?: Record<string, unknown> | null;
  activity_metadata?: Record<string, unknown> | null;
  ip_address?: string | null;
  user_agent?: string | null;
  created_at: string;
}

export interface PaginatedActivityLogResponse {
  items: ActivityLogItem[];
  total: number;
}



// ---------------------------------------------------------------------------------------------
// Pending Checksheets (operational control panel)
// ---------------------------------------------------------------------------------------------
// Mirrors Operations Dashboard's PendingRequirementsResponse, proxied by BL-DCMS at
// GET /admin/pending-checksheet-requirements/. This is VISIT-SCOPED operational data - it is not
// and must never be mixed with the global checksheet_template_applicability master configuration.

/** Display vocabulary the backend already resolves; the frontend never re-derives it from enums. */
export type PendingDisplayStatus =
  | 'Pending'
  | 'Draft'
  | 'Needs Correction'
  /** Test Before skipped by an Admin for this shed visit (never a completed Test Before). */
  | 'Skipped'
  /** Test After before the actual Minor Inspection is complete - required, not yet actionable. */
  | 'Awaiting Inspection'
  /** Test Before of a schedule started before the refined workflow - grandfathered, not outstanding. */
  | 'Not Required (Legacy Start)'
  | string;

export interface PendingRequirementItem {
  optional_remark?: string | null;
  requirement_id: number;
  shed_visit_id: number;
  loco_number: string;
  schedule_family?: string | null;
  schedule_variant?: string | null;

  section_id?: number | null;
  section_name?: string | null;
  equipment_id?: number | null;
  equipment_name?: string | null;
  /** Minor Inspection equipment directory (e.g. code "A", name "VCD"); never the legacy equipment. */
  minor_inspection_equipment_id?: number | null;
  minor_inspection_equipment_code?: string | null;
  minor_inspection_equipment_name?: string | null;
  /** Server-computed label ("A - VCD" when the code is printed, otherwise the equipment name). */
  minor_inspection_equipment_label?: string | null;
  template_id: number;
  template_name: string;
  /** Minor only - raw enum (TEST_BEFORE/...); always humanised before display. */
  workflow_stage_type?: string | null;
  /** Major only - e.g. GC / OVERHAUL. */
  maintenance_type?: string | null;
  requirement_source: string;

  /** Per-visit operational flags. Never reflect global applicability. For Test Before / Test
   *  After these are the effective values: always required and active. */
  is_required: boolean;
  is_active: boolean;
  /** False for Test Before / Test After: Optional / Required / Deactivate are refused server-side.
   *  Absent on older responses, where only the stage type identifies them. */
  configurable?: boolean;

  checksheet_id?: number | null;
  checksheet_status?: string | null;
  display_status: PendingDisplayStatus;
  updated_at?: string | null;
  changed_by?: number | null;
  // Under AMC (Operations Dashboard migration 014). A THIRD state, reported beside the other two and
  // never folded into them: OPTIONAL, UNDER AMC and DEACTIVATED mean different things.
  under_amc?: boolean;
  amc_marked_by?: number | null;
  amc_marked_at?: string | null;
  amc_cleared_at?: string | null;
  /** REQUIRED | OPTIONAL | UNDER_AMC | DEACTIVATED, resolved server-side in precedence order. */
  effective_state?: string;
  /** Whether an AMC toggle may be offered: MINOR/MAJOR schedule work only, decided server-side. */
  amc_eligible?: boolean;

}

export interface PendingRequirementCounts {
  under_amc?: number;
  total: number;
  pending: number;
  optional: number;
  deactivated: number;
  satisfied: number;
  /** Test Before skipped by an Admin - not pending. */
  skipped?: number;
  /** Test After whose inspection is not complete yet - required, not yet pending. */
  awaiting_inspection?: number;
  /** Test Before of a grandfathered legacy start - not outstanding. */
  legacy_waived?: number;
}

/** Visit-level Test Before state (Admin responses only). */
export interface PendingTestBefore {
  stage_status?: string | null;
  skipped_at?: string | null;
  skipped_by?: number | null;
  skip_reason?: string | null;
  /** True while an Admin may still skip Test Before for this visit (never after Start Schedule). */
  can_skip: boolean;
  /** Schedule started under the previous workflow; Test Before is grandfathered. */
  legacy_waived?: boolean;
}

export interface PendingVisitGroup {
  section_counts?: Record<string, PendingRequirementCounts>;
  shed_visit_id: number;
  loco_number: string;
  schedule_family?: string | null;
  schedule_variant?: string | null;
  technology?: string | null;
  arrival_at?: string | null;
  status: string;
  /** False when no requirement snapshot exists yet - distinct from "generated and nothing pending". */
  work_package_generated: boolean;
  generation_note?: string | null;
  /** Minor stages with no configured requirement in the generated package. Unconfigured is NOT
   *  complete: such a stage can never finish until checksheets are configured for it. */
  unconfigured_stages?: string[];
  /** Minor stages with some configured sections but not every required one (Inspection today).
   *  Such a stage cannot complete even when every listed requirement is done. */
  partially_configured_stages?: string[];
  counts: PendingRequirementCounts;
  requirements: PendingRequirementItem[];
  /** MINOR only; null for MAJOR and for section-scoped (Supervisor) responses. */
  test_before?: PendingTestBefore | null;
  /** MINOR: the actual Minor Inspection is complete, so Test After is operational. */
  inspection_completed?: boolean;
}

export interface PendingRequirementsResponse {
  generated_at: string;
  /** False when BL-DCMS could not be reached, so checksheet status could not be correlated. */
  bldcms_available: boolean;
  /** Set when the response is restricted to one section (a Supervisor's own); null = all sections. */
  scope_section_id?: number | null;
  groups: PendingVisitGroup[];
}

export interface PendingRequirementFilters {
  loco_number?: string;
  schedule_variant?: string;
  section_id?: number;
  equipment_id?: number;
  display_status?: string;
  technology?: string;
  include_deactivated?: boolean;
}

// --- Shed Visit History (archive) -----------------------------------------------------------
// Relayed by BL-DCMS (/admin/shed-visit-history) from Operations Dashboard, with checksheets
// composed by BL-DCMS itself. Shapes match Operations Dashboard's app/schemas/visit_history.py.
// Every nullable field means "not recorded" - shown as such, never as zero.
export interface ShedVisitClosure {
  kind: 'SHED_OUT' | 'ADMIN_RESET' | 'OTHER';
  label: string;
  at: string | null;
  source: string | null;
  actor_name: string | null;
  reason: string | null;
}

export interface ShedVisitHistoryRow {
  shed_visit_id: number;
  loco_number: string;
  loco_model: string | null;
  technology: string | null;
  schedule_family: string | null;
  schedule_variant: string | null;
  status: string;
  operational_phase: string;
  display_label: string;
  arrival_at: string;
  ready_at: string | null;
  departed_at: string | null;
  departure_source: string | null;
  closure: ShedVisitClosure | null;
  booking_count: number;
  checksheet_count: number | null;
}

export interface ShedVisitHistoryPage {
  items: ShedVisitHistoryRow[];
  total: number;
  page: number;
  page_size: number;
  locomotive_details_available: boolean;
  checksheet_counts_available: boolean;
}

export interface ShedVisitHistoryFilters {
  loco_number?: string;
  loco_model?: string;
  schedule_family?: string;
  schedule_variant?: string;
  status?: string;
  visit_id?: string;
  arrived_from?: string;
  arrived_to?: string;
  departed_from?: string;
  departed_to?: string;
  departure_source?: string;
  booking_status?: string;
}

export interface ShedVisitHistoryEvent {
  at: string;
  event_type: string;
  sentence: string;
  actor_name: string;
  section_name: string | null;
  remarks: string | null;
  raw: Record<string, unknown> | null;
}

export interface ShedVisitAssignmentHistory {
  assignment_id: number;
  section_id: number;
  section_name: string | null;
  section_code: string | null;
  status: string;
  assigned_at: string | null;
  assigned_by_name: string | null;
  started_at: string | null;
  started_by_name: string | null;
  attended_at: string | null;
  attended_by_name: string | null;
  attendance_remarks: string | null;
  reopens: { at: string; by_name: string; reason: string | null }[];
}

export interface ShedVisitBookingHistory {
  booking_id: number;
  booking_source: string;
  booking_source_label: string;
  equipment: { node_id: number | null; name: string | null; path: string[] };
  defect_type: string | null;
  remarks: string;
  status: string;
  created_at: string;
  created_by_name: string;
  origin_checksheet_id: number | null;
  responsible_sections: string[];
  assignments: ShedVisitAssignmentHistory[];
  history: ShedVisitHistoryEvent[];
}

export interface ShedVisitBookingGroup {
  section_id: number | null;
  section_name: string;
  booking_count: number;
  bookings: ShedVisitBookingHistory[];
}

export interface ShedVisitChecksheetHistory {
  checksheet_id: number;
  template_name: string | null;
  schedule_family: string | null;
  workflow_stage_type: string | null;
  workflow_group: string;
  section_id: number | null;
  section_name: string | null;
  equipment_label: string | null;
  maintenance_type: string | null;
  status: string;
  created_at: string | null;
  created_by_name: string | null;
  submitted_at: string | null;
  submitted_by_name: string | null;
  approved_at: string | null;
  approved_by_name: string | null;
  rejected_at: string | null;
  rejected_by_name: string | null;
  rejection_reason: string | null;
  signed: boolean;
  signed_at: string | null;
  signed_by_name: string | null;
  signature_verification: string | null;
  signed_document_available: boolean;
  signed_document_url: string | null;
  requirement: { is_required: boolean; is_active: boolean } | null;
}

export interface ShedVisitHistoryDetail {
  visit: ShedVisitHistoryRow;
  timings: {
    milestones: { key: string; label: string; at: string | null; actor_name: string | null; note: string | null }[];
    spans: { key: string; label: string; seconds: number | null; running: boolean }[];
  };
  bookings: ShedVisitBookingGroup[];
  booking_scope: 'ALL_SECTIONS' | 'OWN_SECTION';
  checksheets: { available: boolean; message: string | null; items: ShedVisitChecksheetHistory[] };
  events: ShedVisitHistoryEvent[];
}

// ------------------------------------------- Minor Inspection section sign-off (BL-DCMS 076) --
//
// The Checksheets page's Minor view. Re-exported from utils/minorReview so the shapes live
// beside the pure functions that interpret them (those are unit-tested by `npm test`; this
// barrel keeps the rest of the app importing types from one place, as it already does).
export type {
  MinorChecksheetItem,
  MinorReviewResponse,
  MinorSectionReview,
  MinorVisitReview,
  SectionReadiness,
} from '../utils/minorReview.js';

export interface MinorSectionSignoffResponse {
  id: number;
  shed_visit_id: number;
  section_id: number;
  section_name: string;
  locomotive_number: string;
  schedule_variant: string;
  status: string;
  signed_by_name: string | null;
  signed_by_employee_id: string | null;
  signed_at: string | null;
  certificate_subject: string | null;
  certificate_serial_number: string | null;
  signature_hash: string | null;
  checksheet_count: number;
}

// ---------------------------------------------------------------------------------------------
// Minor Inspection equipment administration (Admin only).
//
// Mirrors app/schemas/minor_inspection_equipment.py exactly, INCLUDING what it leaves out: there
// is no `description` field because minor_inspection_equipment has no such column, and the update
// shape carries no source_code, technology or section_id because none of the three is editable
// through it. Keeping the omissions here, rather than letting the page offer inputs the server
// would discard, is what stops the form promising a save it cannot make.
// ---------------------------------------------------------------------------------------------

export interface MinorEquipmentItem {
  id: number;
  name: string;
  source_code: string;
  source_code_is_printed: boolean;
  /** What to show people: the code is only prefixed when it is actually printed on the performa. */
  display_label: string;
  section_id: number;
  section_name: string;
  technology: string;
  display_order: number;
  is_active: boolean;
  /** null = every locomotive model of this technology. */
  loco_models: string[] | null;
  template_count: number;
  active_template_count: number;
}

export interface MinorEquipmentTemplateItem {
  id: number;
  template_code: string;
  template_name: string;
  section_name: string | null;
  technology: string;
  performa_variant: string | null;
  is_active: boolean;
}

export interface MinorEquipmentCreateValues {
  section_id: number;
  technology: string;
  source_code: string;
  name: string;
  /** Omitted/null appends to the end of the section and technology, which cannot collide. */
  display_order?: number | null;
  source_code_is_printed: boolean;
  loco_models?: string[] | null;
}

/** Partial. An omitted key is not a change; `loco_models: null` explicitly clears the scope. */
export interface MinorEquipmentUpdateValues {
  name?: string;
  is_active?: boolean;
  loco_models?: string[] | null;
}


// ------------------------------------------------------------ Admin customization (backend 090) --

export interface EquipmentDirectoryItem {
  id: number;
  equipment_code: string;
  equipment_name: string;
  description?: string | null;
  is_active: boolean;
  used_in: string;
  active_mapping_count: number;
  template_count: number;
  checksheet_count: number;
}

export interface EquipmentDependencyReport {
  equipment_id: number;
  mapping_count: number;
  active_mapping_count: number;
  mappings: Array<{ id: number; section_id: number; section_name?: string | null; technology: string; is_active: boolean }>;
  template_count: number;
  active_template_count: number;
  templates: Array<{ id: number; template_code: string; version: number; template_name: string; is_active: boolean }>;
  checksheet_count: number;
  open_checksheet_count: number;
  deletable: boolean;
}

export interface TemplateValidationReport {
  template_id: number;
  status: string;
  valid: boolean;
  errors: string[];
  warnings: string[];
}

export interface TemplateUsageReport {
  template_id: number;
  status: string;
  checksheets_by_status: Record<string, number>;
  checksheet_count: number;
  open_visit_count: number;
  applicability: { active: number; inactive: number };
  revised_field_count: number;
  versions: Array<{ id: number; version: number; status: string; template_name: string;
    previous_version_id?: number | null; published_at?: string | null }>;
}

export interface TemplateComparison {
  from_template_id: number;
  to_template_id: number;
  added: Array<{ field_key: string; field_label: string }>;
  removed: Array<{ field_key: string; field_label: string }>;
  changed: Array<{ field_key: string; field_label: string; changes: Record<string, { from: unknown; to: unknown }> }>;
}

export interface TemplatePreview {
  template: Record<string, unknown>;
  pages: Array<{ page_number: number; fields: TemplateFieldItem[] }>;
  field_count: number;
  validation: TemplateValidationReport;
}
