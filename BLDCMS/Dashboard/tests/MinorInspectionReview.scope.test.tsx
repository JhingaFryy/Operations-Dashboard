import { fireEvent, screen, waitFor, within } from '@testing-library/dom';
import { render } from './react18-render';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { MinorChecksheetItem, MinorSectionReview, MinorVisitReview } from '../src/utils/minorReview';

/**
 * The Checksheets page's Minor Inspection card hierarchy, rendered.
 *
 * The pure rules (keying, filtering, badges, who may sign) are unit-tested directly in
 * src/utils/__tests__/minorReview.test.ts, which `npm test` runs. This file covers what only a
 * render can show: that cards start collapsed, that expanding one level reveals the next, that a
 * Supervisor is not made to open a redundant section card, and that no per-equipment DSC action
 * is ever offered for a Minor checksheet.
 */

const auth = vi.hoisted(() => ({ user: { role: 'Admin', section_id: undefined } as { role: string; section_id?: number } }));
const api = vi.hoisted(() => ({
  getMinorInspectionReview: vi.fn(),
  getChecksheet: vi.fn(),
  changeChecksheetStatus: vi.fn(),
  prepareSectionSignature: vi.fn(),
  completeSectionSignature: vi.fn(),
  downloadSignedSectionDocument: vi.fn(),
  reportDscClientEvent: vi.fn(),
  checkSignatureEligibilityV2: vi.fn(),
  prepareSignatureDocumentV2: vi.fn(),
  completeSignatureV2: vi.fn(),
}));

vi.mock('../src/contexts/AuthContext', () => ({ useAuth: () => ({ user: auth.user }) }));
vi.mock('../src/services/apiService', () => ({ apiService: api }));

import MinorInspectionReview from '../src/components/checksheets/MinorInspectionReview';

function checksheet(overrides: Partial<MinorChecksheetItem> = {}): MinorChecksheetItem {
  return {
    checksheet_id: 1,
    minor_inspection_equipment_id: 10,
    template_id: 100,
    equipment_name: 'HB Cubicle',
    display_order: 1,
    status: 'APPROVED',
    technician_name: 'Tech One',
    submitted_at: null,
    approved_at: null,
    rejection_reason: null,
    locked_by_signoff: false,
    ...overrides,
  };
}

function section(overrides: Partial<MinorSectionReview> = {}): MinorSectionReview {
  return {
    section_id: 6,
    section_name: 'M6-HR',
    total_required: 2,
    approved_count: 2,
    submitted_count: 0,
    rejected_count: 0,
    not_started_count: 0,
    readiness: 'READY',
    reason_text: null,
    signoff_status: null,
    signed_at: null,
    signed_by_name: null,
    signoff_id: null,
    signed_document_available: false,
    can_sign: true,
    checksheets: [
      checksheet(),
      checksheet({ checksheet_id: 2, template_id: 101, minor_inspection_equipment_id: 11, equipment_name: 'SB Cubicle', display_order: 2 }),
    ],
    ...overrides,
  };
}

function visit(overrides: Partial<MinorVisitReview> = {}): MinorVisitReview {
  return {
    shed_visit_id: 4242,
    loco_number: '30542',
    locomotive_type: 'WAP-7',
    schedule_variant: 'IA',
    technology: '3_PHASE',
    arrival_at: null,
    section_signoff_workflow: true,
    total_required: 2,
    approved_count: 2,
    sections_total: 1,
    sections_signed: 0,
    sections: [section()],
    ...overrides,
  };
}

function respondWith(visits: MinorVisitReview[], unavailable: string | null = null) {
  api.getMinorInspectionReview.mockResolvedValue({ data: { visits, unavailable_reason: unavailable } });
}

beforeEach(() => {
  vi.clearAllMocks();
  auth.user = { role: 'Supervisor', section_id: 6 };
  api.changeChecksheetStatus.mockResolvedValue({ data: {} });
  api.downloadSignedSectionDocument.mockResolvedValue({ data: new Blob(['%PDF']) });
});

const HISTORICAL = {
  signoff_id: 99, scope_version: 1, schedule_variant: 'IA', signed_at: '2026-11-27T04:00:00Z', signed_by_name: 'M6 Supervisor',
  signed_by_employee_id: 'SUP6', superseded_at: '2026-11-27T05:00:00Z', checksheet_count: 2, signed_document_available: true,
};

/** PPIO Phase 2D: revised maintenance scope on the Minor Inspection review page. */
describe('Revised scope', () => {
  it('asks for re-signing and shows the historical signature accurately, with its original PDF', async () => {
    respondWith([visit({ schedule_variant: 'IC', scope_version: 2, scope_revised: true, sections: [section({
      resign_required: true, historical_signoffs: [HISTORICAL],
      checksheets: [checksheet({ carried_forward: true, recorded_schedule_variant: 'IA' })],
    })] })]);
    render(<MinorInspectionReview />);
    fireEvent.click(await screen.findByText(/30542/));
    expect((await screen.findByTestId('resign-required')).textContent).toMatch(/must be signed again/);
    const hist = screen.getByTestId('historical-signoff');
    expect((hist).textContent).toMatch(/scope v1, IA/);
    expect((hist).textContent).toMatch(/M6 Supervisor \(SUP6\)/);
    expect((hist).textContent).toMatch(/covers only that scope as it stood when signed/);
    expect(screen.getAllByTestId('carried-chip')).toHaveLength(1);
    expect((screen.getByTestId('carried-chip')).textContent).toMatch('Carried forward (recorded under IA)');
    window.open = vi.fn();
    URL.createObjectURL = vi.fn(() => 'blob:x');
    fireEvent.click(within(hist).getByRole('button', { name: /Original signed document/ }));
    await waitFor(() => expect(api.downloadSignedSectionDocument).toHaveBeenCalledWith(4242, 6, 99));
  });

  it('labels a carried-forward sign-off with the scope it was made for', async () => {
    respondWith([visit({ scope_version: 2, scope_revised: true, sections: [section({
      signoff_status: 'SIGNED', signed_at: '2026-11-27T04:00:00Z', signed_by_name: 'M6 Supervisor', signoff_id: 5,
      signed_document_available: true, can_sign: false, readiness: 'ALREADY_SIGNED',
      signoff_carried_forward: true, signoff_scope_version: 1,
    })] })]);
    render(<MinorInspectionReview />);
    fireEvent.click(await screen.findByText(/30542/));
    expect((await screen.findByTestId('signoff-carried')).textContent).toMatch(/made for scope v1 and is carried forward/);
  });

  it('sends the rendered scope version and reloads when PPIO revised the scope meanwhile', async () => {
    respondWith([visit({ scope_version: 2, scope_revised: true,
      sections: [section({ can_sign: false, checksheets: [checksheet({ status: 'SUBMITTED' })] })] })]);
    api.changeChecksheetStatus.mockRejectedValue({ response: { status: 409, data: { detail: {
      code: 'SCOPE_CHANGED', message: 'Schedule mismatch: shed visit 4242 was revised.' } } } });
    render(<MinorInspectionReview />);
    fireEvent.click(await screen.findByText(/30542/));
    fireEvent.click(await screen.findByRole('button', { name: /^Reject/i }));
    fireEvent.change(await screen.findByLabelText(/Reason for rejection/i), { target: { value: 'Redo item 3' } });
    const rejects = screen.getAllByRole('button', { name: /^Reject$/ });
    fireEvent.click(rejects[rejects.length - 1]);                       // the inline prompt's confirm
    await waitFor(() => expect(api.changeChecksheetStatus).toHaveBeenCalledWith(
      1, { status: 'REJECTED', rejection_reason: 'Redo item 3' }, 2));
    expect(await screen.findByText(/maintenance scope was revised by PPIO/)).toBeTruthy();
    expect(api.getMinorInspectionReview).toHaveBeenCalledTimes(2);
  });
});
