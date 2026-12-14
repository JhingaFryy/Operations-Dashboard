import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { PendingRequirementItem, PendingRequirementsResponse, PendingVisitGroup } from '../src/types';

const auth = vi.hoisted(() => ({ user: { role: 'Admin' } as { role: string; section_id?: number } }));
const api = vi.hoisted(() => ({
  getPendingChecksheetRequirements: vi.fn(),
  getSections: vi.fn(),
  getEquipment: vi.fn(),
  setRequirementRequired: vi.fn(),
  setRequirementActive: vi.fn(),
  skipTestBefore: vi.fn()
}));

vi.mock('../src/contexts/AuthContext', () => ({ useAuth: () => ({ user: auth.user }) }));
vi.mock('../src/services/apiService', () => ({ apiService: api }));

import PendingChecksheetsPage from '../src/pages/PendingChecksheetsPage';

function row(overrides: Partial<PendingRequirementItem>): PendingRequirementItem {
  return {
    requirement_id: 1,
    shed_visit_id: 11,
    loco_number: '30476',
    schedule_family: 'MINOR',
    schedule_variant: 'IB',
    section_id: 18,
    section_name: 'SHIFT',
    template_id: 179,
    template_name: 'TB / TA',
    workflow_stage_type: 'TEST_BEFORE',
    requirement_source: 'APPLICABILITY',
    is_required: true,
    is_active: true,
    configurable: false,
    display_status: 'Pending',
    ...overrides
  };
}

function group(overrides: Partial<PendingVisitGroup> = {}): PendingVisitGroup {
  return {
    shed_visit_id: 11,
    loco_number: '30476',
    schedule_family: 'MINOR',
    schedule_variant: 'IB',
    technology: '3_PHASE',
    arrival_at: '2026-09-14T02:00:00Z',
    status: 'IN_SHED',
    work_package_generated: true,
    unconfigured_stages: [],
    partially_configured_stages: [],
    counts: { total: 3, pending: 2, optional: 0, deactivated: 0, satisfied: 0, skipped: 0, awaiting_inspection: 1 },
    requirements: [
      row({ requirement_id: 1 }),
      row({ requirement_id: 2, workflow_stage_type: 'TEST_AFTER', display_status: 'Awaiting Inspection' }),
      row({
        requirement_id: 3, section_id: 9, section_name: 'M1-HR', template_id: 601, template_name: 'M1-HR FB PANEL',
        workflow_stage_type: 'SCHEDULE_INSPECTION', configurable: true, minor_inspection_equipment_label: 'FB PANEL/ CUBICLE'
      })
    ],
    test_before: { stage_status: 'PENDING', can_skip: true },
    inspection_completed: false,
    ...overrides
  };
}

function respond(groups: PendingVisitGroup[]) {
  const payload: PendingRequirementsResponse = { generated_at: '2026-09-15T00:00:00Z', bldcms_available: true, groups };
  api.getPendingChecksheetRequirements.mockResolvedValue({ data: payload });
}

async function renderPage() {
  render(<PendingChecksheetsPage />);
  return screen.findByRole('button', { name: /30476/ });
}

const card = (header: HTMLElement) => header.closest('.MuiPaper-root') as HTMLElement;

beforeEach(() => {
  vi.clearAllMocks();
  auth.user = { role: 'Admin' };
  api.getSections.mockResolvedValue({ data: [] });
  api.getEquipment.mockResolvedValue({ data: [] });
  api.setRequirementRequired.mockResolvedValue({ data: {} });
  api.skipTestBefore.mockResolvedValue({ data: { status: 'SKIPPED' } });
  respond([group()]);
});

describe('locomotive card accordion', () => {
  it('toggles from anywhere in the header, including the arrow', async () => {
    const header = await renderPage();
    expect(header).toHaveAttribute('aria-expanded', 'true');
    const body = document.getElementById(header.getAttribute('aria-controls')!);
    expect(body).not.toBeNull();

    fireEvent.click(within(header).getByText('30476'));
    expect(header).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(within(header).getByTestId('expand-indicator'));
    expect(header).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(within(header).getByText(/pending checksheet/));
    expect(header).toHaveAttribute('aria-expanded', 'false');
  });

  it('is keyboard operable with Enter and Space', async () => {
    const header = await renderPage();
    expect(header).toHaveAttribute('tabindex', '0');
    fireEvent.keyDown(header, { key: 'Enter' });
    expect(header).toHaveAttribute('aria-expanded', 'false');
    fireEvent.keyDown(header, { key: ' ' });
    expect(header).toHaveAttribute('aria-expanded', 'true');
    fireEvent.keyDown(header, { key: 'a' });
    expect(header).toHaveAttribute('aria-expanded', 'true');
  });

  it('does not toggle when a control inside the card is used', async () => {
    const header = await renderPage();
    const paper = card(header);

    const skipToggle = within(paper).getByRole('checkbox', { name: /Skip Test Before/ });

    fireEvent.click(within(paper).getByRole('button', { name: 'Mark Optional' }));
    expect(header).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

    fireEvent.click(skipToggle);
    expect(header).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });
});

describe('requirement controls by role and stage', () => {
  it('gives Admin Optional/Deactivate on normal equipment, only Skip on Test Before, nothing on Test After', async () => {
    const header = await renderPage();
    const paper = card(header);

    expect(within(paper).getAllByRole('button', { name: 'Mark Optional' })).toHaveLength(1);
    expect(within(paper).getAllByRole('button', { name: 'Deactivate' })).toHaveLength(1);
    expect(within(paper).getAllByRole('checkbox', { name: /Skip Test Before/ })).toHaveLength(1);

    const inspectionRow = within(paper).getByText('FB PANEL/ CUBICLE').closest('.MuiStack-root')!.parentElement!;
    expect(within(inspectionRow).getByRole('button', { name: 'Mark Optional' })).toBeInTheDocument();

    const testAfterChip = within(paper).getByText('Awaiting Inspection');
    const testAfterRow = testAfterChip.closest('.MuiStack-root')!.parentElement!;
    expect(within(testAfterRow).queryAllByRole('button')).toHaveLength(0);
    expect(within(testAfterRow).queryAllByRole('checkbox')).toHaveLength(0);
  });

  it('shows a Supervisor statuses only, with no configuration controls and no section filter', async () => {
    auth.user = { role: 'Supervisor', section_id: 9 };
    respond([group({ test_before: null, requirements: [group().requirements[2]] })]);
    const header = await renderPage();
    const paper = card(header);

    expect(within(paper).getByText('Pending')).toBeInTheDocument();
    for (const name of ['Mark Optional', 'Mark Required', 'Deactivate', 'Reactivate']) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument();
    }
    expect(screen.queryByRole('checkbox', { name: /Skip Test Before/ })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Section')).not.toBeInTheDocument();
    expect(screen.queryByText('Show Deactivated')).not.toBeInTheDocument();
    expect(screen.getByText(/only your own section/)).toBeInTheDocument();
  });

  it('shows a skipped Test Before as Skipped with the switch locked on', async () => {
    respond([
      group({
        test_before: { stage_status: 'SKIPPED', can_skip: false, skipped_at: '2026-09-15T04:00:00Z', skip_reason: 'urgent' },
        requirements: [row({ requirement_id: 1, display_status: 'Skipped' })],
        counts: { total: 1, pending: 0, optional: 0, deactivated: 0, satisfied: 0, skipped: 1, awaiting_inspection: 0 }
      })
    ]);
    const header = await renderPage();
    const toggle = within(card(header)).getByRole('checkbox', { name: /Skip Test Before/ });
    expect(toggle).toBeChecked();
    expect(toggle).toBeDisabled();
    expect(within(card(header)).getByText('Skipped')).toBeInTheDocument();
    expect(within(header).getByText(/0 pending checksheets · 1 skipped/)).toBeInTheDocument();
  });

  it('shows a grandfathered legacy Test Before as not required, with no Skip control', async () => {
    respond([
      group({
        test_before: { stage_status: 'PENDING', can_skip: false, legacy_waived: true },
        requirements: [row({ requirement_id: 1, display_status: 'Not Required (Legacy Start)' })],
        counts: { total: 1, pending: 0, optional: 0, deactivated: 0, satisfied: 0, legacy_waived: 1 }
      })
    ]);
    const header = await renderPage();
    expect(within(card(header)).getByText('Not Required (Legacy Start)')).toBeInTheDocument();
    expect(within(card(header)).queryByRole('checkbox', { name: /Skip Test Before/ })).not.toBeInTheDocument();
    expect(within(header).getByText(/^0 pending checksheets/)).toBeInTheDocument();
  });

  it('offers Admin the Skip control even when no Test Before row is listed', async () => {
    respond([group({ requirements: [group().requirements[2]] })]);
    const header = await renderPage();
    expect(within(card(header)).getByRole('checkbox', { name: /Skip Test Before/ })).toBeInTheDocument();
  });
});

describe('Supervisor requirement override controls', () => {
  it('allows a maintenance Supervisor to mark their own section optional or required without offering deactivate', async () => {
    auth.user = { role: 'Supervisor', section_id: 9 };
    respond([
      group({
        requirements: [
          row({ requirement_id: 1, section_id: 9, section_name: 'M1-HR', is_required: true, is_active: true }),
          row({ requirement_id: 2, section_id: 18, section_name: 'SHIFT', is_required: true, is_active: true })
        ],
        section_counts: { 'M1-HR': { total: 1, pending: 1 }, 'SHIFT': { total: 1, pending: 1 } }
      })
    ]);

    const header = await renderPage();
    const paper = card(header);

    expect(within(paper).getByRole('button', { name: 'Mark Optional' })).toBeInTheDocument();
    expect(within(paper).getByRole('button', { name: 'Mark Required' })).not.toBeInTheDocument();
    expect(within(paper).queryByRole('button', { name: 'Deactivate' })).not.toBeInTheDocument();
    expect(within(paper).queryByRole('button', { name: 'Reactivate' })).not.toBeInTheDocument();

    fireEvent.click(within(paper).getByRole('button', { name: 'Mark Optional' }));
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByLabelText('Reason for marking optional')).toBeInTheDocument();

    const confirm = within(dialog).getByRole('button', { name: 'Mark Optional' });
    expect(confirm).toBeDisabled();

    fireEvent.change(within(dialog).getByLabelText('Reason for marking optional'), {
      target: { value: 'Not needed on this visit' }
    });
    expect(confirm).toBeEnabled();

    fireEvent.click(confirm);
    await waitFor(() => expect(api.setRequirementRequired).toHaveBeenCalledWith(1, false, 'Not needed on this visit'));
  });

  it('keeps the Optional action hidden outside the Supervisor’s own section and keeps the remark required', async () => {
    auth.user = { role: 'Supervisor', section_id: 9 };
    respond([group({ requirements: [row({ requirement_id: 1, section_id: 18, section_name: 'SHIFT', is_required: true, is_active: true })] })]);

    const header = await renderPage();
    const paper = card(header);
    expect(within(paper).queryByRole('button', { name: 'Mark Optional' })).not.toBeInTheDocument();

    fireEvent.click(within(paper).getByRole('button', { name: 'Mark Optional' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});

describe('Skip Test Before confirmation', () => {
  it('requires the full countdown, then skips this visit only', async () => {
    const header = await renderPage();
    vi.useFakeTimers();
    fireEvent.click(within(card(header)).getByRole('checkbox', { name: /Skip Test Before/ }));

    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByText(/this shed visit only/)).toBeInTheDocument();
    expect(within(dialog).getByText(/proceed to Start Schedule without a Test Before/)).toBeInTheDocument();
    expect(within(dialog).getByText(/audited/)).toBeInTheDocument();
    expect(within(dialog).getByText(/skip Test After/)).toBeInTheDocument();

    const confirm = within(dialog).getByRole('button', { name: /^Confirm Skip/ });
    expect(confirm).toHaveTextContent('Confirm Skip (10)');
    expect(confirm).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText('Reason (optional)'), { target: { value: 'Needed for traffic' } });

    act(() => void vi.advanceTimersByTime(9000));
    expect(confirm).toHaveTextContent('Confirm Skip (1)');
    expect(confirm).toBeDisabled();
    act(() => void vi.advanceTimersByTime(1250));
    expect(confirm).toBeEnabled();
    vi.useRealTimers();

    fireEvent.click(confirm);
    await waitFor(() => expect(api.skipTestBefore).toHaveBeenCalledWith(11, 'Needed for traffic'));
    await waitFor(() => expect(api.getPendingChecksheetRequirements).toHaveBeenCalledTimes(2));
  });

  it('resets the countdown when cancelled and reopened, and never skips on cancel', async () => {
    const header = await renderPage();
    vi.useFakeTimers();
    const toggle = within(card(header)).getByRole('checkbox', { name: /Skip Test Before/ });

    fireEvent.click(toggle);
    act(() => void vi.advanceTimersByTime(6000));
    expect(screen.getByRole('button', { name: /^Confirm Skip/ })).toHaveTextContent('Confirm Skip (4)');
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    act(() => void vi.advanceTimersByTime(1000));
    expect(toggle).not.toBeChecked();

    fireEvent.click(toggle);
    expect(screen.getByRole('button', { name: /^Confirm Skip/ })).toHaveTextContent('Confirm Skip (10)');
    expect(api.skipTestBefore).not.toHaveBeenCalled();
  });
});
