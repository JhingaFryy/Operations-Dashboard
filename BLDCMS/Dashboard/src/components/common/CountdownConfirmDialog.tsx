import { useEffect, useId, useState, type ReactNode } from 'react';
import {
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Stack,
  Typography,
  useMediaQuery
} from '@mui/material';
import WarningAmberRoundedIcon from '@mui/icons-material/WarningAmberRounded';

interface CountdownConfirmDialogProps {
  open: boolean;
  title: string;
  children: ReactNode;
  /** Label of the final action; the remaining seconds are appended while it is locked. */
  confirmLabel: string;
  /** How long the confirm button stays disabled after the dialog opens. */
  seconds?: number;
  busy?: boolean;
  confirmDisabled?: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}

/**
 * A confirmation that cannot be accepted by reflex: the confirm button stays disabled for the full
 * `seconds` after the dialog opens ("Confirm Skip (10)" ... "Confirm Skip (1)", then "Confirm
 * Skip"). Cancel works immediately. Closing the dialog - Cancel, Escape or the backdrop, none of
 * which ever confirm - and reopening it starts the countdown again from the beginning.
 *
 * Deliberate user-consent UX only. It is never the security boundary: the action behind it must
 * still be authorised server-side.
 */
export default function CountdownConfirmDialog({
  open,
  title,
  children,
  confirmLabel,
  seconds = 10,
  busy = false,
  confirmDisabled = false,
  onCancel,
  onConfirm
}: CountdownConfirmDialogProps) {
  const [remaining, setRemaining] = useState(seconds);
  const reducedMotion = useMediaQuery('(prefers-reduced-motion: reduce)');
  const hintId = useId();

  useEffect(() => {
    if (!open) {
      setRemaining(seconds);
      return undefined;
    }
    // Measured from the moment it opened, so a delayed tick can never shorten the wait.
    const openedAt = Date.now();
    setRemaining(seconds);
    const timer = window.setInterval(() => {
      const left = Math.max(seconds - Math.floor((Date.now() - openedAt) / 1000), 0);
      setRemaining(left);
      if (left === 0) window.clearInterval(timer);
    }, 250);
    return () => window.clearInterval(timer);
  }, [open, seconds]);

  const locked = remaining > 0;

  return (
    <Dialog
      open={open}
      onClose={busy ? undefined : onCancel}
      maxWidth="sm"
      fullWidth
      aria-labelledby={`${hintId}-title`}
      transitionDuration={reducedMotion ? 0 : undefined}
    >
      <DialogTitle id={`${hintId}-title`}>
        <Stack direction="row" spacing={1.25} alignItems="center">
          <WarningAmberRoundedIcon color="warning" aria-hidden />
          <span>{title}</span>
        </Stack>
      </DialogTitle>
      <DialogContent>
        {children}
        <Typography id={hintId} variant="body2" color="text.secondary" sx={{ mt: 2 }}>
          {locked
            ? `For safety, confirmation unlocks after ${seconds} seconds.`
            : 'You can now confirm.'}
        </Typography>
      </DialogContent>
      <DialogActions sx={{ px: 3, pb: 2 }}>
        {/* Initial focus on Cancel, so Enter can never confirm by accident. */}
        <Button onClick={onCancel} disabled={busy} autoFocus>
          Cancel
        </Button>
        <Button
          onClick={onConfirm}
          variant="contained"
          color="warning"
          disabled={locked || busy || confirmDisabled}
          aria-describedby={hintId}
          startIcon={busy ? <CircularProgress size={16} color="inherit" /> : undefined}
        >
          {locked ? `${confirmLabel} (${remaining})` : confirmLabel}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
