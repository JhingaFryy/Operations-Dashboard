import { screen, waitFor, within, fireEvent } from '@testing-library/dom';
import { render } from './react18-render';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';

/**
 * Filter lookups on the Dashboard and Reports pages: independent loading, no user-directory
 * request for accounts the backend refuses it to, and a visible notice for what failed.
 */
const auth = vi.hoisted(() => ({ user: {} as Record<string, unknown> }));
const api = vi.hoisted(() => ({
  getSections: vi.fn(),
  getEquipment: vi.fn(),
  getLocomotives: vi.fn(),
  getUsers: vi.fn(),
  getChecksheetAnalytics: vi.fn(),
  getChecksheets: vi.fn(),
  exportReportPdf: vi.fn()
}));
vi.mock('../src/contexts/AuthContext', () => ({ useAuth: () => ({ user: auth.user }) }));
vi.mock('../src/services/apiService', () => ({ apiService: api }));
vi.mock('../src/components/OperationsDashboardButton', () => ({ OperationsDashboardButton: () => null }));

import DashboardPage from '../src/pages/DashboardPage';
import ReportsPage from '../src/pages/ReportsPage';

const ADMIN = { role: 'Admin', capabilities: { is_planning_section: false, can_perform_checksheet_work: true } };
const MAINT_SUP = { role: 'Supervisor', section_id: 9, capabilities: { is_planning_section: false, can_perform_checksheet_work: true } };
const PPIO_SUP = { role: 'Supervisor', section_id: 30, capabilities: { is_planning_section: true, can_perform_checksheet_work: false } };
const forbidden = () => Promise.reject(Object.assign(new Error('Request failed with status code 403'), { response: { status: 403 } }));
const offline = () => Promise.reject(new Error('Network Error'));

function seed() {
  for (const fn of Object.values(api)) fn.mockReset();
  api.getSections.mockResolvedValue({ data: [{ id: 9, name: 'M1-HR' }] });
  api.getEquipment.mockResolvedValue({ data: [{ id: 5, equipment_name: 'Traction Motor' }] });
  api.getLocomotives.mockResolvedValue({ data: [{ id: 7, loco_number: '41642', technology: '3PHASE', loco_model: 'WAG9' }] });
  api.getUsers.mockImplementation((p: { role: string }) => Promise.resolve({ data: { items: [{ id: 1, name: `A ${p.role}`, mobile: '9' }], total: 1 } }));
  api.getChecksheetAnalytics.mockResolvedValue({ data: {
    total_locomotives: 1, total_equipment: 1, total_technicians: 1, total_supervisors: 1, today_submitted: 0,
    pending_review: 0, signed: 0, rejected: 0, needs_correction: 0, daily_trend: [], by_section: [], by_equipment: [],
    status_distribution: { DRAFT: 0, SUBMITTED: 0, UNDER_REVIEW: 0, APPROVED: 0, REJECTED: 0 }, recent_activity: [],
    by_schedule: [], by_locomotive: [], by_technician: [], active_visit_workload: [], active_visits_available: true } });
  api.getChecksheets.mockResolvedValue({ data: { items: [], total: 0 } });
}

/** The MUI Select whose InputLabel reads `label` (MUI does not tie that label to the combobox). */
function comboFor(label: string): HTMLElement | null {
  const labelEl = screen.queryAllByText(label, { selector: 'label' })[0];
  return (labelEl?.closest('.MuiFormControl-root')?.querySelector('[role="combobox"]') as HTMLElement) ?? null;
}

async function openSelect(label: string) {
  const combo = await waitFor(() => { const c = comboFor(label); if (!c) throw new Error(`no ${label} filter`); return c; });
  fireEvent.mouseDown(combo);
  return screen.findByRole('listbox');
}

const pages = [
  { name: 'DashboardPage', Page: DashboardPage, userFilter: 'Supervisor', userRole: 'Supervisor' },
  { name: 'ReportsPage', Page: ReportsPage, userFilter: 'Technician', userRole: 'Technician' }
];

describe.each(pages)('$name filter lookups', ({ Page, userFilter, userRole }) => {
  beforeEach(seed);
  const renderPage = () => render(<MemoryRouter><Page /></MemoryRouter>);

  it('Admin: loads the user directory and every filter', async () => {
    auth.user = ADMIN;
    renderPage();
    await waitFor(() => expect(api.getUsers).toHaveBeenCalledWith(expect.objectContaining({ role: userRole })));
    expect(await within(await openSelect(userFilter)).findByText(`A ${userRole}`)).toBeTruthy();
    fireEvent.keyDown(screen.getByRole('listbox'), { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('listbox')).toBeNull());
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('maintenance Supervisor: never requests /users/, keeps the other filters, no user filter', async () => {
    auth.user = MAINT_SUP;
    renderPage();
    await waitFor(() => expect(api.getLocomotives).toHaveBeenCalled());
    expect(api.getUsers).not.toHaveBeenCalled();
    expect(comboFor(userFilter)).toBeNull();
    expect(await within(await openSelect('Equipment')).findByText('Traction Motor')).toBeTruthy();
    fireEvent.keyDown(screen.getByRole('listbox'), { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('listbox')).toBeNull());
    expect(await within(await openSelect('Locomotive')).findByText('41642')).toBeTruthy();
    expect(screen.queryByText(/Couldn.t load/)).toBeNull();
  });

  it('planning (PPIO) Supervisor: allowed to load the user directory', async () => {
    auth.user = PPIO_SUP;
    renderPage();
    await waitFor(() => expect(api.getUsers).toHaveBeenCalled());
    expect(await within(await openSelect(userFilter)).findByText(`A ${userRole}`)).toBeTruthy();
  });

  it('a /users/ 403 keeps sections, equipment and locomotives, and says what failed', async () => {
    auth.user = ADMIN;
    api.getUsers.mockImplementation(forbidden);
    renderPage();
    expect(await screen.findByText(new RegExp(`load the ${userRole}s filter options`))).toBeTruthy();
    expect(await within(await openSelect('Equipment')).findByText('Traction Motor')).toBeTruthy();
    fireEvent.keyDown(screen.getByRole('listbox'), { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('listbox')).toBeNull());
    expect(await within(await openSelect('Locomotive')).findByText('41642')).toBeTruthy();
  });

  it('partial network failure names only the failed lookups; Retry reloads them', async () => {
    auth.user = MAINT_SUP;
    api.getEquipment.mockImplementationOnce(offline);
    renderPage();
    expect(await screen.findByText(/load the Equipment filter options/)).toBeTruthy();
    expect(await within(await openSelect('Locomotive')).findByText('41642')).toBeTruthy();
    fireEvent.keyDown(screen.getByRole('listbox'), { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('listbox')).toBeNull());
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(screen.queryByText(/Couldn.t load/)).toBeNull());
    expect(await within(await openSelect('Equipment')).findByText('Traction Motor')).toBeTruthy();
    expect(api.getUsers).not.toHaveBeenCalled();
  });
});
