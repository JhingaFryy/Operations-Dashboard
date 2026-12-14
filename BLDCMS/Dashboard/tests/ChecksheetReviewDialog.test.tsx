import { act, fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import ChecksheetReviewDialog from '../src/pages/ChecksheetReviewDialog';
import type { ChecksheetItem } from '../src/types';

it('starts timing after loading, prevents early approval, and resets on reopen or another checksheet', () => {
  vi.useFakeTimers();
  const approve = vi.fn();
  const detail = { id: 1, status: 'SUBMITTED', individual_dsc_allowed: false, values: [] } as unknown as ChecksheetItem;
  const props = { open: true, checksheet: detail, loading: true, actionInProgress: false, onClose: vi.fn(), onReject: vi.fn(), onApproveV2: approve };
  const view = render(<ChecksheetReviewDialog {...props} />);
  act(() => vi.advanceTimersByTime(15000));
  view.rerender(<ChecksheetReviewDialog {...props} loading={false} />);
  expect(screen.getByRole('button', { name: 'Review for 10s' })).toBeDisabled();
  act(() => vi.advanceTimersByTime(9999));
  fireEvent.click(screen.getByRole('button', { name: /Review for/ }));
  expect(approve).not.toHaveBeenCalled();
  act(() => vi.advanceTimersByTime(1));
  fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
  expect(approve).toHaveBeenCalledTimes(1);
  view.rerender(<ChecksheetReviewDialog {...props} loading={false} open={false} />);
  view.rerender(<ChecksheetReviewDialog {...props} loading={false} />);
  expect(screen.getByRole('button', { name: 'Review for 10s' })).toBeDisabled();
  act(() => vi.advanceTimersByTime(10000));
  view.rerender(<ChecksheetReviewDialog {...props} loading={false} checksheet={{ ...detail, id: 2 }} />);
  expect(screen.getByRole('button', { name: 'Review for 10s' })).toBeDisabled();
});
