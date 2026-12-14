import { act, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import CountdownConfirmDialog from '../src/components/common/CountdownConfirmDialog';

function Harness({ onConfirm = vi.fn(), onCancel = vi.fn() }: { onConfirm?: () => void; onCancel?: () => void }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button onClick={() => setOpen(true)}>open</button>
      <CountdownConfirmDialog
        open={open}
        title="Skip Test Before?"
        confirmLabel="Confirm Skip"
        onCancel={() => {
          onCancel();
          setOpen(false);
        }}
        onConfirm={onConfirm}
      >
        <p>body</p>
      </CountdownConfirmDialog>
    </>
  );
}

const confirmButton = () => screen.getByRole('button', { name: /^Confirm Skip/ });
const tick = (ms: number) => act(() => void vi.advanceTimersByTime(ms));

describe('CountdownConfirmDialog', () => {
  it('keeps confirm disabled for the full 10 seconds, counting down, then enables it', () => {
    vi.useFakeTimers();
    const onConfirm = vi.fn();
    render(<Harness onConfirm={onConfirm} />);
    fireEvent.click(screen.getByText('open'));

    expect(confirmButton()).toHaveTextContent('Confirm Skip (10)');
    expect(confirmButton()).toBeDisabled();
    fireEvent.click(confirmButton());
    expect(onConfirm).not.toHaveBeenCalled();

    for (let left = 9; left >= 1; left -= 1) {
      tick(1000);
      expect(confirmButton()).toHaveTextContent(`Confirm Skip (${left})`);
      expect(confirmButton()).toBeDisabled();
    }
    tick(999);
    expect(confirmButton()).toBeDisabled();
    tick(1);
    tick(250);
    expect(confirmButton()).toHaveTextContent(/^Confirm Skip$/);
    expect(confirmButton()).toBeEnabled();

    fireEvent.click(confirmButton());
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it('offers Cancel immediately and restarts the countdown when reopened', () => {
    vi.useFakeTimers();
    const onCancel = vi.fn();
    render(<Harness onCancel={onCancel} />);
    fireEvent.click(screen.getByText('open'));
    const cancel = screen.getByRole('button', { name: 'Cancel' });
    expect(cancel).toBeEnabled();
    expect(cancel).toHaveFocus();

    tick(7000);
    expect(confirmButton()).toHaveTextContent('Confirm Skip (3)');
    fireEvent.click(cancel);
    expect(onCancel).toHaveBeenCalledTimes(1);
    tick(1000);

    fireEvent.click(screen.getByText('open'));
    expect(confirmButton()).toHaveTextContent('Confirm Skip (10)');
    expect(confirmButton()).toBeDisabled();
  });

  it('never confirms from Escape', () => {
    vi.useFakeTimers();
    const onConfirm = vi.fn();
    const onCancel = vi.fn();
    render(<Harness onConfirm={onConfirm} onCancel={onCancel} />);
    fireEvent.click(screen.getByText('open'));
    tick(11000);
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(onConfirm).not.toHaveBeenCalled();
  });
});
