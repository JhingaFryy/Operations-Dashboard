import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type {
  ShedVisitChecksheetHistory,
  ShedVisitHistoryDetail,
  ShedVisitHistoryPage as HistoryPage,
  ShedVisitHistoryRow
} from '../src/types';

const auth = vi.hoisted(() => ({ user: { role: 'Admin' } as { role: string; section_id?: number } }));
const api = vi.hoisted(() => ({
  getShedVisitHistory: vi.fn(),
  getShedVisitHistoryDetail: vi.fn(),
  getShedVisitHistoryLocoModels: vi.fn(),
  getSignedChecksheetDocument: vi.fn()
}));

vi.mock('../src/contexts/AuthContext', () => ({ useAuth: () => ({ user: auth.user }) }));
vi.mock('../src/services/apiService', () => ({ apiService: api }));

import ShedVisitHistoryPage from '../src/pages/ShedVisitHistoryPage';
import { groupChecksheets, signedDocumentChecksheetId, formatDuration } from '../src/utils/visitHistory';

/**
 * BL-DCMS Dashboard's Shed Visit History. Scope, filtering and paging are the backend's
 * (tests/test_shed_visit_history_proxy.py); these pin what the page asks for, that "not recorded"
 * is never shown as zero, that a reset is never a Shed Out, and that signed documents are fetched
 * only through the authenticated API.
 */

function row(overrides: Partial<ShedVisitHistoryRow> = {}): ShedVisitHistoryRow {
  return {
    shed_visit_id: 101,
    loco_number: '39015',
    loco_model: 'WAP-7',
    technology: '3_PHASE',
    schedule_family: 'MINOR',
    schedule_variant: 'IA',
    status: 'IN_SHED',
    operational_phase: 'SCHEDULE_IN_PROGRESS',
    display_label: 'IA In Progress',
    arrival_at: '2026-09-10T08:00:00Z',
    ready_at: null,
    departed_at: null,
    departure_source: null,
    closure: null,
    booking_count: 3,
    checksheet_count: 6,
    ...overrides
  };
}

const RESET = row({
  shed_visit_id: 104,
  status: 'CLOSED',
  display_label: 'Closed administratively (system reset)',
  departed_at: '2026-09-02T08:00:00Z',
  departure_source: 'SYSTEM',
  closure: {
    kind: 'ADMIN_RESET', label: 'Closed administratively (system reset)', at: '2026-09-02T08:00:00Z',
    source: 'SYSTEM', actor_name: 'System', reason: 'Production go-live reset'
  }
});

function checksheet(overrides: Partial<ShedVisitChecksheetHistory> = {}): ShedVisitChecksheetHistory {
  return {
    checksheet_id: 501, template_name: 'Pantograph Performa', schedule_family: 'MINOR',
    workflow_stage_type: 'SCHEDULE_INSPECTION', workflow_group: 'SCHEDULE_INSPECTION', section_id: 9,
    section_name: 'M1-HR', equipment_label: 'Pantograph PT-1', maintenance_type: null, status: 'SUBMITTED',
    created_at: '2026-09-10T13:00:00', created_by_name: 'Tech Ravi', submitted_at: null, submitted_by_name: null,
    approved_at: null, approved_by_name: null, rejected_at: null, rejected_by_name: null, rejection_reason: null,
    signed: false, signed_at: null, signed_by_name: null, signature_verification: null,
    signed_document_available: false, signed_document_url: null, requirement: null,
    ...overrides
  };
}

function detail(overrides: Partial<ShedVisitHistoryDetail> = {}): ShedVisitHistoryDetail {
  return {
    visit: row(),
    timings: {
      milestones: [
        { key: 'arrival', label: 'Shed In (arrival)', at: '2026-09-10T08:00:00Z', actor_name: null, note: null },
        { key: 'test_after_completed', label: 'Test After completed', at: null, actor_name: null, note: null },
        { key: 'departed', label: 'Shed Out', at: null, actor_name: null, note: null }
      ],
      spans: [
        { key: 'test_before', label: 'Test Before duration', seconds: 3600, running: false },
        { key: 'test_after', label: 'Test After duration', seconds: null, running: false }
      ]
    },
    bookings: [
      {
        section_id: 9, section_name: 'M1-HR', booking_count: 1,
        bookings: [{
          booking_id: 701, booking_source: 'LOG_BOOK', booking_source_label: 'Log Book',
          equipment: { node_id: 1843, name: 'Pantograph', path: ['Roof'] }, defect_type: 'Arcing',
          remarks: 'Pan arcing', status: 'REOPENED', created_at: '2026-09-10T13:00:00Z',
          created_by_name: 'Anil M1', origin_checksheet_id: 501, responsible_sections: ['M1-HR'],
          assignments: [{
            assignment_id: 801, section_id: 9, section_name: 'M1-HR', section_code: 'M1-HR', status: 'REOPENED',
            assigned_at: '2026-09-10T13:00:00Z', assigned_by_name: 'System (automatic routing)',
            started_at: '2026-09-10T13:30:00Z', started_by_name: 'Anil M1',
            attended_at: '2026-09-10T14:00:00Z', attended_by_name: 'Anil M1', attendance_remarks: 'Carbon replaced',
            reopens: [{ at: '2026-09-10T15:00:00Z', by_name: 'Technical Admin', reason: 'Arcing again' }]
          }],
          history: [{
            at: '2026-09-10T15:00:00Z', event_type: 'REOPENED', sentence: 'Reopened for M1-HR by Technical Admin',
            actor_name: 'Technical Admin', section_name: 'M1-HR', remarks: null, raw: { to_section_id: 9 }
          }]
        }]
      }
    ],
    booking_scope: 'ALL_SECTIONS',
    checksheets: {
      available: true, message: null,
      items: [
        checksheet({
          checksheet_id: 500, workflow_stage_type: 'TEST_BEFORE', workflow_group: 'TEST_BEFORE', status: 'APPROVED',
          signed: true, signed_at: '2026-09-10T11:05:00', signed_by_name: 'Anil M1', signature_verification: 'VALID',
          signed_document_available: true, signed_document_url: '/checksheet/500/signed-document'
        }),
        checksheet({ requirement: { is_required: false, is_active: true } }),
        checksheet({ checksheet_id: 502, workflow_group: 'MAJOR', schedule_family: 'MAJOR', maintenance_type: 'OVERHAUL' })
      ]
    },
    events: [],
    ...overrides
  };
}

function page(items: ShedVisitHistoryRow[], overrides: Partial<HistoryPage> = {}): { data: HistoryPage } {
  return {
    data: {
      items, total: items.length, page: 1, page_size: 25,
      locomotive_details_available: true, checksheet_counts_available: true, ...overrides
    }
  };
}

function expandChecksheetGroup(label: string) {
  const checksheets = screen.getByRole('region', { name: 'Checksheets' });
  fireEvent.click(within(checksheets).getByRole('button', { name: new RegExp(`^${label}`) }));
}

async function openDetails(visitId: number) {
  const tableRow = await screen.findByTestId(`history-row-${visitId}`);
  fireEvent.click(within(tableRow).getByRole('button', { name: /details for visit/i }));
  return screen.findByRole('region', { name: 'Timings' });
}

beforeEach(() => {
  auth.user = { role: 'Admin' };
  Object.values(api).forEach((fn) => fn.mockReset());
  api.getShedVisitHistory.mockResolvedValue(page([row(), RESET]));
  api.getShedVisitHistoryLocoModels.mockResolvedValue({ data: ['WAG9HC', 'WAP-7'] });
  api.getShedVisitHistoryDetail.mockResolvedValue({ data: detail() });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Shed Visit History (BL-DCMS Dashboard)', () => {
  it('lists visits with type, counts, and a reset shown as "Not a Shed Out"', async () => {
    render(<ShedVisitHistoryPage />);

    const first = await screen.findByTestId('history-row-101');
    expect(first).toHaveTextContent('39015');
    expect(first).toHaveTextContent('WAP-7');
    expect(first).toHaveTextContent('Minor');
    const reset = screen.getByTestId('history-row-104');
    expect(reset).toHaveTextContent('Closed administratively (system reset)');
    expect(reset).toHaveTextContent('Not a Shed Out');
    expect(screen.getByText('2 visits recorded')).toBeInTheDocument();
    expect(api.getShedVisitHistory).toHaveBeenCalledWith({}, 1, 25);
  });

  it('sends filters to the backend and starts from page 1', async () => {
    render(<ShedVisitHistoryPage />);
    await screen.findByTestId('history-row-101');

    fireEvent.change(screen.getByLabelText('Loco number'), { target: { value: '39015' } });
    fireEvent.change(screen.getByLabelText('Arrived from'), { target: { value: '2026-09-01' } });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));

    await waitFor(() =>
      expect(api.getShedVisitHistory).toHaveBeenLastCalledWith({ loco_number: '39015', arrived_from: '2026-09-01' }, 1, 25)
    );
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
    await waitFor(() => expect(api.getShedVisitHistory).toHaveBeenLastCalledWith({}, 1, 25));
  });

  it('pages on the backend', async () => {
    api.getShedVisitHistory.mockResolvedValue(page([row()], { total: 60 }));
    render(<ShedVisitHistoryPage />);
    await screen.findByTestId('history-row-101');

    fireEvent.click(screen.getByRole('button', { name: 'Go to page 2' }));
    await waitFor(() => expect(api.getShedVisitHistory).toHaveBeenLastCalledWith({}, 2, 25));
  });

  it('shows unknown counts as unknown, not zero, and a failure as an error, not an empty archive', async () => {
    api.getShedVisitHistory.mockResolvedValueOnce(
      page([row({ loco_model: null, checksheet_count: null })], { locomotive_details_available: false, checksheet_counts_available: false })
    );
    api.getShedVisitHistoryLocoModels.mockRejectedValue(new Error('down'));
    const { unmount } = render(<ShedVisitHistoryPage />);
    const tableRow = await screen.findByTestId('history-row-101');
    expect(tableRow).toHaveTextContent('Type unknown');
    expect(tableRow.querySelectorAll('td')[8]).toHaveTextContent('—');
    expect(screen.getByText(/could not be read/)).toBeInTheDocument();
    unmount();

    api.getShedVisitHistory.mockRejectedValue({
      response: { status: 502, data: { detail: { code: 'OPERATIONS_DASHBOARD_UNAVAILABLE', message: 'Shed visit history could not be loaded: down' } } }
    });
    render(<ShedVisitHistoryPage />);
    expect(await screen.findByText('Shed visit history could not be loaded: down')).toBeInTheDocument();
    expect(screen.queryByText(/no shed visits/i)).toBeNull();
  });

  it('opens a visit: timings say "Not recorded", bookings and checksheets are grouped', async () => {
    render(<ShedVisitHistoryPage />);
    const timings = await openDetails(101);

    expect(within(timings).getByText('Test After duration').closest('tr')).toHaveTextContent('Not recorded');
    expect(within(timings).getByText('Test Before duration').closest('tr')).toHaveTextContent('1h 0m');
    expect(within(timings).getByText('Shed Out').closest('tr')).toHaveTextContent('Not recorded');

    const bookings = screen.getByRole('region', { name: 'Bookings by section' });
    expect(bookings).toHaveTextContent('M1-HR');
    expect(bookings).toHaveTextContent('Booking #701 · Roof → Pantograph');
    expect(bookings).toHaveTextContent('System (automatic routing)');
    expect(bookings).toHaveTextContent('Technical Admin — “Arcing again”');
    expect(bookings).toHaveTextContent('Raw data (Admin)');

    const checksheets = screen.getByRole('region', { name: 'Checksheets' });
    const titles = Array.from(checksheets.querySelectorAll('.MuiAccordionSummary-content')).map((n) => n.textContent);
    expect(titles).toEqual(['Test Before1 checksheet', 'Minor Inspection1 checksheet', 'Major schedule1 checksheet']);
    expect(checksheets).toHaveTextContent('Optional');
    expect(checksheets).toHaveTextContent('OVERHAUL');
  });

  it('never shows raw data to a Supervisor and says the view is their own section', async () => {
    auth.user = { role: 'Supervisor', section_id: 9 };
    api.getShedVisitHistoryDetail.mockResolvedValue({ data: detail({ booking_scope: 'OWN_SECTION' }) });
    render(<ShedVisitHistoryPage />);
    await openDetails(101);

    expect(screen.getByText("Showing your own section's bookings only.")).toBeInTheDocument();
    expect(screen.queryByText('Raw data (Admin)')).toBeNull();
  });

  it('names an administrative reset in the detail', async () => {
    api.getShedVisitHistoryDetail.mockResolvedValue({ data: detail({ visit: RESET }) });
    render(<ShedVisitHistoryPage />);
    await openDetails(104);

    const note = screen.getByRole('note');
    expect(note).toHaveTextContent('closed administratively by a system reset');
    expect(note).toHaveTextContent('it was not a Shed Out');
    expect(note).toHaveTextContent('Production go-live reset');
  });

  it('opens the signed PDF through the authenticated API into a private blob window', async () => {
    const win = { opener: {} as unknown, location: { href: '' }, close: vi.fn() };
    const open = vi.fn(() => win);
    vi.stubGlobal('open', open);
    URL.createObjectURL = vi.fn(() => 'blob:signed');
    URL.revokeObjectURL = vi.fn();
    api.getSignedChecksheetDocument.mockResolvedValue({ data: new Blob(['%PDF-1.7'], { type: 'application/pdf' }) });
    render(<ShedVisitHistoryPage />);
    await openDetails(101);
    expect(screen.queryByRole('button', { name: /view signed checksheet/i })).toBeNull();
    expandChecksheetGroup('Test Before');

    const buttons = await screen.findAllByRole('button', { name: /view signed checksheet/i });
    expect(buttons).toHaveLength(1);
    fireEvent.click(buttons[0]);

    await waitFor(() => expect(win.location.href).toBe('blob:signed'));
    expect(api.getSignedChecksheetDocument).toHaveBeenCalledWith(500);
    expect(open).toHaveBeenCalledWith('', '_blank');
    expect(win.opener).toBeNull();
  });

  it('shows the backend refusal for a signed document and closes the empty window', async () => {
    const win = { opener: {}, location: { href: '' }, close: vi.fn() };
    vi.stubGlobal('open', vi.fn(() => win));
    URL.createObjectURL = vi.fn(() => 'blob:signed');
    const body = new Blob([JSON.stringify({ detail: { code: 'SIGNED_DOCUMENT_NOT_AVAILABLE', message: 'The signed document for this checksheet could not be found.' } })],
      { type: 'application/json' });
    api.getSignedChecksheetDocument.mockRejectedValue({ response: { status: 404, data: body } });
    render(<ShedVisitHistoryPage />);
    await openDetails(101);
    expandChecksheetGroup('Test Before');

    fireEvent.click(await screen.findByRole('button', { name: /view signed checksheet/i }));
    expect(await screen.findByText('The signed document for this checksheet could not be found.')).toBeInTheDocument();
    expect(win.close).toHaveBeenCalled();
    expect(URL.createObjectURL).not.toHaveBeenCalled();
  });
});

describe('visit history helpers', () => {
  it('accepts only the backend signed-document route', () => {
    expect(signedDocumentChecksheetId('/checksheet/12/signed-document')).toBe(12);
    expect(signedDocumentChecksheetId('/checksheet/12/signed-document?token=x')).toBeNull();
    expect(signedDocumentChecksheetId('https://evil.example/checksheet/12/signed-document')).toBeNull();
    expect(signedDocumentChecksheetId('/storage/pdfs/checksheet_12.pdf')).toBeNull();
    expect(signedDocumentChecksheetId(null)).toBeNull();
  });

  it('orders groups by workflow and keeps unknown families', () => {
    const groups = groupChecksheets([
      checksheet({ checksheet_id: 1, workflow_group: 'GC' }),
      checksheet({ checksheet_id: 2, workflow_group: 'TEST_AFTER' }),
      checksheet({ checksheet_id: 3, workflow_group: 'TEST_BEFORE' })
    ]);
    expect(groups.map((g) => g.label)).toEqual(['Test Before', 'Test After', 'GC']);
    expect(formatDuration(null)).toBe('Not recorded');
    expect(formatDuration(0)).toBe('<1m');
  });
});
