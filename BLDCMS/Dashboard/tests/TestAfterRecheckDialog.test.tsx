import { fireEvent, screen, waitFor } from '@testing-library/dom';
import { act } from 'react-dom/test-utils';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { render } from './react18-render';

/**
 * The SHIFT Supervisor's Test After review dialog: every recorded checkpoint shown with its value, ONE
 * confirmation, ONE "Confirm All & Finalize" - no click per checkpoint. The request it sends is the
 * complete per-reading list the server already validates. API mocked; nothing reaches a server.
 */
const api = vi.hoisted(() => ({ getChecksheet: vi.fn(), recheckTestAfter: vi.fn(), revalidateTestAfter: vi.fn() }));
vi.mock('../src/services/apiService', () => ({ apiService: api }));

import TestAfterRecheckDialog from '../src/pages/TestAfterRecheckDialog';

const READINGS = Array.from({ length: 40 }, (_, i) => ({
  field_id: i + 1, field_label: `Checkpoint ${i + 1}`, required: true, field_value: String(100 + i),
}));
const detail = (over = {}) => ({
  data: {
    id: 7, status: 'DRAFT', locomotive_number: '16001', template_name: 'Conventional TB / TA',
    ta_provisional_at: '2026-11-24T05:00:00Z', ta_review_token: 'tok-1', values: READINGS, ...over,
  },
});

const confirmButton = () => screen.getByRole('button', { name: 'Confirm All & Finalize' });
const attest = () => screen.getByRole('checkbox');

describe('Test After review with one confirmation', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.getChecksheet.mockResolvedValue(detail());
    api.recheckTestAfter.mockResolvedValue({ data: { id: 7 } });
    api.revalidateTestAfter.mockResolvedValue({ data: { id: 7 } });
  });

  it('shows every checkpoint with its value and counts, and has no per-checkpoint confirm control', async () => {
    render(<TestAfterRecheckDialog checksheetId={7} onClose={() => {}} onDone={() => {}} />);
    await screen.findByText('Checkpoint 40');
    expect(screen.getAllByRole('textbox', { name: /Reading now for/ })).toHaveLength(40);
    expect(screen.getByText('40 checkpoints')).toBeTruthy();
    expect(screen.getByText('40 unchanged')).toBeTruthy();
    expect(screen.getByText('0 modified')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /^Confirm Checkpoint/ })).toBeNull();
    expect(screen.queryAllByRole('button', { name: /Confirm/ })).toHaveLength(1);       // only Confirm All
  });

  it('confirm all without modifications sends every reading CONFIRMED with the attestation and token', async () => {
    const done = vi.fn();
    render(<TestAfterRecheckDialog checksheetId={7} onClose={() => {}} onDone={done} />);
    await screen.findByText('Checkpoint 1');
    expect(confirmButton()).toHaveProperty('disabled', true);                          // attestation first
    fireEvent.click(attest());
    await act(async () => { fireEvent.click(confirmButton()); });
    expect(api.recheckTestAfter).toHaveBeenCalledTimes(1);
    const [id, payload] = api.recheckTestAfter.mock.calls[0];
    expect(id).toBe(7);
    expect(payload.fields).toHaveLength(40);
    expect(payload.fields.every((f: { decision: string }) => f.decision === 'CONFIRMED')).toBe(true);
    expect(payload).toMatchObject({ all_readings_reviewed: true, review_token: 'tok-1' });
    expect(done).toHaveBeenCalled();
  });

  it('only edited readings are UPDATED; editing withdraws the attestation until confirmed again', async () => {
    render(<TestAfterRecheckDialog checksheetId={7} onClose={() => {}} onDone={() => {}} />);
    await screen.findByText('Checkpoint 1');
    fireEvent.click(attest());
    fireEvent.change(screen.getByRole('textbox', { name: 'Reading now for Checkpoint 5' }), { target: { value: '999' } });
    expect(screen.getByText('1 modified')).toBeTruthy();
    expect(confirmButton()).toHaveProperty('disabled', true);
    fireEvent.click(attest());
    await act(async () => { fireEvent.click(confirmButton()); });
    const payload = api.recheckTestAfter.mock.calls[0][1];
    const updated = payload.fields.filter((f: { decision: string }) => f.decision === 'UPDATED');
    expect(updated).toEqual([{ field_id: 5, value: '999', decision: 'UPDATED' }]);
  });

  it('a stale page is refused with a reload prompt and nothing else', async () => {
    api.recheckTestAfter.mockRejectedValue({ response: { status: 409, data: { detail: { code: 'TEST_AFTER_REVIEW_STALE', message: 'x' } } } });
    render(<TestAfterRecheckDialog checksheetId={7} onClose={() => {}} onDone={() => {}} />);
    await screen.findByText('Checkpoint 1');
    fireEvent.click(attest());
    await act(async () => { fireEvent.click(confirmButton()); });
    await screen.findByText(/changed after you opened this page/);
    expect(confirmButton()).toHaveProperty('disabled', true);
    api.getChecksheet.mockResolvedValue(detail({ ta_review_token: 'tok-2' }));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Reload' })); });
    await waitFor(() => expect(api.getChecksheet).toHaveBeenCalledTimes(2));
  });

  it('a correctable provisional submission is edited and finalised in the same single confirmation', async () => {
    api.getChecksheet.mockResolvedValue(detail({
      status: 'SUBMITTED', ta_evidence_invalidated: true, ta_submission_provisional: true, ta_supervisor_correctable: true,
    }));
    render(<TestAfterRecheckDialog checksheetId={7} mode="revalidate" onClose={() => {}} onDone={() => {}} />);
    await screen.findByText(/correct only those that differ now/);
    fireEvent.change(screen.getByRole('textbox', { name: 'Reading now for Checkpoint 3' }), { target: { value: '777' } });
    expect(screen.getByText('1 modified')).toBeTruthy();
    fireEvent.click(attest());
    await act(async () => { fireEvent.click(confirmButton()); });
    const payload = api.revalidateTestAfter.mock.calls[0][1];
    expect(payload.fields).toHaveLength(40);
    expect(payload.fields.filter((f: { decision: string }) => f.decision === 'UPDATED')).toEqual([{ field_id: 3, value: '777', decision: 'UPDATED' }]);
  });

  it('revalidation of a submitted form is confirm-only: readings are read-only', async () => {
    api.getChecksheet.mockResolvedValue(detail({ status: 'SUBMITTED', ta_evidence_invalidated: true, ta_submission_provisional: true }));
    render(<TestAfterRecheckDialog checksheetId={7} mode="revalidate" onClose={() => {}} onDone={() => {}} />);
    await screen.findByText(/submitted provisionally/);
    expect(screen.getAllByRole('textbox', { name: /Reading now for/ }).every((t) => (t as HTMLInputElement).disabled)).toBe(true);
    fireEvent.click(attest());
    await act(async () => { fireEvent.click(confirmButton()); });
    const payload = api.revalidateTestAfter.mock.calls[0][1];
    expect(payload.fields).toHaveLength(40);
    expect(payload).toMatchObject({ all_readings_reviewed: true, review_token: 'tok-1' });
  });
});
