import { useEffect, useState } from 'react';
import {
  Alert,
  Accordion,
  AccordionDetails,
  AccordionSummary,
  Box,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Grid,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Typography,
  alpha,
  useTheme
} from '@mui/material';
import { motion } from 'framer-motion';
import ExpandMoreRoundedIcon from '@mui/icons-material/ExpandMoreRounded';
import CheckCircleRoundedIcon from '@mui/icons-material/CheckCircleRounded';
import CancelRoundedIcon from '@mui/icons-material/CancelRounded';
import VerifiedUserRoundedIcon from '@mui/icons-material/VerifiedUserRounded';
import ThumbDownRoundedIcon from '@mui/icons-material/ThumbDownRounded';
import type { ChecksheetItem } from '../types';
import { formatIST } from '../utils/formatDate';
import { approveButtonLabel, evaluateIndividualDscGate } from '../utils/individualDsc';
import { isNonConforming, nonConformanceLabel } from '../utils/checkpointConformance';
import StatusChip from '../components/common/StatusChip';

interface ChecksheetReviewDialogProps {
  open: boolean;
  checksheet: ChecksheetItem | null;
  loading: boolean;
  actionInProgress: boolean;
  onClose: () => void;
  /** Omitted for a Shed-Out visit's checksheet: it may be approved, never rejected (SHIFT workflow correction). */
  onReject?: () => void;
  onApproveV2: () => void;
}

const FIELD_ROWS: Array<{ label: string; value: (c: ChecksheetItem) => string }> = [
  { label: 'Work Type', value: (c) => c.work_type || '-' },
  // Module 32: only ever set for Traction Motor checksheets - every other equipment shows '-'
  // here, consistent with how every other optional field row already renders.
  { label: 'Traction Motor Number', value: (c) => c.traction_motor_number || '-' },
  { label: 'Maintenance Type', value: (c) => c.maintenance_type || '-' },
  { label: 'Locomotive Number', value: (c) => c.locomotive_number || '-' },
  { label: 'Locomotive Type', value: (c) => c.locomotive_type || '-' },
  { label: 'Technology', value: (c) => c.technology || '-' },
  { label: 'Equipment', value: (c) => c.equipment_name || '-' },
  { label: 'Section', value: (c) => c.section_name || '-' },
  { label: 'Technician Name', value: (c) => c.technician_name || c.technician_mobile || '-' },
  { label: 'Employee ID', value: (c) => c.technician_employee_id || '-' },
  { label: 'Submission Date & Time', value: (c) => formatIST(c.submitted_at) }
];

/**
 * Read-only Supervisor Review screen (Module 29.8) - the only path to Approve/Reject for a
 * Supervisor is through here, replacing the old direct list-row Approve/Reject icon buttons.
 * Work Type is displayed exactly as the technician selected it on Android; nothing here is
 * editable, so there is no textbox for a Supervisor to alter it with.
 */
export default function ChecksheetReviewDialog({
  open,
  checksheet,
  loading,
  actionInProgress,
  onClose,
  onReject,
  onApproveV2
}: ChecksheetReviewDialogProps) {
  const theme = useTheme();
  const [detailsOpen, setDetailsOpen] = useState(true);
  const [pointsOpen, setPointsOpen] = useState(true);
  const [reviewSeconds, setReviewSeconds] = useState(10);

  useEffect(() => {
    setReviewSeconds(10);
    if (!open || loading || !checksheet) return;
    const started = Date.now();
    const timer = window.setInterval(() => {
      setReviewSeconds(Math.max(0, 10 - Math.floor((Date.now() - started) / 1000)));
    }, 250);
    return () => window.clearInterval(timer);
  }, [open, loading, checksheet?.id]);

  const checkingPoints = (checksheet?.values || [])
    .filter((v) => v.field_type !== 'group')
    .sort((a, b) => a.display_order - b.display_order);

  // Existing data only - `required` + presence of `field_value` is the one signal already carried
  // by ChecksheetValueDetailItem, so "missing a required observation" is the one badge that can be
  // shown honestly without fabricating a pass/fail verdict the backend never computed.
  const missingCount = checkingPoints.filter((p) => p.required && !p.field_value).length;
  const failedCount = checkingPoints.filter(isNonConforming).length;

  // Module 40 fix: SUBMITTED/UNDER_REVIEW is necessary but no longer sufficient. A Minor
  // Inspection checksheet on a SECTION_SIGNOFF visit is approved and signed as part of its whole
  // section, so individual "Approve & Sign (emBridge)" must not be offered here - it is refused
  // by the backend. The rule lives in utils/individualDsc.ts so it is actually tested; a
  // PER_CHECKSHEET_DSC visit, and anything non-Minor, still reaches 'ALLOWED' unchanged.
  const dscGate = evaluateIndividualDscGate(checksheet);
  // Decidable under EITHER workflow now. What differs is what Approve DOES: the legacy flow opens
  // the emBridge signing dialog, the section-sign-off flow confirms and PATCHes the status.
  const canDecide = dscGate.decision !== 'NOT_DECIDABLE';
  const approveLabel = approveButtonLabel(checksheet);

  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="md">
      <DialogTitle>
        <Stack direction="row" alignItems="center" spacing={1.5}>
          <span>Review Checksheet{checksheet?.id ? ` #${checksheet.id}` : ''}</span>
          {checksheet ? <StatusChip status={checksheet.status} /> : null}
        </Stack>
      </DialogTitle>
      <DialogContent dividers>
        {loading || !checksheet ? (
          <Box sx={{ display: 'flex', justifyContent: 'center', p: 4 }}>
            <CircularProgress />
          </Box>
        ) : (
          <Box>
            {failedCount > 0 && (
              <Alert severity="error" sx={{ mb: 2 }}>
                {failedCount} observation(s) out of specification. Review the highlighted values against their standards.
              </Alert>
            )}
            <Accordion
              expanded={detailsOpen}
              onChange={(_, exp) => setDetailsOpen(exp)}
              disableGutters
              sx={{ '&:before': { display: 'none' } }}
            >
              <AccordionSummary expandIcon={<ExpandMoreRoundedIcon />}>
                <Typography variant="subtitle1" fontWeight={700}>Checksheet Details</Typography>
              </AccordionSummary>
              <AccordionDetails>
                <Grid container spacing={2}>
                  {FIELD_ROWS.map((row) => (
                    <Grid item xs={12} sm={6} key={row.label}>
                      <Typography variant="caption" color="text.secondary">{row.label}</Typography>
                      <Typography variant="body2" fontWeight={600}>{row.value(checksheet)}</Typography>
                    </Grid>
                  ))}
                </Grid>
              </AccordionDetails>
            </Accordion>

            <Accordion
              expanded={pointsOpen}
              onChange={(_, exp) => setPointsOpen(exp)}
              disableGutters
              sx={{ '&:before': { display: 'none' }, mt: 1.5 }}
            >
              <AccordionSummary expandIcon={<ExpandMoreRoundedIcon />}>
                <Stack direction="row" alignItems="center" spacing={1.5}>
                  <Typography variant="subtitle1" fontWeight={700}>Checking Points</Typography>
                  {missingCount > 0 ? (
                    <Box
                      component="span"
                      sx={{
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: 0.5,
                        px: 1,
                        py: 0.2,
                        borderRadius: 999,
                        fontSize: '0.7rem',
                        fontWeight: 700,
                        color: theme.palette.error.main,
                        bgcolor: alpha(theme.palette.error.main, theme.palette.mode === 'dark' ? 0.16 : 0.1),
                        border: `1px solid ${alpha(theme.palette.error.main, 0.35)}`
                      }}
                    >
                      <CancelRoundedIcon sx={{ fontSize: 13 }} /> {missingCount} missing
                    </Box>
                  ) : (
                    <Box
                      component="span"
                      sx={{
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: 0.5,
                        px: 1,
                        py: 0.2,
                        borderRadius: 999,
                        fontSize: '0.7rem',
                        fontWeight: 700,
                        color: theme.palette.success.main,
                        bgcolor: alpha(theme.palette.success.main, theme.palette.mode === 'dark' ? 0.16 : 0.1),
                        border: `1px solid ${alpha(theme.palette.success.main, 0.35)}`
                      }}
                    >
                      <CheckCircleRoundedIcon sx={{ fontSize: 13 }} /> All complete
                    </Box>
                  )}
                </Stack>
              </AccordionSummary>
              <AccordionDetails>
                {checkingPoints.length === 0 ? (
                  <Alert severity="info">No checking points recorded for this checksheet.</Alert>
                ) : (
                  <TableContainer>
                    <Table size="small">
                      <TableHead>
                        <TableRow>
                          <TableCell>Sr. No.</TableCell>
                          <TableCell>Checking Point Details</TableCell>
                          <TableCell>Standard</TableCell>
                          <TableCell>Authority</TableCell>
                          <TableCell>Observation</TableCell>
                        </TableRow>
                      </TableHead>
                      <TableBody>
                        {checkingPoints.map((point, index) => {
                          const missing = point.required && !point.field_value;
                          // The backend's own PASS/FAIL verdict - the same call pdf_service
                          // renders in red. Never recomputed here; see utils/checkpointConformance.
                          const failed = isNonConforming(point);
                          const flagged = failed || missing;
                          return (
                            <motion.tr
                              key={point.field_id}
                              initial={{ opacity: 0, y: 4 }}
                              animate={{ opacity: 1, y: 0 }}
                              transition={{ duration: 0.2, delay: Math.min(index * 0.015, 0.3) }}
                              style={{
                                display: 'table-row',
                                backgroundColor: flagged ? alpha(theme.palette.error.main, theme.palette.mode === 'dark' ? 0.08 : 0.05) : 'transparent'
                              }}
                            >
                              <TableCell>{point.display_order}</TableCell>
                              <TableCell>{point.field_label}</TableCell>
                              <TableCell>{point.standard_value || '-'}</TableCell>
                              <TableCell>{point.authority_reference || '-'}</TableCell>
                              {/* ONLY the offending observation is emphasised - the label,
                                  standard and authority columns stay ordinary text, so a failing
                                  row reads as one red value rather than a red row of noise.
                                  error.main is the theme's danger token and resolves correctly in
                                  both light and dark mode; no hex is written here. */}
                              <TableCell sx={{ color: flagged ? 'error.main' : undefined, fontWeight: flagged ? 700 : undefined }}>
                                {point.field_value || (missing ? 'Missing' : '-')}
                                {failed ? (
                                  <Box
                                    component="span"
                                    sx={{
                                      display: 'inline-flex',
                                      alignItems: 'center',
                                      ml: 1,
                                      px: 0.75,
                                      py: 0.1,
                                      borderRadius: 999,
                                      fontSize: '0.65rem',
                                      fontWeight: 700,
                                      letterSpacing: '0.02em',
                                      color: theme.palette.error.main,
                                      bgcolor: alpha(theme.palette.error.main, theme.palette.mode === 'dark' ? 0.16 : 0.1),
                                      border: `1px solid ${alpha(theme.palette.error.main, 0.35)}`
                                    }}
                                  >
                                    {nonConformanceLabel(point)}
                                  </Box>
                                ) : null}
                              </TableCell>
                            </motion.tr>
                          );
                        })}
                      </TableBody>
                    </Table>
                  </TableContainer>
                )}
              </AccordionDetails>
            </Accordion>

            {dscGate.decision === 'APPROVE_WITHOUT_SIGNATURE' ? (
              <Alert severity="info" icon={<VerifiedUserRoundedIcon fontSize="inherit" />} sx={{ mt: 2 }}>
                {dscGate.message}
              </Alert>
            ) : null}

            {checksheet.status === 'REJECTED' && checksheet.rejection_reason ? (
              <Alert severity="error" sx={{ mt: 2 }}>Rejection reason: {checksheet.rejection_reason}</Alert>
            ) : null}
          </Box>
        )}
      </DialogContent>
      <DialogActions sx={{ px: 3, pb: 3 }}>
        <Button onClick={onClose} disabled={actionInProgress}>Close</Button>
        {canDecide ? (
          <>
            {onReject && (
              <motion.div whileHover={{ scale: actionInProgress || loading ? 1 : 1.03 }} whileTap={{ scale: actionInProgress || loading ? 1 : 0.97 }}>
                <Button color="error" variant="outlined" startIcon={<ThumbDownRoundedIcon />} onClick={onReject} disabled={actionInProgress || loading}>
                  Reject
                </Button>
              </motion.div>
            )}
            <motion.div whileHover={{ scale: actionInProgress || loading ? 1 : 1.03 }} whileTap={{ scale: actionInProgress || loading ? 1 : 0.97 }}>
              {/* ONE handler, two workflows. The page decides what Approve means from the same
                  gate this dialog reads (see utils/individualDsc.approvalRequiresSignature), so
                  the emBridge dialog cannot be launched for a section-sign-off checksheet. */}
              <Button
                color="primary"
                variant="contained"
                startIcon={<VerifiedUserRoundedIcon />}
                onClick={() => { if (reviewSeconds === 0 && open && !loading) onApproveV2(); }}
                disabled={actionInProgress || loading || reviewSeconds > 0}
              >
                {reviewSeconds > 0 ? `Review for ${reviewSeconds}s` : approveLabel}
              </Button>
            </motion.div>
          </>
        ) : null}
      </DialogActions>
    </Dialog>
  );
}
