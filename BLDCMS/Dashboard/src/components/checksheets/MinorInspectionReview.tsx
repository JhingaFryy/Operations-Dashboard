import { isPlanningUser } from '../../utils/sectionCapability';
import { useCallback, useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import {
  Alert,
  Box,
  Button,
  ToggleButton,
  ToggleButtonGroup,
  Chip,
  CircularProgress,
  Collapse,
  FormControl,
  InputLabel,
  MenuItem,
  Paper,
  Select,
  Stack,
  TextField,
  Typography,
  alpha,
  useTheme,
} from '@mui/material';
import ExpandMoreRoundedIcon from '@mui/icons-material/ExpandMoreRounded';
import CheckCircleRoundedIcon from '@mui/icons-material/CheckCircleRounded';
import CancelRoundedIcon from '@mui/icons-material/CancelRounded';
import DrawRoundedIcon from '@mui/icons-material/DrawRounded';
import PictureAsPdfRoundedIcon from '@mui/icons-material/PictureAsPdfRounded';
import { apiService } from '../../services/apiService';
import { useAuth } from '../../contexts/AuthContext';
import { getErrorMessage } from '../../utils/apiError';
import { isScopeConflict, SCOPE_CONFLICT_MESSAGE } from '../../utils/scopeToken';
import { formatIST } from '../../utils/formatDate';
import DigitalSignatureDialogV2 from '../../pages/DigitalSignatureDialogV2';
import type { SigningTarget } from '../../pages/DigitalSignatureDialogV2';
import ChecksheetReviewDialog from '../../pages/ChecksheetReviewDialog';
import type { ChecksheetItem } from '../../types';
import EmptyState from '../common/EmptyState';
import {
  EMPTY_MINOR_FILTERS,
  approvalSummary,
  canReview,
  canSign,
  filterVisits,
  historyPageCount,
  minorFilterOptions,
  orderedChecksheets,
  requirePinnedChecksheetIds,
  sectionBadge,
  sectionKey,
  sectionCountBreakdown,
  sectionProgressLabel,
  showsEmptyState,
  showsSectionCards,
  signedSummary,
  supervisorSection,
  visitKey,
} from '../../utils/minorReview';
import type {
  MinorHistoryQuery,
  MinorChecksheetItem,
  MinorReviewFilters,
  MinorSectionReview,
  MinorVisitReview,
} from '../../utils/minorReview';

/**
 * The Minor Inspection review surface: LOCOMOTIVE VISIT -> SECTION -> EQUIPMENT CHECKSHEET.
 *
 * WHY CARDS AND NOT A TABLE. A Minor Inspection is dozens of small equipment checksheets per
 * locomotive across several sections. A flat table of them is where the old page made a
 * Supervisor hunt; the hierarchy here matches how the work is actually organised, and every level
 * is COLLAPSED by default so the page opens as a short list of locomotives rather than hundreds
 * of rows.
 *
 * WHAT A SUPERVISOR SEES. No section card. A Supervisor has exactly one section
 * (`users.section_id` is a single column - there is no multi-section assignment anywhere in the
 * schema), so a section card between the locomotive and their checksheets would be a click that
 * reveals nothing new. They expand a locomotive and get their own checksheets directly, with the
 * Sign button on the locomotive card itself.
 *
 * WHAT AN ADMIN SEES. Every section as its own collapsed card, because for an Admin the section
 * level carries real information: which sections are signed, which are waiting.
 *
 * AUTHORIZATION IS NOT DECIDED HERE. Approve, Reject and Sign are offered from flags the server
 * computed from the authenticated user row, and the server refuses an unauthorized call whatever
 * this component renders.
 */

interface RejectPrompt {
  checksheetId: number;
  equipmentName: string;
}

export default function MinorInspectionReview({ scheduleFamily = 'MINOR' }: { scheduleFamily?: 'MINOR' | 'MAJOR' }) {
  const inspectionLabel = scheduleFamily === 'MAJOR' ? 'TOH/IOH Inspection' : 'Minor Inspection';
  const theme = useTheme();
  const { user } = useAuth();

  const [visits, setVisits] = useState<MinorVisitReview[]>([]);
  const [unavailable, setUnavailable] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [filters, setFilters] = useState<MinorReviewFilters>(EMPTY_MINOR_FILTERS);

  // Expansion is keyed by visit id (and section id inside it), never by array position or by
  // locomotive number - re-sorting or re-filtering must not transfer one card's open state to
  // another, and the same locomotive can legitimately appear twice for two different visits.
  const [openVisits, setOpenVisits] = useState<Record<string, boolean>>({});
  const [openSections, setOpenSections] = useState<Record<string, boolean>>({});

  const [busyChecksheet, setBusyChecksheet] = useState<number | null>(null);
  const [reviewItem, setReviewItem] = useState<MinorChecksheetItem | null>(null);
  const [reviewDetail, setReviewDetail] = useState<ChecksheetItem | null>(null);
  const [reviewLoading, setReviewLoading] = useState(false);
  const [rejectPrompt, setRejectPrompt] = useState<RejectPrompt | null>(null);
  const [rejectReason, setRejectReason] = useState('');
  const [signTarget, setSignTarget] = useState<{ visit: MinorVisitReview; section: MinorSectionReview } | null>(null);

  // Shed-out history (read-only): searched and paged on the server; the active view stays the default.
  const [mode, setMode] = useState<'active' | 'history'>('active');
  const [historyLoco, setHistoryLoco] = useState('');
  const [historyVisit, setHistoryVisit] = useState('');
  const [historyQuery, setHistoryQuery] = useState<MinorHistoryQuery>({ page: 1, page_size: 10 });
  const [historyTotal, setHistoryTotal] = useState(0);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await apiService.getMinorInspectionReview(scheduleFamily, mode === 'history' ? historyQuery : undefined);
      setVisits(response.data?.visits ?? []);
      setUnavailable(response.data?.unavailable_reason ?? null);
      setHistoryTotal(response.data?.total ?? 0);
    } catch (err) {
      console.error('[MinorInspectionReview] failed to load the review:', err);
      setError(getErrorMessage(err, 'Could not load inspection checksheets.'));
    } finally {
      setLoading(false);
    }
  }, [scheduleFamily, mode, historyQuery]);

  const searchHistory = () => {
    const visitId = Number(historyVisit.trim());
    setHistoryQuery({
      page: 1, page_size: 10,
      ...(historyLoco.trim() ? { loco_number: historyLoco.trim() } : {}),
      ...(Number.isInteger(visitId) && visitId > 0 ? { shed_visit_id: visitId } : {}),
    });
  };
  const historyPages = historyPageCount(historyTotal, historyQuery.page_size);

  useEffect(() => {
    load();
  }, [load]);

  const options = useMemo(() => minorFilterOptions(visits), [visits]);
  const shown = useMemo(() => filterVisits(visits, filters), [visits, filters]);
  const isAdmin = user?.role === 'Admin';

  const setFilter = (key: keyof MinorReviewFilters, value: string) =>
    setFilters((current) => ({ ...current, [key]: value }));

  const openReview = async (item: MinorChecksheetItem) => {
    if (!item.checksheet_id || reviewLoading) return;
    setReviewItem(item);
    setReviewDetail(null);
    setReviewLoading(true);
    setError(null);
    try {
      const response = await apiService.getChecksheet(item.checksheet_id);
      setReviewDetail(response.data);
    } catch (err) {
      setReviewItem(null);
      setError(getErrorMessage(err, 'Could not load checksheet for review.'));
    } finally {
      setReviewLoading(false);
    }
  };

  /** The scope version of the visit a checksheet belongs to (as rendered) - echoed on protected writes. */
  const scopeOf = (checksheetId: number | null): number | null => {
    for (const v of visits) {
      if (v.sections.some((s) => s.checksheets.some((c) => c.checksheet_id === checksheetId))) return v.scope_version ?? null;
    }
    return null;
  };

  /** A write refused because PPIO revised the scope: say so, and reload the current scope. */
  const handleWriteError = async (err: unknown, fallback: string) => {
    if (isScopeConflict(err)) {
      setReviewItem(null);
      setReviewDetail(null);
      setRejectPrompt(null);
      await load();
      setError(SCOPE_CONFLICT_MESSAGE);
      return;
    }
    setError(getErrorMessage(err, fallback));
  };

  const approve = async (item: MinorChecksheetItem) => {
    if (!item.checksheet_id) return;
    if (reviewDetail?.id !== item.checksheet_id || reviewLoading) return;
    setBusyChecksheet(item.checksheet_id);
    setError(null);
    try {
      await apiService.changeChecksheetStatus(item.checksheet_id, { status: 'APPROVED' }, scopeOf(item.checksheet_id));
      setReviewItem(null);
      setReviewDetail(null);
      await load();
    } catch (err) {
      console.error('[MinorInspectionReview] approve failed:', err);
      await handleWriteError(err, 'Could not approve this checksheet.');
    } finally {
      setBusyChecksheet(null);
    }
  };

  const reject = async () => {
    if (!rejectPrompt || !rejectReason.trim()) return;
    setBusyChecksheet(rejectPrompt.checksheetId);
    setError(null);
    try {
      await apiService.changeChecksheetStatus(rejectPrompt.checksheetId, {
        status: 'REJECTED',
        rejection_reason: rejectReason.trim(),
      }, scopeOf(rejectPrompt.checksheetId));
      setRejectPrompt(null);
      setRejectReason('');
      await load();
    } catch (err) {
      console.error('[MinorInspectionReview] reject failed:', err);
      await handleWriteError(err, 'Could not reject this checksheet.');
    } finally {
      setBusyChecksheet(null);
    }
  };

  const viewSignedDocument = async (visit: MinorVisitReview, section: MinorSectionReview, signoffId?: number) => {
    try {
      const response = await apiService.downloadSignedSectionDocument(visit.shed_visit_id, section.section_id, signoffId);
      const url = URL.createObjectURL(response.data as Blob);
      window.open(url, '_blank', 'noopener,noreferrer');
      // Revoked on the next tick: the new tab has already taken its own reference by then, and
      // holding the object URL forever would leak the PDF into memory for the session.
      setTimeout(() => URL.revokeObjectURL(url), 0);
    } catch (err) {
      console.error('[MinorInspectionReview] signed document download failed:', err);
      setError(getErrorMessage(err, 'Could not open the signed section inspection document.'));
    }
  };

  /** The section signature, expressed as a signing target for the shared emBridge dialog. */
  const signingTarget: SigningTarget<unknown> | null = useMemo(() => {
    if (!signTarget) return null;
    const { visit, section } = signTarget;
    return {
      label: `${visit.schedule_variant} Inspection — ${section.section_name} — ${visit.loco_number}`,
      telemetryChecksheetId: null,
      checkEligibility: async () => {
        // Readiness is re-evaluated server-side at prepare AND at complete; there is no separate
        // eligibility route for a section, and inventing a client-side check here would only
        // duplicate a rule the server owns.
      },
      prepare: async (declared) => {
        const prepared = (
          await apiService.prepareSectionSignature(visit.shed_visit_id, section.section_id, declared, visit.scope_version)
        ).data;
        // Fail closed HERE, before the token is touched: a prepare response with no pinned set
        // cannot be signed safely, and refusing now costs the Supervisor nothing but a reload.
        return { ...prepared, checksheet_ids: requirePinnedChecksheetIds(prepared.checksheet_ids) };
      },
      complete: async (payload) =>
        (
          await apiService.completeSectionSignature(visit.shed_visit_id, section.section_id, {
            ...payload,
            // Echoed back exactly as prepare returned them - the server refuses the signature
            // unless they are still precisely this section's checksheets. Re-asserted rather than
            // defaulted: the shared dialog types this optional (the per-checksheet flow has no
            // such set), and a `?? []` here would hand the server the empty set that used to make
            // it skip the comparison altogether.
            checksheet_ids: requirePinnedChecksheetIds(payload.checksheet_ids),
          }, visit.scope_version)
        ).data,
    };
  }, [signTarget]);

  if (loading) {
    return (
      <Stack alignItems="center" sx={{ py: 6 }}>
        <CircularProgress />
      </Stack>
    );
  }

  return (
    <Stack spacing={2}>
      {error && <Alert severity="error" onClose={() => setError(null)}>{error}</Alert>}
      {unavailable && <Alert severity="warning">{unavailable}</Alert>}

      <Paper variant="outlined" sx={{ p: 2 }}>
        <Stack direction={{ xs: 'column', md: 'row' }} spacing={2} alignItems={{ md: 'center' }}>
          <ToggleButtonGroup
            size="small"
            exclusive
            value={mode}
            onChange={(_event, next) => { if (next) setMode(next); }}
            aria-label="Visits shown"
          >
            <ToggleButton value="active">In shed</ToggleButton>
            <ToggleButton value="history">Shed-out history</ToggleButton>
          </ToggleButtonGroup>
          {mode === 'history' && (
            <>
              <TextField size="small" label="Search locomotive" value={historyLoco}
                onChange={(event) => setHistoryLoco(event.target.value)}
                onKeyDown={(event) => { if (event.key === 'Enter') searchHistory(); }} sx={{ minWidth: 160 }} />
              <TextField size="small" label="Shed visit ID" value={historyVisit}
                onChange={(event) => setHistoryVisit(event.target.value.replace(/[^0-9]/g, ''))}
                onKeyDown={(event) => { if (event.key === 'Enter') searchHistory(); }} sx={{ minWidth: 130 }} />
              <Button variant="outlined" onClick={searchHistory}>Search</Button>
              <Button disabled={historyQuery.page <= 1}
                onClick={() => setHistoryQuery((q) => ({ ...q, page: q.page - 1 }))}>Previous</Button>
              <Typography variant="body2" aria-live="polite">
                Page {historyQuery.page} of {historyPages} ({historyTotal} shed-out visits)
              </Typography>
              <Button disabled={historyQuery.page >= historyPages}
                onClick={() => setHistoryQuery((q) => ({ ...q, page: q.page + 1 }))}>Next</Button>
            </>
          )}
        </Stack>
        {mode === 'history' && (
          <Alert severity="info" sx={{ mt: 2 }}>
            Shed-out visits are read-only here: checksheets and signed section documents can be viewed and
            downloaded. A checksheet submitted before Shed Out can still be approved, and its section signed, by
            the section&apos;s Supervisor; nothing can be rejected, edited or reopened.
          </Alert>
        )}
      </Paper>

      <Paper variant="outlined" sx={{ p: 2 }}>
        <Stack direction={{ xs: 'column', md: 'row' }} spacing={2} alignItems={{ md: 'center' }}>
          <TextField
            size="small"
            label="Locomotive"
            value={filters.locoNumber}
            onChange={(event) => setFilter('locoNumber', event.target.value)}
            sx={{ minWidth: 160 }}
          />
          <FormControl size="small" sx={{ minWidth: 140 }}>
            <InputLabel id="minor-schedule-filter">Schedule</InputLabel>
            <Select
              labelId="minor-schedule-filter"
              label="Schedule"
              value={filters.scheduleVariant}
              onChange={(event) => setFilter('scheduleVariant', event.target.value)}
            >
              <MenuItem value="">All schedules</MenuItem>
              {options.scheduleVariants.map((variant) => (
                <MenuItem key={variant} value={variant}>{variant}</MenuItem>
              ))}
            </Select>
          </FormControl>
          {isAdmin && (
            <FormControl size="small" sx={{ minWidth: 160 }}>
              <InputLabel id="minor-section-filter">Section</InputLabel>
              <Select
                labelId="minor-section-filter"
                label="Section"
                value={filters.sectionId}
                onChange={(event) => setFilter('sectionId', event.target.value)}
              >
                <MenuItem value="">All sections</MenuItem>
                {options.sections.map((section) => (
                  <MenuItem key={section.value} value={section.value}>{section.label}</MenuItem>
                ))}
              </Select>
            </FormControl>
          )}
          <FormControl size="small" sx={{ minWidth: 150 }}>
            <InputLabel id="minor-state-filter">Status</InputLabel>
            <Select
              labelId="minor-state-filter"
              label="Status"
              value={filters.sectionState}
              onChange={(event) => setFilter('sectionState', event.target.value)}
            >
              <MenuItem value="">Any status</MenuItem>
              <MenuItem value="PENDING">Pending</MenuItem>
              <MenuItem value="READY">Ready to sign</MenuItem>
              <MenuItem value="SIGNED">Signed</MenuItem>
              <MenuItem value="UNAVAILABLE">Unavailable</MenuItem>
            </Select>
          </FormControl>
          {options.technologies.length > 1 && (
            <FormControl size="small" sx={{ minWidth: 150 }}>
              <InputLabel id="minor-technology-filter">Technology</InputLabel>
              <Select
                labelId="minor-technology-filter"
                label="Technology"
                value={filters.technology}
                onChange={(event) => setFilter('technology', event.target.value)}
              >
                <MenuItem value="">All technologies</MenuItem>
                {options.technologies.map((technology) => (
                  <MenuItem key={technology} value={technology}>{technology}</MenuItem>
                ))}
              </Select>
            </FormControl>
          )}
          <Box sx={{ flexGrow: 1 }} />
          <Button size="small" onClick={() => setFilters(EMPTY_MINOR_FILTERS)}>Clear</Button>
        </Stack>
      </Paper>

      {/* "No work" is a CLAIM, and it must only be made when the request actually succeeded and
          genuinely returned nothing. See utils/minorReview.showsEmptyState: the old condition was
          also true after a failed request, so an error displayed as "nothing to review". */}
      {showsEmptyState({ loading, error, unavailable, shownCount: shown.length }) && (
        <EmptyState
          title={`No ${inspectionLabel} work`}
          message="No locomotive is currently in shed for this schedule that you can review."
        />
      )}

      {/* A failed load says so instead, and is not dismissible into silence: the alert above can
          be closed, so without this the page would fall back to claiming there is no work. */}
      {!loading && error && shown.length === 0 && (
        <EmptyState
          title={`${inspectionLabel} work could not be loaded`}
          message="This is not the same as having nothing to review - the request failed, so what is outstanding is unknown. Use Retry; if it keeps failing, note the error above and contact support."
        />
      )}

      {shown.map((visit) => {
        const key = visitKey(visit);
        const expanded = Boolean(openVisits[key]);
        const sections = visit.sections;
        const withSectionCards = showsSectionCards(user?.role, sections);
        const ownSection = supervisorSection(visit);

        return (
          <Paper key={key} variant="outlined" sx={{ overflow: 'hidden' }}>
            <Box
              component="button"
              type="button"
              aria-expanded={expanded}
              onClick={() => setOpenVisits((current) => ({ ...current, [key]: !current[key] }))}
              sx={{
                width: '100%',
                display: 'flex',
                alignItems: 'center',
                gap: 1.5,
                px: 2,
                py: 1.5,
                border: 0,
                cursor: 'pointer',
                textAlign: 'left',
                bgcolor: 'transparent',
                // THE CONTRAST FIX. MUI's CssBaseline sets `color` on `body` ONLY - it has no
                // `button` rule at all (verified in @mui/material/CssBaseline/CssBaseline.js), and
                // a native <button>'s UA default `color: buttontext` does not inherit from body.
                // So every Typography in here that set no colour of its own rendered in the
                // browser's button colour - near-black on the #0D1526 navy card, measured at
                // 1.15:1 against a 4.5:1 AA floor. In light mode that same default looked correct,
                // which is why it only showed up in dark mode. One declaration fixes the heading,
                // the schedule line and the chevron together: 1.15:1 -> 15.54:1 (AAA).
                color: 'text.primary',
                '&:hover': { bgcolor: alpha(theme.palette.primary.main, 0.05) },
              }}
            >
              {/* Level 5: visible against the card, deliberately quieter than the heading.
                  text.secondary measures 7.20:1 on the dark card and 7.24:1 on white. */}
              <ExpandMoreRoundedIcon
                sx={{
                  color: 'text.secondary',
                  transform: expanded ? 'rotate(0deg)' : 'rotate(-90deg)',
                  transition: '120ms',
                }}
              />
              <Stack sx={{ flexGrow: 1 }}>
                {/* Levels 1 and 2 on one line. The locomotive number is the strongest thing on
                    the card; the type and schedule stay at the SAME colour and step down by
                    weight instead of by dimming - a lighter weight keeps 15.54:1, whereas a
                    muted token would have cost contrast to buy hierarchy. */}
                <Typography variant="subtitle1" color="text.primary" fontWeight={700}>
                  {visit.loco_number}
                  {visit.locomotive_type || visit.schedule_variant ? (
                    <Box component="span" sx={{ fontWeight: 500 }}>
                      {visit.locomotive_type ? ` — ${visit.locomotive_type}` : ''}
                      {visit.schedule_variant ? ` — ${visit.schedule_variant}` : ''}
                    </Box>
                  ) : null}
                </Typography>
                <Typography variant="caption" color="text.secondary">
                  {inspectionLabel} · {approvalSummary(visit)}
                  {isAdmin ? ` · ${signedSummary(visit)}` : ''}
                  {visit.arrival_at ? ` · Arrived ${formatIST(visit.arrival_at)}` : ''}
                </Typography>
                {/* Section progress on the locomotive header, Booking-Pool style: the Supervisor
                    can see how far their own section has got without expanding anything. Counts
                    come from the API, never re-tallied here - see sectionProgressLabel. */}
                {ownSection && (
                  <Typography variant="caption" sx={{ fontWeight: 600 }}>
                    {/* Level 3: the section NAME is text.primary, so it reads as a heading rather
                        than as metadata. Its progress figures stay at text.secondary, which is
                        what puts a visible step between level 3 and level 4 - previously both
                        were text.secondary and the two levels were indistinguishable. */}
                    <Box component="span" sx={{ color: 'text.primary' }}>
                      {ownSection.section_name}
                    </Box>
                    <Box component="span" sx={{ color: 'text.secondary', fontWeight: 500 }}>
                      {' · '}
                      {sectionProgressLabel(ownSection)}
                    </Box>
                  </Typography>
                )}
              </Stack>

              {/* A Supervisor's Sign action lives on the locomotive card, because for them the
                  locomotive IS their section's unit of work - they never open a section card. */}
              {!withSectionCards && ownSection && canSign(ownSection) && (
                <Button
                  size="small"
                  variant="contained"
                  startIcon={<DrawRoundedIcon />}
                  onClick={(event) => {
                    event.stopPropagation();
                    setSignTarget({ visit, section: ownSection });
                  }}
                >
                  Sign Section Inspection
                </Button>
              )}
              {!withSectionCards && ownSection?.signoff_status === 'SIGNED' && (
                <Stack direction="row" spacing={1} alignItems="center">
                  <Chip size="small" color="success" label="SIGNED" />
                  <Button
                    size="small"
                    startIcon={<PictureAsPdfRoundedIcon />}
                    onClick={(event) => {
                      event.stopPropagation();
                      viewSignedDocument(visit, ownSection);
                    }}
                  >
                    View Signed Inspection
                  </Button>
                </Stack>
              )}
            </Box>

            <Collapse in={expanded} unmountOnExit>
              <Box sx={{ px: 2, pb: 2 }}>
                {withSectionCards
                  ? sections.map((section) => (
                      <SectionCard
                        key={sectionKey(visit, section)}
                        visit={visit}
                        section={section}
                        expanded={Boolean(openSections[sectionKey(visit, section)])}
                        onToggle={() =>
                          setOpenSections((current) => ({
                            ...current,
                            [sectionKey(visit, section)]: !current[sectionKey(visit, section)],
                          }))
                        }
                        onApprove={openReview}
                        onReject={(item) => {
                          setRejectReason('');
                          setRejectPrompt({
                            checksheetId: item.checksheet_id as number,
                            equipmentName: item.equipment_name,
                          });
                        }}
                        onSign={() => setSignTarget({ visit, section })}
                        onViewSigned={(signoffId?: number) => viewSignedDocument(visit, section, signoffId)}
                        busyChecksheet={busyChecksheet}
                      />
                    ))
                  : ownSection && (
                      <SectionSubheader section={ownSection}>
                      <ScopeNotices section={ownSection} onViewHistorical={(id) => viewSignedDocument(visit, ownSection, id)} />
                      <ChecksheetList
                        section={ownSection}
                        onApprove={openReview}
                        onReject={(item) => {
                          setRejectReason('');
                          setRejectPrompt({
                            checksheetId: item.checksheet_id as number,
                            equipmentName: item.equipment_name,
                          });
                        }}
                        busyChecksheet={busyChecksheet}
                      />
                      </SectionSubheader>
                    )}
              </Box>
            </Collapse>
          </Paper>
        );
      })}

      <ChecksheetReviewDialog
        open={reviewItem !== null}
        checksheet={reviewDetail}
        loading={reviewLoading}
        actionInProgress={busyChecksheet !== null}
        onClose={() => {
          if (reviewLoading || busyChecksheet !== null) return;
          setReviewItem(null);
          setReviewDetail(null);
        }}
        onApproveV2={() => { if (reviewItem) void approve(reviewItem); }}
        onReject={reviewItem?.approve_only ? undefined : () => {
          if (!reviewItem?.checksheet_id) return;
          setRejectReason('');
          setRejectPrompt({ checksheetId: reviewItem.checksheet_id, equipmentName: reviewItem.equipment_name });
          setReviewItem(null);
          setReviewDetail(null);
        }}
      />

      {rejectPrompt && (
        <Paper variant="outlined" sx={{ p: 2, borderColor: theme.palette.error.main }}>
          <Stack spacing={1.5}>
            <Typography variant="subtitle2">Reject {rejectPrompt.equipmentName}</Typography>
            <TextField
              size="small"
              label="Reason for rejection"
              required
              multiline
              minRows={2}
              value={rejectReason}
              onChange={(event) => setRejectReason(event.target.value)}
            />
            <Stack direction="row" spacing={1} justifyContent="flex-end">
              <Button size="small" onClick={() => setRejectPrompt(null)}>Cancel</Button>
              <Button
                size="small"
                color="error"
                variant="contained"
                disabled={!rejectReason.trim() || busyChecksheet !== null}
                onClick={reject}
              >
                Reject
              </Button>
            </Stack>
          </Stack>
        </Paper>
      )}

      <DigitalSignatureDialogV2
        open={Boolean(signingTarget)}
        checksheet={null}
        target={signingTarget}
        onClose={() => setSignTarget(null)}
        onSigned={() => {
          setSignTarget(null);
          load();
        }}
      />
    </Stack>
  );
}

function SectionCard({
  visit,
  section,
  expanded,
  onToggle,
  onApprove,
  onReject,
  onSign,
  onViewSigned,
  busyChecksheet,
}: {
  visit: MinorVisitReview;
  section: MinorSectionReview;
  expanded: boolean;
  onToggle: () => void;
  onApprove: (item: MinorChecksheetItem) => void;
  onReject: (item: MinorChecksheetItem) => void;
  onSign: () => void;
  onViewSigned: (signoffId?: number) => void;
  busyChecksheet: number | null;
}) {
  const theme = useTheme();
  const badge = sectionBadge(section);
  void visit;
  const badgeColor = badge === 'SIGNED' ? 'success' : badge === 'READY' ? 'primary' : badge === 'UNAVAILABLE' ? 'warning' : 'default';

  return (
    <Paper variant="outlined" sx={{ mt: 1.5, overflow: 'hidden' }}>
      <Box
        component="button"
        type="button"
        aria-expanded={expanded}
        onClick={onToggle}
        sx={{
          width: '100%',
          display: 'flex',
          alignItems: 'center',
          gap: 1.5,
          px: 2,
          py: 1.25,
          border: 0,
          cursor: 'pointer',
          textAlign: 'left',
          bgcolor: 'transparent',
          // Same fix as the locomotive header above - a native <button> does not inherit the
          // body colour, so without this the section heading rendered at the UA button colour.
          color: 'text.primary',
          '&:hover': { bgcolor: alpha(theme.palette.primary.main, 0.04) },
        }}
      >
        <ExpandMoreRoundedIcon
          fontSize="small"
          sx={{
            color: 'text.secondary',
            transform: expanded ? 'rotate(0deg)' : 'rotate(-90deg)',
            transition: '120ms',
          }}
        />
        <Stack sx={{ flexGrow: 1 }}>
          <Typography variant="subtitle2" color="text.primary" fontWeight={700}>
            {section.section_name}
          </Typography>
          <Typography variant="caption" color="text.secondary">
            {section.total_required} checksheet{section.total_required === 1 ? '' : 's'} ·{' '}
            {section.approved_count} approved
            {section.rejected_count > 0 ? ` · ${section.rejected_count} rejected` : ''}
          </Typography>
        </Stack>
        <Chip size="small" color={badgeColor as 'success' | 'primary' | 'warning' | 'default'} label={badge} />
        {canSign(section) && (
          <Button
            size="small"
            variant="contained"
            startIcon={<DrawRoundedIcon />}
            onClick={(event) => {
              event.stopPropagation();
              onSign();
            }}
          >
            Sign Section Inspection
          </Button>
        )}
        {section.signoff_status === 'SIGNED' && (
          <Button
            size="small"
            startIcon={<PictureAsPdfRoundedIcon />}
            onClick={(event) => {
              event.stopPropagation();
              onViewSigned();
            }}
          >
            {section.signoff_carried_forward ? 'View Signed Inspection (carried forward)' : 'View Signed Inspection'}
          </Button>
        )}
      </Box>

      <ScopeNotices section={section} onViewHistorical={(id) => onViewSigned(id)} />
      <Collapse in={expanded} unmountOnExit>
        <Box sx={{ px: 2, pb: 2 }}>
          <ChecksheetList
            section={section}
            onApprove={onApprove}
            onReject={onReject}
            busyChecksheet={busyChecksheet}
          />
        </Box>
      </Collapse>
    </Paper>
  );
}

/** The SECTION level for a Supervisor: a named band with the API's own counts, then the cards.
 *
 * A Supervisor sees exactly one section, so this is not a collapsible card - collapsing the only
 * thing on the page would be a click that reveals nothing, which is why the level used to be
 * omitted entirely. But omitting it also removed the section's name and its required/submitted/
 * approved/not-started breakdown, which is precisely what a Supervisor needs in order to judge
 * how close the section is to being signable. So the level stays, as a subheader.
 *
 * Styled from theme tokens only (divider, text.secondary, primary at low alpha), so it reads
 * correctly in both light and dark mode. Deliberately quieter than the locomotive header above it
 * and than the equipment cards below it - three distinct weights, same idea as the Operations
 * Dashboard Booking Pool's locomotive/source/equipment hierarchy, but built from BL components.
 */
function SectionSubheader({
  section,
  children,
}: {
  section: MinorSectionReview;
  children: ReactNode;
}) {
  const theme = useTheme();
  return (
    <Box sx={{ mt: 1 }}>
      <Box
        sx={{
          display: 'flex',
          flexWrap: 'wrap',
          alignItems: 'baseline',
          gap: 1.5,
          px: 1.5,
          py: 1,
          borderLeft: `2px solid ${theme.palette.divider}`,
          bgcolor: alpha(theme.palette.primary.main, theme.palette.mode === 'dark' ? 0.07 : 0.04),
          borderRadius: 1,
        }}
      >
        {/* Level 3 again, inside the expanded body: explicit rather than inherited. It sits on
            a primary-tinted band, so leaving the colour to inheritance would make it depend on
            whichever container happened to wrap it. */}
        <Typography
          variant="caption"
          color="text.primary"
          sx={{ fontWeight: 700, letterSpacing: '0.06em', textTransform: 'uppercase' }}
        >
          {section.section_name}
        </Typography>
        {sectionCountBreakdown(section).map((entry) => (
          <Typography key={entry.label} variant="caption" color="text.secondary">
            <Box component="span" sx={{ fontWeight: 700 }}>{entry.value}</Box> {entry.label}
          </Typography>
        ))}
      </Box>
      <Box sx={{ pl: 1 }}>{children}</Box>
    </Box>
  );
}

function ChecksheetList({
  section,
  onApprove,
  onReject,
  busyChecksheet,
}: {
  section: MinorSectionReview;
  onApprove: (item: MinorChecksheetItem) => void;
  onReject: (item: MinorChecksheetItem) => void;
  busyChecksheet: number | null;
}) {
  const { user } = useAuth();
  const items = orderedChecksheets(section);

  return (
    <Stack spacing={1} sx={{ mt: 1 }}>
      {section.reason_text && section.readiness !== 'READY' && section.signoff_status !== 'SIGNED' && (
        <Typography variant="caption" color="text.secondary">{section.reason_text}</Typography>
      )}
      {section.signoff_status === 'SIGNED' && section.signed_at && (
        <Typography variant="caption" color="text.secondary">
          Signed by {section.signed_by_name} on {formatIST(section.signed_at)} — these checksheets
          are part of the signed document and can no longer be changed.
        </Typography>
      )}

      {items.map((item) => (
        <Stack
          key={item.requirement_id ?? `${item.template_id}:${item.minor_inspection_equipment_id ?? 'none'}`}
          direction="row"
          spacing={1}
          alignItems="center"
          sx={{ py: 0.75, borderBottom: '1px solid', borderColor: 'divider' }}
        >
          <Stack sx={{ flexGrow: 1 }}>
            <Typography variant="body2">
              {item.equipment_name}
              {item.carried_forward && (
                <Chip size="small" variant="outlined" sx={{ ml: 1 }} data-testid="carried-chip"
                  label={`Carried forward (recorded under ${item.recorded_schedule_variant ?? 'previous schedule'})`} />
              )}
            </Typography>
            {item.status === 'REJECTED' && item.rejection_reason && (
              <Typography variant="caption" color="error">{item.rejection_reason}</Typography>
            )}
            {item.technician_name && (
              <Typography variant="caption" color="text.secondary">{item.technician_name}</Typography>
            )}
          </Stack>

          <Chip
            size="small"
            label={item.status ?? 'NOT STARTED'}
            color={
              item.status === 'APPROVED' ? 'success'
                : item.status === 'REJECTED' ? 'error'
                  : item.status === 'SUBMITTED' || item.status === 'UNDER_REVIEW' ? 'info'
                    : 'default'
            }
          />

          {/* No DSC action at equipment level: a Minor Inspection checksheet is never signed on
              its own, and offering one here would be offering something that cannot happen. */}
          {!isPlanningUser(user) && canReview(item) && (
            <>
              <Button
                size="small"
                startIcon={<CheckCircleRoundedIcon />}
                disabled={busyChecksheet !== null}
                onClick={() => onApprove(item)}
              >
                Review
              </Button>
              {!item.approve_only && (
                <Button
                  size="small"
                  color="error"
                  startIcon={<CancelRoundedIcon />}
                  disabled={busyChecksheet !== null}
                  onClick={() => onReject(item)}
                >
                  Reject
                </Button>
              )}
            </>
          )}
        </Stack>
      ))}
    </Stack>
  );
}


/**
 * PPIO Phase 2D: what a schedule revision means for this section. A historical signature is shown exactly as
 * it was made - signer, time and the scope it attested - and is never presented as covering work recorded
 * after it or under a later scope.
 */
export function ScopeNotices({
  section,
  onViewHistorical,
}: {
  section: MinorSectionReview;
  onViewHistorical: (signoffId: number) => void;
}) {
  const history = section.historical_signoffs ?? [];
  if (!section.resign_required && !section.signoff_carried_forward && !section.signoff_scope_mismatch && history.length === 0) {
    return null;
  }
  return (
    <Stack spacing={0.75} sx={{ px: 2, pb: 1 }} data-testid="scope-notices">
      {section.resign_required && (
        <Alert severity="warning" data-testid="resign-required">
          This section must be signed again: PPIO revised the locomotive&apos;s schedule and its earlier sign-off no longer
          covers the current maintenance scope.
        </Alert>
      )}
      {section.signoff_carried_forward && (
        <Alert severity="info" data-testid="signoff-carried">
          The current sign-off was made for scope v{section.signoff_scope_version} and is carried forward because this
          section&apos;s requirements did not change in the revision.
        </Alert>
      )}
      {section.signoff_scope_mismatch && (
        <Alert severity="error" data-testid="signoff-mismatch">{section.reason_text}</Alert>
      )}
      {history.map((h) => (
        <Typography key={h.signoff_id} variant="caption" color="text.secondary" data-testid="historical-signoff">
          Historical sign-off (scope v{h.scope_version}{h.schedule_variant ? `, ${h.schedule_variant}` : ''}): signed by{' '}
          {h.signed_by_name ?? 'unknown'}{h.signed_by_employee_id ? ` (${h.signed_by_employee_id})` : ''}
          {h.signed_at ? ` on ${formatIST(h.signed_at)}` : ''} over {h.checksheet_count} checksheet
          {h.checksheet_count === 1 ? '' : 's'}. It covers only that scope as it stood when signed
          {h.superseded_at ? `; superseded ${formatIST(h.superseded_at)}` : ''}.
          {h.signed_document_available && (
            <Button size="small" startIcon={<PictureAsPdfRoundedIcon />} onClick={() => onViewHistorical(h.signoff_id)}>
              Original signed document
            </Button>
          )}
        </Typography>
      ))}
    </Stack>
  );
}
