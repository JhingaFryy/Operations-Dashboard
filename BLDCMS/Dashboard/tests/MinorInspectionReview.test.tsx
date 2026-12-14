import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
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
  auth.user = { role: 'Admin' };
  api.changeChecksheetStatus.mockResolvedValue({ data: {} });
});

// ============================================================================ Admin ==

describe('Admin', () => {
  it('shows locomotive cards collapsed, with no section or checksheet visible', async () => {
    respondWith([visit()]);
    render(<MinorInspectionReview />);

    expect(await screen.findByText(/30542/)).toBeInTheDocument();
    expect(screen.queryByText('M6-HR')).not.toBeInTheDocument();
    expect(screen.queryByText('HB Cubicle')).not.toBeInTheDocument();
  });

  it('expanding a locomotive reveals its section cards, still collapsed', async () => {
    respondWith([visit()]);
    render(<MinorInspectionReview />);

    fireEvent.click(await screen.findByText(/30542/));

    expect(await screen.findByText('M6-HR')).toBeInTheDocument();
    // The section's own checksheets are NOT revealed by opening the locomotive.
    expect(screen.queryByText('HB Cubicle')).not.toBeInTheDocument();
  });

  it('expanding a section reveals its checksheets', async () => {
    respondWith([visit()]);
    render(<MinorInspectionReview />);

    fireEvent.click(await screen.findByText(/30542/));
    fireEvent.click(await screen.findByText('M6-HR'));

    expect(await screen.findByText('HB Cubicle')).toBeInTheDocument();
    expect(screen.getByText('SB Cubicle')).toBeInTheDocument();
  });

  it('shows per-section counts and state on the collapsed card', async () => {
    respondWith([
      visit({
        sections: [section({ total_required: 19, approved_count: 19, readiness: 'ALREADY_SIGNED', signoff_status: 'SIGNED', can_sign: false })],
      }),
    ]);
    render(<MinorInspectionReview />);

    fireEvent.click(await screen.findByText(/30542/));

    expect(await screen.findByText(/19 checksheets/)).toBeInTheDocument();
    expect(screen.getByText(/19 approved/)).toBeInTheDocument();
    expect(screen.getByText('SIGNED')).toBeInTheDocument();
  });

  it('offers the signed document for a signed section', async () => {
    respondWith([
      visit({ sections: [section({ signoff_status: 'SIGNED', readiness: 'ALREADY_SIGNED', can_sign: false, signed_document_available: true })] }),
    ]);
    render(<MinorInspectionReview />);

    fireEvent.click(await screen.findByText(/30542/));

    expect(await screen.findByRole('button', { name: /View Signed Inspection/i })).toBeInTheDocument();
  });

  it('does not offer an Admin the Sign action for a section they do not own', async () => {
    // can_sign is the server's answer, and for an Admin outside the section it is false.
    respondWith([visit({ sections: [section({ can_sign: false })] })]);
    render(<MinorInspectionReview />);

    fireEvent.click(await screen.findByText(/30542/));
    await screen.findByText('M6-HR');

    expect(screen.queryByRole('button', { name: /Sign Minor Inspection/i })).not.toBeInTheDocument();
  });

  it('shows "signed / total sections" for the whole visit', async () => {
    respondWith([visit({ sections_total: 9, sections_signed: 4 })]);
    render(<MinorInspectionReview />);

    expect(await screen.findByText(/4 \/ 9 sections signed/)).toBeInTheDocument();
  });
});

// ======================================================================= Supervisor ==

describe('Supervisor', () => {
  beforeEach(() => {
    auth.user = { role: 'Supervisor', section_id: 6 };
  });

  it('shows locomotive cards collapsed', async () => {
    respondWith([visit()]);
    render(<MinorInspectionReview />);

    expect(await screen.findByText(/30542/)).toBeInTheDocument();
    expect(screen.queryByText('HB Cubicle')).not.toBeInTheDocument();
  });

  it('expanding a locomotive goes straight to the checksheets, with no section card', async () => {
    respondWith([visit()]);
    render(<MinorInspectionReview />);

    fireEvent.click(await screen.findByText(/30542/));

    expect(await screen.findByText('HB Cubicle')).toBeInTheDocument();
    // No redundant M6-HR card to open first - a Supervisor has exactly one section.
    expect(screen.queryByText('M6-HR')).not.toBeInTheDocument();
  });

  it.each(['MINOR', 'MAJOR'] as const)('loads observations and waits ten seconds before approving a submitted checksheet (%s)', async (family) => {
    api.getChecksheet.mockResolvedValue({ data: {
      id: 1, status: 'SUBMITTED', individual_dsc_allowed: false,
      values: [{ field_id: 1, field_label: 'Pressure', field_value: '9', standard_value: '3–5', validation_status: 'FAIL', display_order: 1 }],
    } });
    respondWith([
      visit({
        approved_count: 1,
        sections: [section({ approved_count: 1, readiness: 'NOT_ALL_APPROVED', can_sign: false, checksheets: [checksheet({ status: 'SUBMITTED' })] })],
      }),
    ]);
    render(<MinorInspectionReview scheduleFamily={family} />);

    fireEvent.click(await screen.findByText(/30542/));
    expect(api.getMinorInspectionReview).toHaveBeenCalledWith(family);
    fireEvent.click(await screen.findByRole('button', { name: /^Review$/i }));
    expect(await screen.findByText('Out of specification')).toBeInTheDocument();
    expect(api.changeChecksheetStatus).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: /Review for 10s/ })).toBeDisabled();
    const now = Date.now();
    const clock = vi.spyOn(Date, 'now').mockReturnValue(now + 10001);
    try {
      await waitFor(() => expect(screen.getByRole('button', { name: /^Approve$/ })).toBeEnabled());
      fireEvent.click(screen.getByRole('button', { name: /^Approve$/ }));
    } finally { clock.mockRestore(); }

    await waitFor(() => expect(api.changeChecksheetStatus).toHaveBeenCalledWith(1, { status: 'APPROVED' }));
  });

  it('does not approve when loading review details fails', async () => {
    api.getChecksheet.mockRejectedValue(new Error('Unavailable'));
    respondWith([visit({ sections: [section({ can_sign: false, checksheets: [checksheet({ status: 'SUBMITTED' })] })] })]);
    render(<MinorInspectionReview />);
    fireEvent.click(await screen.findByText(/30542/));
    fireEvent.click(await screen.findByRole('button', { name: /^Review$/ }));
    await waitFor(() => expect(api.getChecksheet).toHaveBeenCalledWith(1));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(api.changeChecksheetStatus).not.toHaveBeenCalled();
  });

  it('rejects a submitted checksheet with a reason, and will not send an empty one', async () => {
    respondWith([
      visit({ sections: [section({ can_sign: false, checksheets: [checksheet({ status: 'SUBMITTED' })] })] }),
    ]);
    render(<MinorInspectionReview />);

    fireEvent.click(await screen.findByText(/30542/));
    fireEvent.click(await screen.findByRole('button', { name: /^Reject/i }));

    const confirm = await screen.findByRole('button', { name: /^Reject$/ });
    expect(confirm).toBeDisabled();

    fireEvent.change(screen.getByLabelText(/Reason for rejection/i), { target: { value: 'Redo item 3' } });
    fireEvent.click(screen.getByRole('button', { name: /^Reject$/ }));

    await waitFor(() =>
      expect(api.changeChecksheetStatus).toHaveBeenCalledWith(1, {
        status: 'REJECTED',
        rejection_reason: 'Redo item 3',
      })
    );
  });

  it('hides Sign until every required checksheet is approved', async () => {
    respondWith([
      visit({ sections: [section({ readiness: 'NOT_ALL_APPROVED', can_sign: false, approved_count: 1 })] }),
    ]);
    render(<MinorInspectionReview />);
    await screen.findByText(/30542/);

    expect(screen.queryByRole('button', { name: /Sign Minor Inspection/i })).not.toBeInTheDocument();
  });

  it('shows Sign on the locomotive card once the section is ready', async () => {
    respondWith([visit()]);
    render(<MinorInspectionReview />);

    expect(await screen.findByRole('button', { name: /Sign Minor Inspection/i })).toBeInTheDocument();
  });

  it('replaces Sign with the signed document once the section is signed', async () => {
    respondWith([
      visit({
        sections_signed: 1,
        sections: [section({ signoff_status: 'SIGNED', readiness: 'ALREADY_SIGNED', can_sign: false, signed_document_available: true })],
      }),
    ]);
    render(<MinorInspectionReview />);

    expect(await screen.findByRole('button', { name: /View Signed Inspection/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Sign Minor Inspection/i })).not.toBeInTheDocument();
  });

  it('never offers Approve or Reject on a checksheet inside a signed section', async () => {
    respondWith([
      visit({
        sections: [
          section({
            signoff_status: 'SIGNED',
            readiness: 'ALREADY_SIGNED',
            can_sign: false,
            signed_at: '2026-09-29T04:00:00Z',
            signed_by_name: 'M6 Supervisor',
            checksheets: [checksheet({ status: 'SUBMITTED', locked_by_signoff: true })],
          }),
        ],
      }),
    ]);
    render(<MinorInspectionReview />);

    fireEvent.click(await screen.findByText(/30542/));
    await screen.findByText('HB Cubicle');

    expect(screen.queryByRole('button', { name: /Approve/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Reject/i })).not.toBeInTheDocument();
  });

  it('never offers a per-equipment digital signature action', async () => {
    respondWith([visit({ sections: [section({ checksheets: [checksheet({ status: 'SUBMITTED' })] })] })]);
    render(<MinorInspectionReview />);

    fireEvent.click(await screen.findByText(/30542/));
    await screen.findByText('HB Cubicle');

    // The only signing action anywhere on this surface is the section-level one.
    expect(screen.queryByRole('button', { name: /Approve & Sign/i })).not.toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: /Sign Minor Inspection/i })).toHaveLength(1);
  });
});

// ========================================================================== general ==

describe('general behaviour', () => {
  it('keys expansion by visit, so the same locomotive on another visit does not collide', async () => {
    respondWith([
      visit({ shed_visit_id: 1 }),
      visit({ shed_visit_id: 2, sections: [section({ checksheets: [checksheet({ equipment_name: 'Second Visit Panel' })] })] }),
    ]);
    auth.user = { role: 'Supervisor', section_id: 6 };
    render(<MinorInspectionReview />);

    const cards = await screen.findAllByText(/30542/);
    fireEvent.click(cards[0]);

    expect(await screen.findByText('HB Cubicle')).toBeInTheDocument();
    // The second visit's card stayed closed even though it shows the same locomotive/schedule.
    expect(screen.queryByText('Second Visit Panel')).not.toBeInTheDocument();
  });

  it('filters the card set by locomotive without flattening it into a list', async () => {
    respondWith([
      visit({ shed_visit_id: 1, loco_number: '30542' }),
      visit({ shed_visit_id: 2, loco_number: '31001' }),
    ]);
    render(<MinorInspectionReview />);

    await screen.findByText(/30542/);
    fireEvent.change(screen.getByLabelText('Locomotive'), { target: { value: '31001' } });

    await waitFor(() => expect(screen.queryByText(/30542/)).not.toBeInTheDocument());
    expect(screen.getByText(/31001/)).toBeInTheDocument();
    // Still cards, still collapsed - filtering never turns this into a flat table.
    expect(screen.queryByText('HB Cubicle')).not.toBeInTheDocument();
  });

  it('says so when Operations Dashboard could not be reached, rather than showing an empty page', async () => {
    respondWith([], 'Operations Dashboard could not be reached, so the list of active shed visits is unknown.');
    render(<MinorInspectionReview />);

    expect(await screen.findByText(/could not be reached/i)).toBeInTheDocument();
  });

  it('surfaces the server\'s own reason when a section is not ready', async () => {
    respondWith([
      visit({
        sections: [
          section({
            readiness: 'MISSING_CHECKSHEETS',
            can_sign: false,
            reason_text: 'Some required checksheets for this section have not been started yet.',
          }),
        ],
      }),
    ]);
    render(<MinorInspectionReview />);

    fireEvent.click(await screen.findByText(/30542/));
    fireEvent.click(await screen.findByText('M6-HR'));

    expect(await screen.findByText(/have not been started yet/i)).toBeInTheDocument();
  });

  it('shows a checksheet that has not been started as NOT STARTED, with no review actions', async () => {
    respondWith([
      visit({
        sections: [
          section({
            can_sign: false,
            readiness: 'MISSING_CHECKSHEETS',
            checksheets: [checksheet({ checksheet_id: null, status: null })],
          }),
        ],
      }),
    ]);
    auth.user = { role: 'Supervisor', section_id: 6 };
    render(<MinorInspectionReview />);

    fireEvent.click(await screen.findByText(/30542/));

    expect(await screen.findByText('NOT STARTED')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Approve/i })).not.toBeInTheDocument();
  });

  it('shows the rejection reason on a rejected row', async () => {
    respondWith([
      visit({
        sections: [
          section({
            can_sign: false,
            readiness: 'NOT_ALL_APPROVED',
            checksheets: [checksheet({ status: 'REJECTED', rejection_reason: 'Item 4 not done' })],
          }),
        ],
      }),
    ]);
    auth.user = { role: 'Supervisor', section_id: 6 };
    render(<MinorInspectionReview />);

    fireEvent.click(await screen.findByText(/30542/));

    expect(await screen.findByText('Item 4 not done')).toBeInTheDocument();
  });

  it('renders checksheets in the frozen equipment order, not alphabetically', async () => {
    respondWith([
      visit({
        sections: [
          section({
            can_sign: false,
            checksheets: [
              checksheet({ checksheet_id: 1, equipment_name: 'Zebra Panel', display_order: 1 }),
              checksheet({ checksheet_id: 2, template_id: 101, equipment_name: 'Alpha Panel', display_order: 2 }),
            ],
          }),
        ],
      }),
    ]);
    auth.user = { role: 'Supervisor', section_id: 6 };
    const { container } = render(<MinorInspectionReview />);

    fireEvent.click(await screen.findByText(/30542/));
    await screen.findByText('Zebra Panel');

    const text = container.textContent ?? '';
    expect(text.indexOf('Zebra Panel')).toBeLessThan(text.indexOf('Alpha Panel'));
  });
});
