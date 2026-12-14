import { useCallback, useEffect, useMemo, useState } from 'react';
import { isScopeConflict } from '../utils/scopeToken';
import {
  Alert,
  Box,
  Button,
  Checkbox,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from '@mui/material';
import type { ChecksheetItem } from '../types';
import { apiService } from '../services/apiService';
import { getErrorMessage } from '../utils/apiError';
import { formatIST } from '../utils/formatDate';
import {
  buildRecheckRows,
  buildReviewPayload,
  editRowValue,
  isStaleReview,
  resetRow,
  reviewReady,
  reviewSummary,
  revalidationState,
  rowDecision,
  rowProblem,
  type RecheckRow,
} from '../utils/testAfterRecheck';

interface Props {
  checksheetId: number | null;
  /** recheck: an open DRAFT/REJECTED form whose readings were taken before the current maintenance state
   *  (readings may be corrected). revalidate: a SUBMITTED/APPROVED form invalidated by a later maintenance
   *  change, or submitted provisionally (confirm-only - a submitted form is corrected by rejection). */
  mode?: 'recheck' | 'revalidate';
  onClose: () => void;
  onDone: (updated: ChecksheetItem) => void;
}

/**
 * SHIFT Supervisor review of Test After readings after maintenance, with ONE checksheet-level confirmation.
 *
 * Every recorded checkpoint is listed with its value. The Supervisor changes only readings that changed
 * (where correction is permitted) and confirms once that all readings were reviewed on the locomotive.
 * Nothing is pre-confirmed by the server: the request lists every reading, and the server re-checks who
 * may do this, the maintenance state, the field rules, and that this page is not stale.
 */
export default function TestAfterRecheckDialog({ checksheetId, mode = 'recheck', onClose, onDone }: Props) {
  const revalidate = mode === 'revalidate';
  const [loading, setLoading] = useState(false);
  const [checksheet, setChecksheet] = useState<ChecksheetItem | null>(null);
  const [rows, setRows] = useState<RecheckRow[]>([]);
  const [remarks, setRemarks] = useState('');
  const [attested, setAttested] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [stale, setStale] = useState(false);

  const load = useCallback(() => {
    if (checksheetId == null) return () => {};
    let cancelled = false;
    setLoading(true);
    setError(null);
    setStale(false);
    setAttested(false);
    apiService
      .getChecksheet(checksheetId)
      .then((res) => {
        if (cancelled) return;
        setChecksheet(res.data);
        setRows(buildRecheckRows(res.data.values ?? []));
      })
      .catch((err) => !cancelled && setError(getErrorMessage(err, 'Unable to load this Test After checksheet.')))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [checksheetId]);

  useEffect(() => {
    setRemarks('');
    return load();
  }, [load]);

  // Open forms (recheck) are correctable; a submitted one only when the server says so (unsigned, SUBMITTED,
  // provisional evidence). The server enforces the same rule - this only decides what the page offers.
  const allowEdits = !revalidate || Boolean(checksheet?.ta_supervisor_correctable);
  const summary = useMemo(() => reviewSummary(rows), [rows]);
  const evidence = revalidationState(checksheet?.ta_evidence_invalidated);
  const reviewToken = checksheet?.ta_review_token ?? null;
  const opts = { allowEdits, attested, reviewToken, remarks };
  const ready = (!revalidate || evidence === 'INVALIDATED') && reviewReady(rows, opts);
  const update = (index: number, next: RecheckRow) => setRows((prev) => prev.map((r, i) => (i === index ? next : r)));

  const submit = async () => {
    if (checksheetId == null || !ready) return;
    setBusy(true);
    setError(null);
    try {
      const payload = buildReviewPayload(rows, opts);
      const res = revalidate
        ? await apiService.revalidateTestAfter(checksheetId, payload)
        : await apiService.recheckTestAfter(checksheetId, payload);
      onDone(res.data);
    } catch (err) {
      // PPIO Phase 2: a form superseded by a schedule revision ("Schedule mismatch: ...") is stale too - the
      // review token already binds the scope through the maintenance digest; refresh, never resubmit.
      if (isStaleReview(err) || isScopeConflict(err)) {
        setStale(true);
        setError(null);
      } else {
        setError(getErrorMessage(err, 'The confirmation could not be saved. Nothing was changed.'));
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={checksheetId != null} onClose={busy ? undefined : onClose} maxWidth="md" fullWidth>
      <DialogTitle>{revalidate ? 'Revalidate submitted Test After readings' : 'Review Test After readings after maintenance'}</DialogTitle>
      <DialogContent dividers>
        {loading ? (
          <Box sx={{ display: 'flex', justifyContent: 'center', py: 4 }}>
            <CircularProgress />
          </Box>
        ) : (
          <Stack spacing={2}>
            {checksheet && (
              <Typography variant="body2" color="text.secondary">
                Locomotive {checksheet.locomotive_number ?? '-'} · {checksheet.template_name ?? 'Test After'} ·{' '}
                {revalidate ? `status ${checksheet.status}` : `readings provisional since ${formatIST(checksheet.ta_provisional_at ?? null)}`}
              </Typography>
            )}
            {stale && (
              <Alert
                severity="warning"
                action={<Button color="inherit" size="small" onClick={() => load()}>Reload</Button>}
              >
                The readings or the locomotive's maintenance changed after you opened this page. Nothing was saved.
                Reload, review the readings again and confirm.
              </Alert>
            )}
            {revalidate ? (
              evidence === 'INVALIDATED' ? (
                <Alert severity="warning">
                  {checksheet?.ta_submission_provisional
                    ? 'These readings were submitted provisionally, before the maintenance on this locomotive was complete.'
                    : 'Maintenance on this locomotive changed after these readings were submitted.'}{' '}
                  {allowEdits
                    ? 'Review every reading on the locomotive and correct only those that differ now. The technician\'s ' +
                      'original readings and your corrections are kept in the audit history; the submission itself is unchanged.'
                    : 'Review every reading on the locomotive. These readings cannot be changed here: if one has changed, ' +
                      'do not confirm - reject the checksheet so it can be corrected (an approved, signed checksheet is ' +
                      'never modified). The readings, any signature and the signed document stay as they are.'}
                </Alert>
              ) : evidence === 'CURRENT' ? (
                <Alert severity="success">These readings still match the current maintenance state. Nothing to revalidate.</Alert>
              ) : (
                <Alert severity="error">The maintenance state could not be confirmed with Operations Dashboard. Try again later.</Alert>
              )
            ) : (
              <Alert severity="info">
                These readings were taken before the maintenance work was complete, or the maintenance changed since.
                Review every reading on the locomotive and change only those that differ now. The original readings are
                kept in the audit history.
              </Alert>
            )}
            {rows.length === 0 && !error ? (
              <Typography>No recorded readings to review.</Typography>
            ) : (
              <>
                <Stack direction="row" spacing={1} aria-label="Review summary">
                  <Chip label={`${summary.total} checkpoints`} />
                  <Chip label={`${summary.unchanged} unchanged`} color="success" variant="outlined" />
                  <Chip label={`${summary.modified} modified`} color={summary.modified ? 'warning' : 'default'} variant="outlined" />
                </Stack>
                <Table size="small" stickyHeader>
                  <TableHead>
                    <TableRow>
                      <TableCell>Checkpoint</TableCell>
                      <TableCell>Recorded reading</TableCell>
                      <TableCell>{allowEdits ? 'Reading now (edit only if changed)' : 'Reading now'}</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {rows.map((row, i) => {
                      const problem = rowProblem(row, allowEdits);
                      const modified = rowDecision(row) === 'UPDATED';
                      return (
                        <TableRow key={row.fieldId} selected={modified}>
                          <TableCell>{row.label}{row.unit ? ` (${row.unit})` : ''}</TableCell>
                          <TableCell>{row.original}</TableCell>
                          <TableCell>
                            <Stack direction="row" spacing={1} alignItems="flex-start">
                              <TextField
                                size="small"
                                value={row.value}
                                disabled={busy || !allowEdits}
                                onChange={(e) => {
                                  update(i, editRowValue(row, e.target.value));
                                  setAttested(false);
                                }}
                                error={Boolean(problem)}
                                helperText={problem ?? (modified ? 'Modified' : ' ')}
                                inputProps={{ 'aria-label': `Reading now for ${row.label}` }}
                              />
                              {modified && allowEdits && (
                                <Button size="small" onClick={() => update(i, resetRow(row))} disabled={busy}>Reset</Button>
                              )}
                            </Stack>
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              </>
            )}
            <TextField
              label="Remarks (optional)"
              value={remarks}
              onChange={(e) => setRemarks(e.target.value)}
              disabled={busy}
              multiline
              minRows={2}
              inputProps={{ maxLength: 1000 }}
            />
            {rows.length > 0 && (
              <FormControlLabel
                control={<Checkbox checked={attested} onChange={(e) => setAttested(e.target.checked)} disabled={busy} />}
                label={`I have reviewed all ${summary.total} readings on the locomotive after the maintenance` +
                  (summary.modified ? ` (${summary.modified} modified).` : ' and they are unchanged.')}
              />
            )}
            {error && <Alert severity="error">{error}</Alert>}
          </Stack>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={busy}>Cancel</Button>
        <Button variant="contained" onClick={submit} disabled={!ready || busy || loading || stale}>
          {busy ? 'Saving…' : 'Confirm All & Finalize'}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
