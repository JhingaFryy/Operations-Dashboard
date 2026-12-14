import type { RecheckPayload } from '../utils/testAfterRecheck';
import api from '../api/client';
import { scopeHeaders } from '../utils/scopeToken';
import type {
  EquipmentDependencyReport,
  EquipmentDirectoryItem,
  TemplateComparison,
  TemplatePreview,
  TemplateUsageReport,
  TemplateValidationReport,
  ShedVisitHistoryDetail,
  ShedVisitHistoryFilters,
  ShedVisitHistoryPage,
  ApplicabilityBulkPayload,
  ApplicabilityBulkResult,
  ApplicabilityConfig,
  ApplicabilityCreatePayload,
  ApplicabilityItem,
  ApplicabilityUpdatePayload,
  ChecksheetAnalyticsFilters,
  ChecksheetAnalyticsSummary,
  ChecksheetFilterOptions,
  ChecksheetItem,
  DeclaredCertificateV2,
  DigitalSignatureItem,
  EquipmentItem,
  GlobalSearchResults,
  LocomotiveItem,
  LogFileInfo,
  LogTailResponse,
  MappingItem,
  MinorEquipmentCreateValues,
  MinorEquipmentItem,
  MinorEquipmentTemplateItem,
  MinorEquipmentUpdateValues,
  PaginatedActivityLogResponse,
  PendingRequirementFilters,
  PendingRequirementItem,
  PendingRequirementsResponse,
  SectionItem,
  SystemHealthOverview,
  TemplateFieldCreatePayload,
  TemplateFieldDeleteResponse,
  TemplateFieldItem,
  TemplateFieldUpdatePayload,
  TemplateItem,
  TemplateCreatePayload,
  TemplateUpdatePayload,
  UserCreatePayload,
  UserListResponse,
  UserUpdatePayload,
  SystemSettingItem,
  MinorReviewResponse,
  MinorSectionSignoffResponse
} from '../types';
import type { MinorHistoryQuery } from '../utils/minorReview';
import type { BuilderDocument, BuilderPlan } from '../utils/checksheetBuilder';

export const apiService = {
  /** Mint a single-use code so this already-authenticated user can open the Operations
   * Dashboard without logging in again. The code comes back in the RESPONSE BODY and is
   * posted to the Operations Dashboard - it is never appended to a URL, so it cannot reach
   * browser history, a Referer header or an access log. No token and no password is ever
   * transferred: the code is opaque and is exchanged for an identity server-to-server. */
  createOperationsHandoff: () =>
    api.post<{ handoff_code: string; expires_at: string; expires_in_seconds: number }>(
      '/auth/operations-handoff'
    ),

  getSections: () => api.get<SectionItem[]>('/sections/'),
  createSection: (payload: Partial<SectionItem>) => api.post<SectionItem>('/sections/', payload),
  updateSection: (id: number, payload: Partial<SectionItem>) => api.put<SectionItem>(`/sections/${id}`, payload),
  deleteSection: (id: number) => api.delete(`/sections/${id}`),

  getLocomotives: () => api.get<LocomotiveItem[]>('/locomotives/'),
  createLocomotive: (payload: Partial<LocomotiveItem>) => api.post<LocomotiveItem>('/locomotives/', payload),
  updateLocomotive: (id: number, payload: Partial<LocomotiveItem>) => api.put<LocomotiveItem>(`/locomotives/${id}`, payload),
  deleteLocomotive: (id: number) => api.delete(`/locomotives/${id}`),

  getEquipment: () => api.get<EquipmentItem[]>('/equipment/'),
  createEquipment: (payload: Partial<EquipmentItem>) => api.post<EquipmentItem>('/equipment/', payload),
  updateEquipment: (id: number, payload: Partial<EquipmentItem>) => api.put<EquipmentItem>(`/equipment/${id}`, payload),
  deleteEquipment: (id: number) => api.delete(`/equipment/${id}`),

  getTemplates: () => api.get<TemplateItem[]>('/templates/'),
  createTemplate: (payload: TemplateCreatePayload) => api.post<TemplateItem>('/templates/', payload),
  updateTemplate: (id: number, payload: TemplateUpdatePayload) => api.put<TemplateItem>(`/templates/${id}`, payload),
  deleteTemplate: (id: number) => api.delete(`/templates/${id}`),

  getTemplateFields: (templateId: number) => api.get<TemplateFieldItem[]>(`/template-fields/${templateId}`),
  createTemplateField: (payload: TemplateFieldCreatePayload) => api.post<TemplateFieldItem>('/template-fields/', payload),
  updateTemplateField: (id: number, payload: TemplateFieldUpdatePayload) => api.put<TemplateFieldItem>(`/template-fields/${id}`, payload),
  // Position is an INTENT - before / after / top / bottom - and the backend computes every
  // display_order, so inserting at position 7 of a 300-row template renumbers nothing by hand.
  moveTemplateField: (
    id: number,
    position: { before_field_id?: number; after_field_id?: number; to_top?: boolean; to_bottom?: boolean },
  ) => api.patch<TemplateFieldItem[]>(`/template-fields/${id}/position`, position),
  setTemplateFieldOrder: (templateId: number, fieldIds: number[]) =>
    api.put<TemplateFieldItem[]>(`/template-fields/template/${templateId}/order`, { field_ids: fieldIds }),
  deleteTemplateField: (id: number) => api.delete<TemplateFieldDeleteResponse>(`/template-fields/${id}`),

  getMappings: () => api.get<MappingItem[]>('/section-equipment-map/'),
  createMapping: (payload: Partial<MappingItem>) => api.post<MappingItem>('/section-equipment-map/', payload),
  deleteMapping: (id: number) => api.delete(`/section-equipment-map/${id}`),
  setMappingActive: (id: number, isActive: boolean) =>
    api.patch<MappingItem>(`/section-equipment-map/${id}/active`, { is_active: isActive }),

  // ---------------------------------------------------- Admin customization (backend 090) --
  getEquipmentDirectory: (params?: { q?: string; status?: 'active' | 'inactive'; section_id?: number }) =>
    api.get<EquipmentDirectoryItem[]>('/equipment/admin/directory', { params }),
  getEquipmentDependencies: (id: number) =>
    api.get<EquipmentDependencyReport>(`/equipment/admin/${id}/dependencies`),
  deactivateEquipment: (id: number) =>
    api.post<{ equipment: EquipmentItem; deactivated_mapping_ids: number[] }>(`/equipment/admin/${id}/deactivate`),
  restoreEquipment: (id: number, reactivateMappingIds: number[]) =>
    api.post<{ equipment: EquipmentItem; reactivated_mapping_ids: number[] }>(
      `/equipment/admin/${id}/restore`, { reactivate_mapping_ids: reactivateMappingIds }),
  cloneEquipment: (id: number, payload: { equipment_code: string; equipment_name: string; copy_mappings: boolean }) =>
    api.post<EquipmentItem>(`/equipment/admin/${id}/clone`, payload),

  duplicateTemplate: (id: number, payload: { template_code: string; template_name?: string }) =>
    api.post<TemplateItem>(`/templates/${id}/duplicate`, payload),
  createTemplateVersion: (id: number, payload?: { template_name?: string }) =>
    api.post<TemplateItem>(`/templates/${id}/versions`, payload ?? {}),
  validateTemplate: (id: number) => api.get<TemplateValidationReport>(`/templates/${id}/validation`),
  publishTemplate: (id: number) => api.post<TemplateItem>(`/templates/${id}/publish`),
  archiveTemplate: (id: number) => api.post<TemplateItem>(`/templates/${id}/archive`),
  restoreTemplate: (id: number) => api.post<TemplateItem>(`/templates/${id}/restore`),
  getTemplateUsage: (id: number) => api.get<TemplateUsageReport>(`/templates/${id}/usage`),
  compareTemplates: (id: number, otherId: number) =>
    api.get<TemplateComparison>(`/templates/${id}/compare/${otherId}`),
  previewTemplate: (id: number, params?: { schedule_variant?: string; loco_model?: string }) =>
    api.get<TemplatePreview>(`/templates/${id}/preview`, { params }),

  reviseTemplateField: (id: number, payload: TemplateFieldUpdatePayload & { acknowledge_open_checksheets?: boolean }) =>
    api.post<TemplateFieldItem>(`/template-fields/${id}/revise`, payload),
  cloneTemplateField: (id: number, payload: { field_key: string; field_label?: string; parent_field_id?: number | null }) =>
    api.post<TemplateFieldItem>(`/template-fields/${id}/clone`, payload),
  retireFieldOption: (id: number, option: string) =>
    api.post<TemplateFieldItem>(`/template-fields/${id}/options/retire`, { option }),
  restoreFieldOption: (id: number, option: string) =>
    api.post<TemplateFieldItem>(`/template-fields/${id}/options/restore`, { option }),
  getTemplateFieldHistory: (id: number) =>
    api.get<Array<TemplateFieldItem & { answer_count: number }>>(`/template-fields/${id}/history`),

  // BL-DCMS Integration Phase 2/2.1: checksheet template applicability (Admin-only backend
  // routes - see app/api/checksheet_template_applicability.py). Filters are passed straight
  // through as query params; the backend only knows template_id/schedule_family/
  // schedule_variant/workflow_stage_type/is_active (technology isn't a column on this table -
  // see the model's own docstring - so a technology filter is applied client-side in
  // ApplicabilityPage against the resolved template).
  getApplicability: (params?: {
    template_id?: number;
    schedule_family?: string;
    schedule_variant?: string;
    workflow_stage_type?: string;
    is_active?: boolean;
  }) => api.get<ApplicabilityItem[]>('/admin/checksheet-applicability/', { params }),
  createApplicability: (payload: ApplicabilityCreatePayload) =>
    api.post<ApplicabilityItem>('/admin/checksheet-applicability/', payload),
  updateApplicability: (id: number, payload: ApplicabilityUpdatePayload) =>
    api.put<ApplicabilityItem>(`/admin/checksheet-applicability/${id}`, payload),
  // Soft-deactivate on the backend, not a hard delete - see
  // checksheet_template_applicability_service.deactivate_applicability's docstring.
  deactivateApplicability: (id: number) => api.delete<ApplicabilityItem>(`/admin/checksheet-applicability/${id}`),
  // One configuration per template / stage: all Minor schedule variants loaded and saved together.
  getApplicabilityConfig: (params: { template_id: number; workflow_stage_type: string; schedule_family?: string }) =>
    api.get<ApplicabilityConfig>('/admin/checksheet-applicability/config', { params }),
  bulkApplicability: (payload: ApplicabilityBulkPayload) =>
    api.post<ApplicabilityBulkResult>('/admin/checksheet-applicability/bulk', payload),

  getChecksheets: (params?: {
    skip?: number;
    limit?: number;
    search?: string;
    section_id?: number;
    equipment_id?: number;
    locomotive_id?: number;
    locomotive_type?: string;
    technology?: string;
    work_type?: string;
    status?: string;
    date_from?: string;
    date_to?: string;
    // Supervisor Checksheet Filtering: technician_mobile matches ChecksheetHeader's own column
    // (there is no technician_id - see backend/app/models/checksheet_header.py), loco_number
    // filters Locomotive.loco_number directly (distinct from the existing locomotive_id filter).
    technician_mobile?: string;
    loco_number?: string;
    // Production-reset phase: the backend list endpoint has accepted these since the visit
    // integration phase; they are surfaced here so Checksheets/Reports can scope by the
    // authoritative shed-visit context instead of by template name.
    shed_visit_id?: number;
    schedule_family?: string;
    schedule_variant?: string;
    workflow_stage_type?: string;
    template_id?: number;
    /** Restrict to checksheets belonging to a locomotive currently in shed. */
    active_only?: boolean;
    sort_by?: string;
    sort_order?: string;
  }) => api.get<{ items: ChecksheetItem[]; total: number }>('/checksheet/', { params }),
  /** Optional page context (tab + "In shed now"); without it the backend returns the context-free options. */
  getChecksheetFilterOptions: (params?: { dashboard_view?: string; active_only?: boolean }) =>
    api.get<ChecksheetFilterOptions>('/checksheet/filter-options', { params }),
  createChecksheet: (payload: Partial<ChecksheetItem>) => api.post<ChecksheetItem>('/checksheet/', payload),
  updateChecksheet: (id: number, payload: Partial<ChecksheetItem>) => api.put<ChecksheetItem>(`/checksheet/${id}`, payload),
  getChecksheet: (id: number) => api.get<ChecksheetItem>(`/checksheet/${id}`),
  /** Post-inspection SHIFT recheck of provisional Test After readings (every reading CONFIRMED or UPDATED). */
  // One checksheet-level confirmation (utils/testAfterRecheck): every reading, all_readings_reviewed and the
  // page's review_token. Revalidation stays confirm-only on the server (an UPDATED reading is refused there).
  recheckTestAfter: (id: number, payload: RecheckPayload) =>
    api.post<ChecksheetItem>(`/checksheet/${id}/test-after-recheck`, payload),
  revalidateTestAfter: (id: number, payload: RecheckPayload, scopeVersion?: number | null) =>
    api.post<ChecksheetItem>(`/checksheet/${id}/test-after-revalidate`, payload, { headers: scopeHeaders(scopeVersion) }),
  deleteChecksheet: (id: number) => api.delete(`/checksheet/${id}`),
  changeChecksheetStatus: (id: number, payload: { status: string; rejection_reason?: string | null }, scopeVersion?: number | null) =>
    api.patch<ChecksheetItem>(`/checksheet/${id}/status`, payload, { headers: scopeHeaders(scopeVersion) }),
  // Module 40: Digital Signature (DSC) approval workflow using eMudhra emBridge - "Approve & Sign"
  // replaces the plain PATCH .../status -> APPROVED transition, which the backend now rejects. The
  // backend hands back a raw digest (not a whole PDF) to sign - see services/embridgeClient.ts,
  // which talks to the LOCAL emBridge service directly from the browser (that's what it's for),
  // but relays the encryption round-trip through this backend - embridge.emudhra.com/helper does
  // not grant browsers of arbitrary origins CORS access, so the browser can never call it directly.
  proxyEmBridgeHelper: (payload: { requstedData: string; requestedDataType: string; requestMode: string; version: string }) =>
    api.post<{ encryptedRequest?: string | null; encryptionKeyID?: string | null; errorMsg?: string | null } & Record<string, unknown>>(
      '/checksheet/signature-v2/embridge-helper', payload,
    ),
  checkSignatureEligibilityV2: (id: number) => api.get<{ eligible: boolean }>(`/checksheet/${id}/signature-v2/eligibility`),
  prepareSignatureDocumentV2: (id: number, payload: DeclaredCertificateV2) =>
    api.post<{ prepared_pdf_base64: string; document_digest_base64: string; reserved_region_start: number; reserved_region_end: number; preparation_token?: string | null }>(
      `/checksheet/${id}/signature-v2/prepare`, payload,
    ),
  completeSignatureV2: (id: number, payload: {
    preparation_token?: string | null;
    prepared_pdf_base64: string;
    reserved_region_start: number;
    reserved_region_end: number;
    signed_cms_base64: string;
    certificate_subject: string;
    certificate_issuer: string;
    certificate_serial_number: string;
    certificate_der_base64?: string | null;
    token_label?: string | null;
  }) => api.post<ChecksheetItem>(`/checksheet/${id}/signature-v2/complete`, payload),
  getSignatureV2: (id: number) => api.get<DigitalSignatureItem>(`/checksheet/${id}/signature-v2`),

  // ------------------------------------------------ Minor Inspection section sign-off --
  //
  // ONE read model for the whole Checksheets page's Minor view: visit -> section -> checksheet.
  // Server-filtered, so a Supervisor's response carries only their own section - the client
  // never receives another section's checksheets to hide.
  getMinorInspectionReview: (scheduleFamily: 'MINOR' | 'MAJOR' = 'MINOR', history?: MinorHistoryQuery) => api.get<MinorReviewResponse>('/minor-inspection/review', { params: history ? { schedule_family: scheduleFamily, history: true, ...history } : { schedule_family: scheduleFamily } }),
  // The section signature reuses the SAME emBridge round-trip as a checksheet signature; only
  // the document differs. checksheet_ids is echoed back on complete so a document prepared
  // against one set of checksheets can never be completed against another.
  prepareSectionSignature: (visitId: number, sectionId: number, payload: DeclaredCertificateV2, scopeVersion?: number | null) =>
    api.post<{
      preparation_token?: string | null;
    prepared_pdf_base64: string;
      document_digest_base64: string;
      reserved_region_start: number;
      reserved_region_end: number;
      checksheet_ids: number[];
    }>(`/minor-inspection/visits/${visitId}/sections/${sectionId}/signature/prepare`, payload, { headers: scopeHeaders(scopeVersion) }),
  completeSectionSignature: (visitId: number, sectionId: number, payload: {
    preparation_token?: string | null;
    prepared_pdf_base64: string;
    reserved_region_start: number;
    reserved_region_end: number;
    signed_cms_base64: string;
    certificate_subject: string;
    certificate_issuer: string;
    certificate_serial_number: string;
    certificate_der_base64?: string | null;
    token_label?: string | null;
    checksheet_ids: number[];
  }, scopeVersion?: number | null) => api.post<MinorSectionSignoffResponse>(
    `/minor-inspection/visits/${visitId}/sections/${sectionId}/signature/complete`, payload, { headers: scopeHeaders(scopeVersion) },
  ),
  downloadSignedSectionDocument: (visitId: number, sectionId: number, signoffId?: number) =>
    api.get(`/minor-inspection/visits/${visitId}/sections/${sectionId}/signed-document`, {
      responseType: 'blob', params: signoffId ? { signoff_id: signoffId } : undefined,
    }),
  // Module 42: fire-and-forget telemetry for client-only emBridge events (USB token
  // detected/removed, certificate selected, PIN failure) the backend has no other way to observe
  // - never awaited at the call site, never allowed to affect the signing control flow.
  reportDscClientEvent: (payload: { event_type: 'USB_TOKEN_DETECTED' | 'CERTIFICATE_SELECTED' | 'TOKEN_REMOVED' | 'PIN_FAILURE'; checksheet_id?: number | null; detail?: string | null }) =>
    api.post('/checksheet/signature-v2/client-event', payload),

  generateChecksheetPdf: (id: number) => api.post<{ message: string; pdf_path: string }>(`/checksheet/${id}/pdf/generate`),
  downloadChecksheetPdf: (id: number) => api.get(`/checksheet/${id}/pdf/download`, { responseType: 'blob' }),
  previewChecksheetPdf: (id: number) => api.get(`/checksheet/${id}/pdf/preview`, { responseType: 'blob' }),
  exportReportPdf: (params?: Record<string, unknown>) => api.get('/checksheet/report/pdf', { params, responseType: 'blob' }),
  getChecksheetAnalytics: (params?: ChecksheetAnalyticsFilters) =>
    api.get<ChecksheetAnalyticsSummary>('/checksheet/analytics/summary', { params }),

  getUsers: ({ skip, limit, search, role, is_active, section_id, sort_by, sort_order }: {
    skip: number;
    limit: number;
    search?: string;
    role?: string;
    is_active?: boolean | null;
    section_id?: number | null;
    sort_by?: string;
    sort_order?: string;
  }) => api.get<UserListResponse>('/users/', {
    params: {
      skip,
      limit,
      search: search || undefined,
      role: role || undefined,
      is_active: is_active === null || is_active === undefined ? undefined : is_active,
      section_id: section_id === null || section_id === undefined ? undefined : section_id,
      sort_by: sort_by || undefined,
      sort_order: sort_order || undefined
    }
  }),
  createUser: (payload: UserCreatePayload) => api.post('/users/', payload),
  updateUser: (id: number, payload: UserUpdatePayload) => api.put(`/users/${id}`, payload),
  deleteUser: (id: number) => api.delete(`/users/${id}`),

  getSettings: () => api.get<{ items: SystemSettingItem[] }>('/settings/'),
  updateSetting: (key: string, payload: { value: string | null }) => api.put<SystemSettingItem>(`/settings/${encodeURIComponent(key)}`, payload),

  getSystemHealthOverview: () => api.get<SystemHealthOverview>('/system-health/overview'),
  getLogFiles: () => api.get<LogFileInfo[]>('/system-health/logs'),
  getLogTail: (key: string, lines = 200) => api.get<LogTailResponse>(`/system-health/logs/${key}`, { params: { lines } }),
  downloadLogFile: (key: string) => api.get(`/system-health/logs/${key}/download`, { responseType: 'blob' }),

  globalSearch: (q: string) => api.get<GlobalSearchResults>('/search/', { params: { q } }),

  getActivities: (params?: {
    skip?: number;
    limit?: number;
    search?: string;
    date_from?: string;
    date_to?: string;
    section_id?: number;
    user_id?: number;
    role?: string;
    action?: string;
  }) => api.get<PaginatedActivityLogResponse>('/activity-logs/', { params }),
  getActivityActions: () => api.get<{ actions: string[] }>('/activity-logs/actions'),

  // --- Pending Checksheets (operational control panel) ---------------------------------------
  // Visit-scoped operational requirements, proxied by BL-DCMS from Operations Dashboard. These
  // are NOT the global /admin/checksheet-applicability/ master-configuration routes above, and
  // the two must never be combined: one describes what THIS shed visit must do, the other what
  // normally applies to every future locomotive.
  downloadPendingSummary: () =>
    api.get<Blob>('/admin/pending-checksheet-requirements/summary.pdf', { responseType: 'blob' }),

  getPendingChecksheetRequirements: (params?: PendingRequirementFilters) =>
    api.get<PendingRequirementsResponse>('/admin/pending-checksheet-requirements/', { params }),

  /** Mark Optional / Mark Required, for one requirement on ONE shed visit. */
  setRequirementRequired: (requirementId: number, isRequired: boolean, remark?: string) =>
    api.patch<PendingRequirementItem>(
      `/admin/pending-checksheet-requirements/${requirementId}/required`,
      { remark },
      { params: { is_required: isRequired } }
    ),

  /** Deactivate / Reactivate, for one requirement on ONE shed visit. Never deletes the row. */
  setRequirementActive: (requirementId: number, isActive: boolean) =>
    api.patch<PendingRequirementItem>(
      `/admin/pending-checksheet-requirements/${requirementId}/active`,
      null,
      { params: { is_active: isActive } }
    ),

  // --- Shed Visit History (read-only archive) -------------------------------------------------
  // Scope (Admin: all sections, Supervisor: own section) is decided by the backend from the session.
  getShedVisitHistory: (filters: ShedVisitHistoryFilters, page: number, pageSize = 25) =>
    api.get<ShedVisitHistoryPage>('/admin/shed-visit-history', {
      params: {
        ...Object.fromEntries(
          Object.entries(filters)
            .map(([key, value]) => [key, typeof value === 'string' ? value.trim() : value])
            .filter(([, value]) => value)
        ),
        page,
        page_size: pageSize
      }
    }),
  getShedVisitHistoryDetail: (visitId: number) =>
    api.get<ShedVisitHistoryDetail>(`/admin/shed-visit-history/${visitId}`),
  getShedVisitHistoryLocoModels: () => api.get<string[]>('/admin/shed-visit-history/loco-models'),
  /** The signed PDF, fetched with the session's Authorization header - never a token in the URL. */
  getSignedChecksheetDocument: (checksheetId: number) =>
    api.get<Blob>(`/checksheet/${checksheetId}/signed-document`, { responseType: 'blob' }),

  /**
   * Admin only: generate ONE shed visit's checksheet work package.
   *
   * Shed In generates every visit's package automatically; this is the retry for the fail-closed
   * "no requirements generated yet" state (a resolver was unreachable at Shed In time, or the
   * locomotive's model was not yet recognised). Operations Dashboard stays authoritative: it picks
   * the Minor or Major generator from the visit's own schedule family and is idempotent, so a
   * visit that already has a package keeps exactly the snapshot it has.
   */
  generateWorkPackage: (shedVisitId: number) =>
    api.post<{
      shed_visit_id: number;
      schedule_family: string | null;
      generated: boolean;
      requirement_count: number;
    }>(`/admin/pending-checksheet-requirements/visits/${shedVisitId}/work-package`),

  /**
   * Admin OR Supervisor: mark / clear "Under AMC" for ONE requirement on ONE shed visit.
   *
   * Unlike setRequirementRequired and setRequirementActive above, which are Admin-only, a Supervisor
   * may set this for their OWN SECTION. That scope is enforced by Operations Dashboard against the
   * requirement's section snapshot - this call sends no section and no actor, and the server derives
   * the acting user from the session.
   */
  setRequirementUnderAmc: (requirementId: number, underAmc: boolean) =>
    api.patch(`/admin/pending-checksheet-requirements/${requirementId}/under-amc`, {
      under_amc: underAmc
    }),

  /** Admin only: skip Test Before for ONE shed visit. Audited; never marks it optional or complete. */
  skipTestBefore: (shedVisitId: number, reason?: string) =>
    api.post(`/admin/pending-checksheet-requirements/visits/${shedVisitId}/skip-test-before`, {
      reason: reason?.trim() ? reason.trim() : null
    }),

  // ------------------------------------------------------- Minor Inspection equipment (Admin) --
  // Every one of these is Admin-only server-side (require_admin). There is deliberately no delete
  // call, because there is no delete endpoint: a Minor Inspection equipment is referenced by its
  // templates and by every checksheet ever raised against it, so deactivation is the operation.

  getMinorInspectionEquipment: (params?: {
    section_id?: number;
    technology?: string;
    is_active?: boolean;
    search?: string;
  }) => api.get<MinorEquipmentItem[]>('/admin/minor-inspection/equipment', { params }),

  getMinorInspectionEquipmentTemplates: (equipmentId: number) =>
    api.get<MinorEquipmentTemplateItem[]>(
      `/admin/minor-inspection/equipment/${equipmentId}/templates`
    ),

  /** What a hard delete would have had to destroy - shown to explain why Deactivate is offered. */
  getMinorInspectionEquipmentReferences: (equipmentId: number) =>
    api.get<{ templates: number; checksheets: number }>(
      `/admin/minor-inspection/equipment/${equipmentId}/references`
    ),

  createMinorInspectionEquipment: (payload: MinorEquipmentCreateValues) =>
    api.post<MinorEquipmentItem>('/admin/minor-inspection/equipment', payload),

  /** Rename / activate / model scope ONLY. Send just the keys that changed. */
  updateMinorInspectionEquipment: (equipmentId: number, payload: MinorEquipmentUpdateValues) =>
    api.patch<MinorEquipmentItem>(`/admin/minor-inspection/equipment/${equipmentId}`, payload),

  /**
   * Move an equipment to another section. FUTURE work only: existing frozen visits keep the
   * section snapshotted on their own checksheet rows, and signed section sign-offs never move.
   * Its own call, not part of the update, because the server must re-home display_order.
   */
  changeMinorInspectionEquipmentSection: (equipmentId: number, sectionId: number) =>
    api.patch<MinorEquipmentItem>(`/admin/minor-inspection/equipment/${equipmentId}/section`, {
      section_id: sectionId
    }),

  /** EVERY id in that (section, technology), in the new order - the server rejects a partial list. */
  reorderMinorInspectionEquipment: (sectionId: number, technology: string, orderedIds: number[]) =>
    api.put<MinorEquipmentItem[]>('/admin/minor-inspection/equipment/order', {
      section_id: sectionId,
      technology,
      ordered_ids: orderedIds
    }),

  // Checksheet Builder (backend app/api/checksheet_builder.py). Drafts are invisible to technicians;
  // publish is Admin-only and carries the draft revision the reviewer saw.
  getBuilderOptions: () => api.get<BuilderOptions>('/admin/checksheet-builder/options'),
  searchBuilderEquipment: (q: string, technology: string | null) =>
    api.get<BuilderEquipmentHit[]>('/admin/checksheet-builder/equipment', { params: { q: q || undefined, technology: technology || undefined } }),
  getBuilderSlots: (sectionId: number, technology: string) =>
    api.get<BuilderSlot[]>('/admin/checksheet-builder/minor-slots', { params: { section_id: sectionId, technology } }),
  searchBuilderTemplates: (q: string) =>
    api.get<BuilderSourceTemplate[]>('/admin/checksheet-builder/templates', { params: { q: q || undefined } }),
  getBuilderTemplateDocument: (templateId: number, mode: 'CLONE' | 'NEW_VERSION') =>
    api.get<BuilderDocument>(`/admin/checksheet-builder/templates/${templateId}/document`, { params: { mode } }),
  planBuilderDocument: (document: BuilderDocument) => api.post<BuilderPlan>('/admin/checksheet-builder/plan', document),
  getBuilderDrafts: (includeClosed = false, sectionId: number | null = null, status: string | null = null) =>
    api.get<BuilderDraftSummary[]>('/admin/checksheet-builder/drafts', {
      params: { include_closed: includeClosed, section_id: sectionId ?? undefined, status: status || undefined }
    }),
  submitBuilderDraft: (id: number, expectedRevision: number) =>
    api.post<BuilderDraftDetail>(`/admin/checksheet-builder/drafts/${id}/submit`, { expected_revision: expectedRevision }),
  returnBuilderDraft: (id: number, expectedRevision: number, note: string) =>
    api.post<BuilderDraftDetail>(`/admin/checksheet-builder/drafts/${id}/return`, { expected_revision: expectedRevision, note }),
  getBuilderDraft: (id: number) => api.get<BuilderDraftDetail>(`/admin/checksheet-builder/drafts/${id}`),
  createBuilderDraft: (document: BuilderDocument) =>
    api.post<BuilderDraftDetail>('/admin/checksheet-builder/drafts', { document }),
  updateBuilderDraft: (id: number, document: BuilderDocument, expectedRevision: number) =>
    api.put<BuilderDraftDetail>(`/admin/checksheet-builder/drafts/${id}`, { document, expected_revision: expectedRevision }),
  discardBuilderDraft: (id: number) => api.post<BuilderDraftSummary>(`/admin/checksheet-builder/drafts/${id}/discard`),
  planBuilderDraft: (id: number) => api.get<BuilderPlan>(`/admin/checksheet-builder/drafts/${id}/plan`),
  publishBuilderDraft: (id: number, expectedRevision: number) =>
    api.post<BuilderPublishResult>(`/admin/checksheet-builder/drafts/${id}/publish`, { expected_revision: expectedRevision }, { timeout: 60000 })
};

export interface BuilderOptions {
  sections: { id: number; name: string }[];
  technologies: { value: string; label: string }[];
  schedule_variants: string[];
  minor_kinds: { value: string; label: string }[];
  loco_models: { value: string; technology: string | null }[];
  field_types: string[];
  can_publish: boolean;
  can_create_equipment: boolean;
  own_section_id: number | null;
}
export interface BuilderEquipmentHit {
  id: number;
  code: string;
  name: string;
  mappings: { section_id: number; section_name: string | null; technology: string; is_active: boolean }[];
}
export interface BuilderSlot { id: number; name: string; code: string | null; loco_models: string[] | null }
export interface BuilderSourceTemplate {
  id: number; code: string; version: number; name: string; status: string; technology: string | null;
  section_name: string | null; equipment_name: string | null; minor_slot_name: string | null;
}
export interface BuilderDraftSummary {
  id: number; name: string; schedule_family: string; section_id: number | null; status: string; revision: number;
  created_at: string | null; updated_at: string | null;
  created_by_name: string | null; updated_by_name: string | null;
  submitted_by_name: string | null; submitted_at: string | null;
  review_note: string | null; reviewed_by_name: string | null; reviewed_at: string | null;
  published_template_id: number | null; published_by_name: string | null; published_at: string | null;
}
export interface BuilderDraftDetail extends BuilderDraftSummary { document: BuilderDocument }
export interface BuilderPublishResult {
  draft_id: number; template_id: number; already_published: boolean; template_code?: string; version?: number;
  field_count?: number; changes?: { kind: string; text: string }[];
}
