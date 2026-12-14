import PictureAsPdfRoundedIcon from '@mui/icons-material/PictureAsPdfRounded';
import { useCallback, useEffect, useMemo, useState, type KeyboardEvent, type MouseEvent } from 'react';
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Collapse,
  Dialog,
  DialogActions,
  DialogContent,
  DialogContentText,
  DialogTitle,
  Divider,
  FormControl,
  FormControlLabel,
  IconButton,
  InputLabel,
  MenuItem,
  Paper,
  Select,
  SelectChangeEvent,
  Snackbar,
  Stack,
  Switch,
  TextField,
  Tooltip,
  Typography,
  alpha,
  useMediaQuery,
  useTheme
} from '@mui/material';
import ExpandLessRoundedIcon from '@mui/icons-material/ExpandLessRounded';
import ExpandMoreRoundedIcon from '@mui/icons-material/ExpandMoreRounded';
import TrainRoundedIcon from '@mui/icons-material/TrainRounded';
import RefreshRoundedIcon from '@mui/icons-material/RefreshRounded';
import PendingActionsRoundedIcon from '@mui/icons-material/PendingActionsRounded';

import { apiService } from '../services/apiService';
import { useAuth } from '../contexts/AuthContext';
import CountdownConfirmDialog from '../components/common/CountdownConfirmDialog';
import { ApiShapeError, expectObjectWithArray, getErrorMessage } from '../utils/apiError';
import {
  requirementTemplateSubLabel,
  requirementWorkLabel,
  scheduleBadgeLabel,
  visitStatusLabel,
  workflowStageLabel
} from '../utils/pendingDisplay';
import { formatIST } from '../utils/formatDate';
import {
  amcRequirementBadge,
  amcToggleLabel,
  canToggleAmc as viewerCanToggleAmc,
  isUnderAmc,
  shouldShowAmcToggle
} from '../utils/amcToggle';
import { ALL_SCHEDULE_VARIANTS } from '../utils/schedule';
import { cyberColors } from '../theme/palette';
import EmptyState from '../components/common/EmptyState';
import ErrorState from '../components/common/ErrorState';
import type {
  EquipmentItem,
  PendingRequirementFilters,
  PendingRequirementItem,
  PendingRequirementsResponse,
  PendingVisitGroup,
  SectionItem
} from '../types';

const ALL = 'ALL';

/** Every state this operational panel can show - the backend resolves them. */
const DISPLAY_STATUSES = [
  'Pending',
  'Draft',
  'Needs Correction',
  'Skipped',
  'Awaiting Inspection',
  'Not Required (Legacy Start)'
] as const;

const STATUS_COLORS: Record<string, string> = {
  Pending: cyberColors.electricBlueLight,
  Draft: cyberColors.amber,
  'Needs Correction': cyberColors.redLight,
  Skipped: cyberColors.textSecondaryDark,
  'Awaiting Inspection': cyberColors.textSecondaryDark,
  'Not Required (Legacy Start)': cyberColors.textSecondaryDark
};

/** Statuses that are listed but are not outstanding work right now. */
const NOT_OUTSTANDING = new Set(['Skipped', 'Awaiting Inspection', 'Not Required (Legacy Start)']);

/** Test Before / Test After are never configurable (the backend refuses it too); older responses
 *  without the flag are recognised by their stage. */
const isConfigurable = (item: PendingRequirementItem) =>
  item.configurable ??
  !(item.workflow_stage_type === 'TEST_BEFORE' || item.workflow_stage_type === 'TEST_AFTER');

/** Keeps a click on a nested control from also toggling the locomotive card it sits in. */
const stopToggle = (event: MouseEvent | KeyboardEvent) => event.stopPropagation();

interface PendingAction {
  item: PendingRequirementItem;
  group: PendingVisitGroup;
  kind: 'DEACTIVATE' | 'OPTIONAL' | 'UNDER_AMC';
}

export default function PendingChecksheetsPage() {
  const theme = useTheme();
  const { user } = useAuth();
  const prefersReducedMotion = useMediaQuery('(prefers-reduced-motion: reduce)');
  // UI visibility only - every configuration action is authorised again server-side.
  const isAdmin = user?.role === 'Admin';
  // Admin, or a Supervisor of the SHIFT section by section CODE (never the display name) - the same
  // rule BL-DCMS (require_test_before_skip) and Operations Dashboard enforce server-side.
  const canSkipTestBefore = user?.capabilities?.can_skip_test_before ??
    (isAdmin || (user?.role === 'Supervisor' && (user.section_code || '').trim().toUpperCase() === 'SHIFT'));
  // Under AMC is the ONE override a Supervisor may set, and only within their own section - which
  // Operations Dashboard enforces against the requirement's section snapshot. Mark Optional and
  // Deactivate remain Admin-only (isAdmin above), deliberately.
  //
  // The decision lives in utils/amcToggle so it can be tested: this Dashboard has no
  // component-rendering harness, and the first version of this feature shipped a toggle that never
  // appeared, with nothing able to catch it.
  const amcViewer = { role: user?.role, sectionId: user?.section_id };
  const canToggleAmc = viewerCanToggleAmc(amcViewer);

  const [data, setData] = useState<PendingRequirementsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyRequirementId, setBusyRequirementId] = useState<number | null>(null);
  const [confirm, setConfirm] = useState<PendingAction | null>(null);
  const [skipTarget, setSkipTarget] = useState<PendingVisitGroup | null>(null);
  const [skipReason, setSkipReason] = useState('');
  const [skipBusy, setSkipBusy] = useState(false);
  const [packageTarget, setPackageTarget] = useState<PendingVisitGroup | null>(null);
  const [packageBusy, setPackageBusy] = useState(false);
  const [snackbar, setSnackbar] = useState<{ open: boolean; message: string; severity: 'success' | 'error' }>({
    open: false,
    message: '',
    severity: 'success'
  });

  // ---- filters: all supported server-side, so the backend stays authoritative --------------
  const [locoNumber, setLocoNumber] = useState('');
  const [scheduleVariant, setScheduleVariant] = useState<string>(ALL);
  const [sectionId, setSectionId] = useState<number | ''>('');
  const [equipmentId, setEquipmentId] = useState<number | ''>('');
  const [displayStatus, setDisplayStatus] = useState<string>(ALL);
  const [technology, setTechnology] = useState<string>(ALL);
  const [includeDeactivated, setIncludeDeactivated] = useState(false);

  const [sections, setSections] = useState<SectionItem[]>([]);
  const [equipment, setEquipment] = useState<EquipmentItem[]>([]);
  // Explicit per-visit overrides only; absent means collapsed (see renderGroup), so a
  // freshly-loaded panel is sensible without the user having touched anything.
  const [collapsed, setCollapsed] = useState<Record<number, boolean>>({});
  // Section-level expansion inside an expanded locomotive. Keyed by "<visitId>::<sectionName>"
  // so it is tied to identity rather than list position - re-ordering or re-filtering the
  // groups cannot transfer one section's open state to another. ABSENT MEANS COLLAPSED: a
  // locomotive can carry ~100 requirements across a dozen sections, and expanding it used to
  // render every one of them at once.
  const [openSections, setOpenSections] = useState<Record<string, boolean>>({});
  const toggleSection = (key: string) =>
    setOpenSections((prev) => ({ ...prev, [key]: !prev[key] }));

  const filtersActive =
    locoNumber !== '' ||
    scheduleVariant !== ALL ||
    sectionId !== '' ||
    equipmentId !== '' ||
    displayStatus !== ALL ||
    technology !== ALL;

  const filters = useMemo<PendingRequirementFilters>(() => {
    const params: PendingRequirementFilters = {};
    if (locoNumber.trim()) params.loco_number = locoNumber.trim();
    if (scheduleVariant !== ALL) params.schedule_variant = scheduleVariant;
    if (sectionId !== '') params.section_id = sectionId as number;
    if (equipmentId !== '') params.equipment_id = equipmentId as number;
    if (displayStatus !== ALL) params.display_status = displayStatus;
    if (technology !== ALL) params.technology = technology;
    if (includeDeactivated) params.include_deactivated = true;
    return params;
  }, [locoNumber, scheduleVariant, sectionId, equipmentId, displayStatus, technology, includeDeactivated]);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await apiService.getPendingChecksheetRequirements(filters);
      // The endpoint returns a WRAPPER, not a bare list. Validating the shape here is what stops
      // a misrouted request (SPA index.html served at HTTP 200) reaching the renderer and
      // throwing "groups.map is not a function" as a white screen.
      const payload = expectObjectWithArray<PendingRequirementsResponse, 'groups'>(
        response.data,
        'groups',
        'GET /admin/pending-checksheet-requirements/'
      );
      setData(payload);
    } catch (err) {
      // Deliberately clears the data: a network/shape failure must never leave stale rows on
      // screen, and must never be rendered as an empty state ("nothing pending").
      setData(null);
      setError(
        err instanceof ApiShapeError
          ? err.message
          : getErrorMessage(err, 'Unable to load pending checksheets from the backend.')
      );
    } finally {
      setLoading(false);
    }
  }, [filters]);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    let mounted = true;
    (async () => {
      try {
        const [secs, eqs] = await Promise.all([apiService.getSections(), apiService.getEquipment()]);
        if (!mounted) return;
        setSections(Array.isArray(secs.data) ? secs.data : []);
        setEquipment(Array.isArray(eqs.data) ? eqs.data : []);
      } catch {
        // Picker lookups are a convenience; the panel itself still loads without them.
      }
    })();
    return () => {
      mounted = false;
    };
  }, []);

  const technologyOptions = useMemo(
    () =>
      Array.from(
        new Set((data?.groups ?? []).map((g) => g.technology).filter((t): t is string => Boolean(t)))
      ).sort(),
    [data]
  );

  const groups = data?.groups ?? [];
  const visibleGroups = useMemo(
    // A visit with no rows left after filtering carries no operational information, so it is not
    // rendered as an empty card - EXCEPT when its package was never generated, which is itself
    // something the Admin must see and act on, or when a stage is unconfigured (never "done").
    () =>
      groups.filter(
        (g) =>
          g.requirements.length > 0 ||
          !g.work_package_generated ||
          (g.unconfigured_stages?.length ?? 0) > 0 ||
          (g.partially_configured_stages?.length ?? 0) > 0
      ),
    [groups]
  );

  const totalPending = useMemo(
    () =>
      groups.reduce(
        (sum, g) =>
          sum + g.counts.pending,
        0
      ),
    [groups]
  );

  const resetFilters = () => {
    setLocoNumber('');
    setScheduleVariant(ALL);
    setSectionId('');
    setEquipmentId('');
    setDisplayStatus(ALL);
    setTechnology(ALL);
  };

  const runAction = async (item: PendingRequirementItem, action: () => Promise<unknown>, message: string) => {
    setBusyRequirementId(item.requirement_id);
    try {
      await action();
      setSnackbar({ open: true, message, severity: 'success' });
      // Refetch rather than patching local state: Deactivate removes the row from the default
      // view entirely, and the visit counts change too - the server's answer is authoritative.
      await load();
    } catch (err) {
      setSnackbar({
        open: true,
        message: getErrorMessage(err, 'Unable to update this requirement.'),
        severity: 'error'
      });
    } finally {
      setBusyRequirementId(null);
    }
  };

  const [optionalRemark, setOptionalRemark] = useState('');

  const [summaryBusy, setSummaryBusy] = useState(false);
  const downloadSummary = async () => {
    setSummaryBusy(true);
    try {
      const { data: pdf } = await apiService.downloadPendingSummary();
      const url = URL.createObjectURL(pdf);
      const link = document.createElement('a');
      link.href = url;
      link.download = 'pending-checksheet-summary.pdf';
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      setSnackbar({ open: true, severity: 'error', message: 'Unable to generate the summary PDF. Please refresh and try again.' });
    } finally {
      setSummaryBusy(false);
    }
  };

  const toggleRequired = (item: PendingRequirementItem, remark?: string) =>
    runAction(
      item,
      () => apiService.setRequirementRequired(item.requirement_id, !item.is_required, remark),
      item.is_required ? 'Marked optional for this shed visit.' : 'Marked required for this shed visit.'
    );

  const toggleActive = (item: PendingRequirementItem) =>
    runAction(
      item,
      () => apiService.setRequirementActive(item.requirement_id, !item.is_active),
      item.is_active ? 'Deactivated for this shed visit.' : 'Reactivated for this shed visit.'
    );

  const toggleUnderAmc = (item: PendingRequirementItem, next: boolean) =>
    runAction(
      item,
      () => apiService.setRequirementUnderAmc(item.requirement_id, next),
      next
        ? 'Marked Under AMC for this shed visit. It no longer blocks completion and has left the technician work list.'
        : 'Removed from AMC. It is required again for this shed visit.'
    );

  const openSkip = (group: PendingVisitGroup) => {
    setSkipReason('');
    setSkipTarget(group);
  };

  const closeSkip = () => {
    if (skipBusy) return;
    setSkipTarget(null);
  };

  const confirmSkip = async () => {
    if (!skipTarget || !skipReason.trim()) return;
    setSkipBusy(true);
    try {
      await apiService.skipTestBefore(skipTarget.shed_visit_id, skipReason);
      setSnackbar({
        open: true,
        message: `Test Before skipped for ${skipTarget.loco_number} / ${scheduleBadgeLabel(skipTarget)}.`,
        severity: 'success'
      });
      setSkipTarget(null);
      await load();
    } catch (err) {
      setSnackbar({
        open: true,
        message: getErrorMessage(err, 'Unable to skip Test Before for this shed visit.'),
        severity: 'error'
      });
    } finally {
      setSkipBusy(false);
    }
  };

  const confirmGenerateWorkPackage = async () => {
    if (!packageTarget) return;
    setPackageBusy(true);
    try {
      const { data: result } = await apiService.generateWorkPackage(packageTarget.shed_visit_id);
      setSnackbar({
        open: true,
        message: `Work package generated for ${packageTarget.loco_number} / ${scheduleBadgeLabel(
          packageTarget
        )}: ${result.requirement_count} requirement${result.requirement_count === 1 ? '' : 's'}.`,
        severity: 'success'
      });
      setPackageTarget(null);
      await load();
    } catch (err) {
      // The backend's own reason - an unreachable resolver, an unrecognised locomotive model, no
      // configured content - not a generic failure.
      setSnackbar({
        open: true,
        message: getErrorMessage(err, 'Unable to generate the work package for this shed visit.'),
        severity: 'error'
      });
    } finally {
      setPackageBusy(false);
    }
  };

  const confirmAndRun = () => {
    if (!confirm) return;
    const { item, kind } = confirm;
    setConfirm(null);
    if (kind === 'DEACTIVATE') {
      toggleActive(item);
    } else if (kind === 'UNDER_AMC') {
      toggleUnderAmc(item, true);
    } else {
      toggleRequired(item, optionalRemark.trim());
      setOptionalRemark('');
    }
  };

  // ---------------------------------------------------------------------- rendering ------

  const renderRequirementRow = (item: PendingRequirementItem, group: PendingVisitGroup) => {
    const busy = busyRequirementId === item.requirement_id;
    const workLabel = requirementWorkLabel(item);
    const templateSubLabel = requirementTemplateSubLabel(item);
    const statusColor = STATUS_COLORS[item.display_status] ?? cyberColors.textSecondaryDark;

    return (
      <Stack
        key={item.requirement_id}
        direction={{ xs: 'column', md: 'row' }}
        alignItems={{ xs: 'flex-start', md: 'center' }}
        spacing={1.5}
        sx={{
          py: 1.25,
          px: 1.5,
          borderRadius: 2,
          opacity: item.is_active ? 1 : 0.62,
          bgcolor: item.is_active ? 'transparent' : alpha(theme.palette.text.primary, 0.04)
        }}
      >
        <Box sx={{ flexGrow: 1, minWidth: 0 }}>
          <Typography fontWeight={600} sx={{ lineHeight: 1.35 }}>
            {workLabel}
          </Typography>
          {item.optional_remark && !item.is_required && <Typography variant="body2" color="text.secondary">Optional remark: {item.optional_remark}</Typography>}
          {templateSubLabel ? (
            <Typography variant="caption" color="text.secondary" display="block">
              {templateSubLabel}
            </Typography>
          ) : null}
        </Box>

        <Stack direction="row" spacing={0.75} alignItems="center" flexWrap="wrap" useFlexGap>
          <Chip
            size="small"
            label={item.display_status}
            sx={{
              fontWeight: 700,
              color: statusColor,
              borderColor: alpha(statusColor, 0.5),
              bgcolor: alpha(statusColor, 0.12)
            }}
            variant="outlined"
          />
          {/* THREE DISTINCT STATES, shown as three distinct badges. "Optional" (may be done, never
              blocks), "Under AMC" (applicable, but outside Firm Staff own it under contract) and
              "Deactivated" (not expected on this visit at all) mean different things, and the page
              must never let one be mistaken for another. effective_state is resolved server-side so
              this row and the completion gate cannot disagree. */}
          {isUnderAmc(item) ? (
            <Chip size="small" color="warning" label="UNDER AMC" />
          ) : (
            <Chip
              size="small"
              variant="outlined"
              label={item.is_required ? 'Required' : 'Optional'}
              color={item.is_required ? 'default' : 'warning'}
            />
          )}
          {!item.is_active ? <Chip size="small" color="default" label="Deactivated" /> : null}
          {isUnderAmc(item) && item.amc_marked_at ? (
            <Typography variant="caption" color="text.secondary">
              AMC since {formatIST(item.amc_marked_at)}
            </Typography>
          ) : null}
        </Stack>

        <Stack direction="row" spacing={1} alignItems="center">
          {renderAmcControl(item, group, busy)}
          {renderRowControls(item, group, busy)}
        </Stack>
      </Stack>
    );
  };

  /** Under AMC. ADMIN **and** SUPERVISOR, unlike every other control on this row.
   *
   * Mark Optional and Deactivate are Admin-only and stay that way - that decision was explicit. AMC
   * is different because it records who in the workshop knows the equipment is contracted out, and a
   * section's Supervisor is that person. A Supervisor may only toggle their OWN section, which
   * Operations Dashboard enforces against the requirement's section snapshot; this button being
   * visible is never the authorization.
   *
   * amc_eligible is computed server-side (MINOR/MAJOR schedule work only, never Test Before or Test
   * After), so the page cannot offer a control the server would refuse.
   */
  const renderAmcControl = (item: PendingRequirementItem, group: PendingVisitGroup, busy: boolean) => {
    // ONE condition, shared with its tests: server-decided eligibility, an allowed role, and for a
    // Supervisor their own section. Deliberately NOT conditioned on an existing checksheet - a
    // Required Minor row with no checksheet yet is the main case.
    if (!shouldShowAmcToggle(item, amcViewer)) return null;
    const on = isUnderAmc(item);
    return (
      <Button
        size="small"
        variant={on ? 'contained' : 'outlined'}
        color="warning"
        disabled={busy}
        onClick={() => (on ? toggleUnderAmc(item, false) : setConfirm({ item, group, kind: 'UNDER_AMC' }))}
      >
        {amcToggleLabel(item)}
      </Button>
    );
  };

  /** Maintenance Supervisors may toggle Optional/Required only for their own section. Admins keep
   *  the full row-edit authority, including Deactivate / Reactivate. Test Before offers only Skip
   *  Test Before; Test After offers nothing to anyone.
   *
   *  The AMC control is NOT in here - it has a wider audience (Supervisor too) and is rendered
   *  alongside, so broadening it could never happen by accident through this gate. */
  const renderRowControls = (item: PendingRequirementItem, group: PendingVisitGroup, busy: boolean) => {
    const canEditOptional =
      isAdmin ||
      (user?.role === 'Supervisor' &&
        user.section_id != null &&
        item.section_id != null &&
        user.section_id === item.section_id);

    if (item.workflow_stage_type === 'TEST_BEFORE') return renderSkipControl(group);
    if (!isConfigurable(item)) return null;
    if (!canEditOptional) return null;

    return (
      <Stack direction="row" spacing={1}>
        {item.is_active ? (
          <>
            <Button
              size="small"
              variant="outlined"
              disabled={busy}
              onClick={() =>
                item.is_required ? setConfirm({ item, group, kind: 'OPTIONAL' }) : toggleRequired(item)
              }
            >
              {item.is_required ? 'Mark Optional' : 'Mark Required'}
            </Button>
            {isAdmin ? (
              <Button
                size="small"
                variant="outlined"
                color="error"
                disabled={busy}
                onClick={() => setConfirm({ item, group, kind: 'DEACTIVATE' })}
              >
                Deactivate
              </Button>
            ) : null}
          </>
        ) : isAdmin ? (
          <Button size="small" variant="outlined" disabled={busy} onClick={() => toggleActive(item)}>
            Reactivate
          </Button>
        ) : null}
      </Stack>
    );
  };

  const renderSkipControl = (group: PendingVisitGroup) => {
    if (!canSkipTestBefore) return null;
    const tb = group.test_before;
    if (!tb) return null;
    const skipped = tb.stage_status === 'SKIPPED';
    if (!skipped && !tb.can_skip) return null;
    return (
      <Stack alignItems={{ xs: 'flex-start', md: 'flex-end' }} spacing={0.25}>
        <FormControlLabel
          onClick={stopToggle}
          sx={{ mr: 0 }}
          control={
            <Switch
              color="warning"
              checked={skipped}
              disabled={skipped || skipBusy}
              onChange={(event) => {
                if (event.target.checked) openSkip(group);
              }}
              inputProps={{ 'aria-label': `Skip Test Before for ${group.loco_number}` }}
            />
          }
          label="Skip Test Before"
        />
        {skipped ? (
          <Typography variant="caption" color="text.secondary">
            Skipped{tb.skipped_at ? ` ${formatIST(tb.skipped_at)}` : ''}
            {tb.skip_reason ? ` · ${tb.skip_reason}` : ''}
          </Typography>
        ) : null}
      </Stack>
    );
  };

  const renderGroup = (group: PendingVisitGroup) => {
    // Section is the operator's own unit of work, so rows are grouped under it within a visit.
    const bySection = new Map<string, PendingRequirementItem[]>();
    group.requirements.forEach((item) => {
      const key = item.section_name ?? 'Unassigned section';
      const list = bySection.get(key);
      if (list) list.push(item);
      else bySection.set(key, [item]);
    });

    // EVERY locomotive starts collapsed, whatever its size. The page's job is to show which
    // locomotives need attention and how much; the detail is one click away. Previously small
    // groups opened themselves, which meant the list's height depended on how much work
    // happened to be outstanding. A locomotive's sections are collapsed too (below), so
    // expanding one no longer renders its ~100 requirements at once.
    const isCollapsed = collapsed[group.shed_visit_id] ?? true;
    const activeCount = group.counts.pending;
    Object.entries(group.section_counts ?? {}).forEach(([name, counts]) => {
      if ((counts.total > 0 || includeDeactivated) && !bySection.has(name)) bySection.set(name, []);
    });
    const skippedCount = group.counts.skipped ?? 0;
    const awaitingCount = group.counts.awaiting_inspection ?? 0;
    const bodyId = `pending-visit-${group.shed_visit_id}-requirements`;
    const toggle = () => setCollapsed((prev) => ({ ...prev, [group.shed_visit_id]: !isCollapsed }));
    const onHeaderKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
      // Only the header itself - never a key press that started on a control nested inside it.
      if (event.target !== event.currentTarget) return;
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        toggle();
      }
    };
    // Admin needs the Skip control even when no Test Before row is listed (e.g. the stage is not
    // configured for this locomotive, which would otherwise block Start Schedule forever).
    const showStageStrip =
      canSkipTestBefore &&
      group.test_before != null &&
      (group.test_before.can_skip || group.test_before.stage_status === 'SKIPPED') &&
      !group.requirements.some((r) => r.workflow_stage_type === 'TEST_BEFORE');

    return (
      <Paper key={group.shed_visit_id} sx={{ borderRadius: 3, overflow: 'hidden' }}>
        <Box
          role="button"
          tabIndex={0}
          aria-expanded={!isCollapsed}
          aria-controls={bodyId}
          onClick={toggle}
          onKeyDown={onHeaderKeyDown}
          sx={{
            px: 2.5,
            py: 2,
            cursor: 'pointer',
            userSelect: 'none',
            bgcolor: alpha(theme.palette.primary.main, theme.palette.mode === 'dark' ? 0.12 : 0.06),
            borderBottom: `1px solid ${theme.palette.divider}`,
            transition: theme.transitions.create('background-color', { duration: theme.transitions.duration.shortest }),
            '&:hover': {
              bgcolor: alpha(theme.palette.primary.main, theme.palette.mode === 'dark' ? 0.18 : 0.1)
            },
            '&:focus-visible': {
              outline: `2px solid ${theme.palette.primary.main}`,
              outlineOffset: -2
            },
            '@media (prefers-reduced-motion: reduce)': { transition: 'none' }
          }}
        >
          <Stack direction="row" alignItems="center" spacing={2} flexWrap="wrap" useFlexGap>
            <TrainRoundedIcon sx={{ color: 'primary.main' }} />
            <Typography variant="h5" fontWeight={800} sx={{ letterSpacing: 0.5 }}>
              {group.loco_number}
            </Typography>
            <Chip
              label={scheduleBadgeLabel(group)}
              color="primary"
              sx={{ fontWeight: 800, letterSpacing: 0.5 }}
            />
            <Box sx={{ flexGrow: 1 }} />
            <Typography variant="body2" color="text.secondary">
              {`${activeCount} pending of ${group.counts.total} checksheets`}
              {group.counts.optional > 0 ? ` · ${group.counts.optional} optional` : ''}
              {(group.counts.under_amc ?? 0) > 0 ? ` · ${group.counts.under_amc} under AMC` : ''}
              {skippedCount > 0 ? ` · ${skippedCount} skipped` : ''}
              {awaitingCount > 0 ? ` · ${awaitingCount} awaiting inspection` : ''}
              {includeDeactivated && group.counts.deactivated > 0
                ? ` · ${group.counts.deactivated} deactivated`
                : ''}
            </Typography>
            {/* Visual state indicator only: the whole header is the (single) toggle control, so the
                arrow is not a separate focusable button nested inside it. */}
            <Box
              component="span"
              data-testid="expand-indicator"
              aria-hidden
              sx={{ display: 'inline-flex', p: 0.5, borderRadius: '50%', color: 'text.secondary' }}
            >
              {isCollapsed ? <ExpandMoreRoundedIcon /> : <ExpandLessRoundedIcon />}
            </Box>
          </Stack>

          <Typography variant="caption" color="text.secondary" sx={{ mt: 0.5, display: 'block' }}>
            {[
              group.technology,
              visitStatusLabel(group.status),
              group.arrival_at ? `Arrived ${formatIST(group.arrival_at)}` : null
            ]
              .filter(Boolean)
              .join(' • ')}
          </Typography>
        </Box>

        <Collapse in={!isCollapsed} timeout={prefersReducedMotion ? 0 : 'auto'}>
          <Box id={bodyId} sx={{ px: 2, py: 1.5 }}>
            {showStageStrip ? (
              <Stack
                direction={{ xs: 'column', md: 'row' }}
                alignItems={{ xs: 'flex-start', md: 'center' }}
                spacing={1.5}
                sx={{ px: 1.5, py: 1.25, mb: 0.5, borderRadius: 2, bgcolor: alpha(theme.palette.text.primary, 0.03) }}
              >
                <Box sx={{ flexGrow: 1 }}>
                  <Typography fontWeight={600}>Test Before</Typography>
                  <Typography variant="caption" color="text.secondary" display="block">
                    {group.test_before?.stage_status === 'SKIPPED'
                      ? 'Skipped for this shed visit.'
                      : 'No Test Before checksheet is listed for this locomotive.'}
                  </Typography>
                </Box>
                {renderSkipControl(group)}
              </Stack>
            ) : null}
            {!group.work_package_generated ? (
              <Alert
                severity="warning"
                sx={{ m: 1 }}
                action={
                  isAdmin ? (
                    <Button
                      size="small"
                      color="inherit"
                      disabled={packageBusy}
                      onClick={(event) => {
                        event.stopPropagation();
                        setPackageTarget(group);
                      }}
                    >
                      Generate Work Package
                    </Button>
                  ) : undefined
                }
              >
                {group.generation_note ??
                  'No checksheet requirements have been generated for this visit yet.'}{' '}
                Until they are, the expected work for this locomotive is unknown - this is not the
                same as having nothing to do.
              </Alert>
            ) : null}
            {group.work_package_generated && (group.unconfigured_stages?.length ?? 0) > 0 && (
              <Alert severity="warning" sx={{ m: 1 }}>
                Not yet configured:{' '}
                {group.unconfigured_stages!.map((s) => workflowStageLabel(s) ?? s).join(', ')}. No
                checksheets are defined for this stage yet, so it cannot be completed - this is not
                the same as the stage being done.
              </Alert>
            )}
            {group.work_package_generated && (group.partially_configured_stages?.length ?? 0) > 0 && (
              <Alert severity="info" sx={{ m: 1 }}>
                {group.partially_configured_stages!.map((s) => workflowStageLabel(s) ?? s).join(', ')} is
                only partly configured: checksheets exist for some sections, but not yet for every
                required section. Completing the listed work does not complete this stage.
              </Alert>
            )}
            {!group.work_package_generated ? null : group.requirements.length === 0 ? (
              (group.unconfigured_stages?.length ?? 0) > 0 || (group.partially_configured_stages?.length ?? 0) > 0 || showStageStrip ? null : (
                <Typography variant="body2" color="text.secondary" sx={{ px: 1.5, py: 1.5 }}>
                  Nothing outstanding for this locomotive.
                </Typography>
              )
            ) : (
              <Stack divider={<Divider flexItem />} spacing={0.5}>
                {Array.from(bySection.entries()).map(([sectionName, items]) => {
                  const sectionKey = `${group.shed_visit_id}::${sectionName}`;
                  const sectionOpen = Boolean(openSections[sectionKey]);
                  const sectionBodyId = `pending-${group.shed_visit_id}-${sectionName.replace(/\W+/g, '-')}`;
                  // The count an operator is looking for: what is still outstanding here, on
                  // the same definition the locomotive header uses.
                  const outstanding = group.section_counts?.[sectionName]?.pending ?? items.filter(
                    (item) => item.is_active && item.is_required && !item.under_amc && !NOT_OUTSTANDING.has(item.display_status)
                  ).length;
                  return (
                    <Box key={sectionName} sx={{ py: 0.25 }}>
                      <Box
                        role="button"
                        tabIndex={0}
                        aria-expanded={sectionOpen}
                        aria-controls={sectionBodyId}
                        onClick={(event) => { stopToggle(event); toggleSection(sectionKey); }}
                        onKeyDown={(event) => {
                          if (event.target !== event.currentTarget) return;
                          if (event.key === 'Enter' || event.key === ' ') {
                            event.preventDefault();
                            toggleSection(sectionKey);
                          }
                        }}
                        sx={{
                          display: 'flex',
                          alignItems: 'center',
                          gap: 1,
                          px: 1.5,
                          py: 0.75,
                          cursor: 'pointer',
                          borderRadius: 1.5,
                          '&:hover': { bgcolor: alpha(theme.palette.text.primary, 0.04) },
                        }}
                      >
                        {sectionOpen ? <ExpandLessRoundedIcon fontSize="small" /> : <ExpandMoreRoundedIcon fontSize="small" />}
                        <Typography
                          variant="overline"
                          sx={{ color: 'text.secondary', letterSpacing: 1.1, fontWeight: 700 }}
                        >
                          {sectionName}
                        </Typography>
                        <Typography variant="caption" color="text.secondary">
                          ({outstanding} pending of {group.section_counts?.[sectionName]?.total ?? items.length})
                        </Typography>
                      </Box>
                      {/* Mounted only when open: a collapsed section renders no requirement
                          rows at all, which is what keeps a 100-requirement visit cheap. */}
                      <Collapse in={sectionOpen} timeout={prefersReducedMotion ? 0 : 'auto'} unmountOnExit>
                        <Stack spacing={0.25} sx={{ mt: 0.5 }} id={sectionBodyId}>
                          {items.map((item) => renderRequirementRow(item, group))}
                        </Stack>
                      </Collapse>
                    </Box>
                  );
                })}
              </Stack>
            )}
          </Box>
        </Collapse>
      </Paper>
    );
  };

  return (
    <Box>
      <Stack spacing={2.5}>
        <Paper sx={{ p: 3, borderRadius: 3 }}>
          <Stack direction="row" alignItems="flex-start" spacing={2}>
            <Box sx={{ flexGrow: 1 }}>
              <Typography variant="h4" fontWeight={700} mb={1}>
                Pending Checksheets
              </Typography>
              <Typography variant="body1" color="text.secondary">
                Checksheets still requiring attention for locomotives currently in shed. Work is
                derived automatically from active shed visits.
                {isAdmin
                  ? ''
                  : ' Every locomotive in shed is listed; only your own section\'s checksheets are shown.'}
              </Typography>
            </Box>
            <Tooltip title="Download all active visits and all authorized sections, including optional and Under AMC work. Page filters do not limit this report.">
              <span>
                <Button variant="outlined" startIcon={<PictureAsPdfRoundedIcon />}
                  onClick={downloadSummary} disabled={summaryBusy || loading || Boolean(data && !data.bldcms_available)}>
                  {summaryBusy ? 'Generating PDF...' : 'Summary PDF'}
                </Button>
              </span>
            </Tooltip>
            <Tooltip title="Refresh">
              <span>
                <IconButton onClick={load} disabled={loading}>
                  <RefreshRoundedIcon />
                </IconButton>
              </span>
            </Tooltip>
          </Stack>
        </Paper>

        {data && !data.bldcms_available ? (
          <Alert severity="warning">
            Checksheet status could not be read from BL-DCMS, so items may still be listed as
            pending after they were submitted. The requirements themselves are accurate.
          </Alert>
        ) : null}

        {/* ---------------------------------------------------------------- filters -- */}
        <Paper sx={{ p: 2.5, borderRadius: 3 }}>
          <Stack spacing={2}>
            <Stack direction="row" spacing={2} useFlexGap flexWrap="wrap" alignItems="center">
              <TextField
                size="small"
                label="Loco Number"
                value={locoNumber}
                onChange={(e) => setLocoNumber(e.target.value)}
                sx={{ minWidth: 150 }}
              />
              <FormControl size="small" sx={{ minWidth: 140 }}>
                <InputLabel>Schedule</InputLabel>
                <Select
                  value={scheduleVariant}
                  label="Schedule"
                  onChange={(e: SelectChangeEvent<string>) => setScheduleVariant(e.target.value)}
                >
                  <MenuItem value={ALL}>All</MenuItem>
                  {ALL_SCHEDULE_VARIANTS.map((variant) => (
                    <MenuItem key={variant} value={variant}>
                      {variant}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
              {isAdmin ? (
              <FormControl size="small" sx={{ minWidth: 160 }}>
                <InputLabel>Section</InputLabel>
                <Select
                  value={sectionId}
                  label="Section"
                  onChange={(e: SelectChangeEvent<number | ''>) =>
                    setSectionId(e.target.value as number | '')
                  }
                >
                  <MenuItem value="">All</MenuItem>
                  {sections.map((s) => (
                    <MenuItem key={s.id} value={s.id}>
                      {s.name}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
              ) : null}
              <FormControl size="small" sx={{ minWidth: 180 }}>
                <InputLabel>Equipment</InputLabel>
                <Select
                  value={equipmentId}
                  label="Equipment"
                  onChange={(e: SelectChangeEvent<number | ''>) =>
                    setEquipmentId(e.target.value as number | '')
                  }
                >
                  <MenuItem value="">All</MenuItem>
                  {equipment.map((eq) => (
                    <MenuItem key={eq.id} value={eq.id}>
                      {eq.equipment_name}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
              <FormControl size="small" sx={{ minWidth: 170 }}>
                <InputLabel>Status</InputLabel>
                <Select
                  value={displayStatus}
                  label="Status"
                  onChange={(e: SelectChangeEvent<string>) => setDisplayStatus(e.target.value)}
                >
                  <MenuItem value={ALL}>All</MenuItem>
                  {DISPLAY_STATUSES.map((s) => (
                    <MenuItem key={s} value={s}>
                      {s}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
              <FormControl size="small" sx={{ minWidth: 150 }}>
                <InputLabel>Technology</InputLabel>
                <Select
                  value={technology}
                  label="Technology"
                  onChange={(e: SelectChangeEvent<string>) => setTechnology(e.target.value)}
                >
                  <MenuItem value={ALL}>All</MenuItem>
                  {technologyOptions.map((t) => (
                    <MenuItem key={t} value={t}>
                      {t}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
            </Stack>

            <Stack direction="row" spacing={2} alignItems="center" useFlexGap flexWrap="wrap">
              {isAdmin ? (
                <>
                  <FormControlLabel
                    control={
                      <Switch
                        checked={includeDeactivated}
                        onChange={(e) => setIncludeDeactivated(e.target.checked)}
                      />
                    }
                    label="Show Deactivated"
                  />
                  <Typography variant="caption" color="text.secondary" sx={{ flexGrow: 1 }}>
                    Deactivated requirements are hidden by default. They are never deleted and can be
                    reactivated at any time.
                  </Typography>
                </>
              ) : (
                <Box sx={{ flexGrow: 1 }} />
              )}
              <Button onClick={resetFilters} disabled={!filtersActive}>
                Reset Filters
              </Button>
            </Stack>
          </Stack>
        </Paper>

        {/* ------------------------------------------------------------------ body -- */}
        {loading ? (
          // Never renders stale rows while loading - `data` is not consulted in this branch.
          <Paper sx={{ p: 6, borderRadius: 3 }}>
            <Stack alignItems="center" spacing={2}>
              <CircularProgress />
              <Typography color="text.secondary">Loading pending checksheets…</Typography>
            </Stack>
          </Paper>
        ) : error ? (
          // An error is never shown as an empty state: "no work" and "could not load" must not
          // look the same on an operational queue.
          <Paper sx={{ borderRadius: 3 }}>
            <ErrorState message={error} onRetry={load} />
          </Paper>
        ) : visibleGroups.length === 0 ? (
          <Paper sx={{ borderRadius: 3 }}>
            {filtersActive ? (
              <EmptyState
                title="No pending checksheets match the selected filters."
                message="Try widening or resetting the filters above."
                actionLabel="Reset Filters"
                onAction={resetFilters}
              />
            ) : (
              <EmptyState
                title="No pending checksheets for locomotives currently in shed."
                message="Requirements appear automatically when a locomotive is shedded in, and clear as checksheets are submitted."
                icon={PendingActionsRoundedIcon}
              />
            )}
          </Paper>
        ) : (
          <>
            <Typography variant="body2" color="text.secondary">
              {visibleGroups.length === 1 ? '1 locomotive' : `${visibleGroups.length} locomotives`} in
              shed · {totalPending} outstanding checksheet{totalPending === 1 ? '' : 's'}
            </Typography>
            <Stack spacing={2.5}>{visibleGroups.map(renderGroup)}</Stack>
          </>
        )}
      </Stack>

      {/* ------------------------------------------------------------ confirmation -- */}
      <Dialog open={confirm !== null} onClose={() => { setConfirm(null); setOptionalRemark(''); }} maxWidth="sm" fullWidth>
        <DialogTitle>
          {confirm?.kind === 'DEACTIVATE'
            ? 'Deactivate this requirement?'
            : confirm?.kind === 'UNDER_AMC'
              ? 'Mark this requirement Under AMC?'
              : 'Mark this requirement optional?'}
        </DialogTitle>
        <DialogContent>
          <DialogContentText component="div">
            {confirm ? (
              <>
                <Typography component="p" sx={{ mb: 1.5 }}>
                  <strong>{requirementWorkLabel(confirm.item)}</strong>
                  {confirm.item.section_name ? ` — ${confirm.item.section_name}` : ''}
                </Typography>
                {confirm.kind === 'UNDER_AMC' ? (
                  <>
                    Mark this checksheet as maintained under AMC by Firm Staff for locomotive{' '}
                    <strong>{confirm.group.loco_number}</strong> / {scheduleBadgeLabel(confirm.group)}?
                    It will stop blocking completion and will leave the technician work list, but it
                    stays visible here marked <strong>UNDER AMC</strong>. Any checksheet already
                    started, including its values, PDF and signature, is kept exactly as it is.
                  </>
                ) : confirm.kind === 'DEACTIVATE' ? (
                  <>
                    Deactivate this checksheet requirement for locomotive{' '}
                    <strong>{confirm.group.loco_number}</strong> / {scheduleBadgeLabel(confirm.group)}? It
                    will no longer block completion for this shed visit, and will be hidden from this
                    panel.
                  </>
                ) : (
                  <>
                    Mark this requirement optional for locomotive{' '}
                    <strong>{confirm.group.loco_number}</strong> / {scheduleBadgeLabel(confirm.group)}? It
                    stays visible and can still be filled in, but will no longer block completion.
                  </>
                )}
                {/* Stated explicitly: the destructive-sounding word "Deactivate" must not be read
                    as deactivating the template for every future locomotive. */}
                <Typography variant="body2" color="text.secondary" sx={{ mt: 1.5 }}>
                  This affects only this shed visit. The checksheet template and its master
                  configuration are not changed for any other locomotive.
                </Typography>
              </>
            ) : null}
          </DialogContentText>
          {confirm?.kind === 'OPTIONAL' && (
            <TextField autoFocus required fullWidth multiline label="Reason for marking optional"
              value={optionalRemark} onChange={(event) => setOptionalRemark(event.target.value)}
              inputProps={{ maxLength: 2000 }} sx={{ mt: 2 }} />
          )}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => { setConfirm(null); setOptionalRemark(''); }}>Cancel</Button>
          <Button
            disabled={confirm?.kind === 'OPTIONAL' && !optionalRemark.trim()}
            onClick={confirmAndRun}
            variant="contained"
            color={
              confirm?.kind === 'DEACTIVATE'
                ? 'error'
                : confirm?.kind === 'UNDER_AMC'
                  ? 'warning'
                  : 'primary'
            }
          >
            {confirm?.kind === 'DEACTIVATE'
              ? 'Deactivate'
              : confirm?.kind === 'UNDER_AMC'
                ? 'Mark Under AMC'
                : 'Mark Optional'}
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog open={packageTarget !== null} onClose={() => (packageBusy ? null : setPackageTarget(null))}>
        <DialogTitle>Generate work package?</DialogTitle>
        <DialogContent>
          <DialogContentText component="div">
            {packageTarget ? (
              <Stack spacing={1.5}>
                <Typography>
                  Locomotive <strong>{packageTarget.loco_number}</strong> ·{' '}
                  {scheduleBadgeLabel(packageTarget)}
                  {packageTarget.arrival_at ? ` · arrived ${formatIST(packageTarget.arrival_at)}` : ''}
                </Typography>
                <Box component="ul" sx={{ m: 0, pl: 2.5, '& li': { mb: 0.5 } }}>
                  <li>
                    Operations Dashboard resolves this visit&apos;s required checksheets and freezes
                    them as its work package.
                  </li>
                  <li>
                    Nothing else about the visit changes - no stage, no Test Before skip, no
                    timestamp and no checksheet.
                  </li>
                  <li>
                    If the visit already has a package, its existing requirements are kept exactly as
                    they are.
                  </li>
                </Box>
              </Stack>
            ) : null}
          </DialogContentText>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setPackageTarget(null)} disabled={packageBusy}>
            Cancel
          </Button>
          <Button onClick={confirmGenerateWorkPackage} variant="contained" disabled={packageBusy}>
            {packageBusy ? 'Generating…' : 'Generate'}
          </Button>
        </DialogActions>
      </Dialog>

      <CountdownConfirmDialog
        open={skipTarget !== null}
        title="Skip Test Before?"
        confirmLabel="Confirm Skip"
        confirmDisabled={!skipReason.trim()}
        seconds={10}
        busy={skipBusy}
        onCancel={closeSkip}
        onConfirm={confirmSkip}
      >
        {skipTarget ? (
          <Stack spacing={1.5}>
            <Typography>
              Locomotive <strong>{skipTarget.loco_number}</strong> · {scheduleBadgeLabel(skipTarget)}
              {skipTarget.arrival_at ? ` · arrived ${formatIST(skipTarget.arrival_at)}` : ''}
            </Typography>
            <Box component="ul" sx={{ m: 0, pl: 2.5, '& li': { mb: 0.5 } }}>
              <li>Test Before will be skipped for <strong>this shed visit only</strong>.</li>
              <li>The locomotive may proceed to Start Schedule without a Test Before.</li>
              <li>This action is audited with your name and the time, and cannot be undone here.</li>
              <li>
                It does <strong>not</strong> skip Test After - Test After stays required for this
                schedule.
              </li>
            </Box>
            <TextField
              label="Remark (required)"
              required
              value={skipReason}
              onChange={(e) => setSkipReason(e.target.value)}
              size="small"
              multiline
              minRows={2}
              inputProps={{ maxLength: 1000 }}
              disabled={skipBusy}
            />
          </Stack>
        ) : null}
      </CountdownConfirmDialog>

      <Snackbar
        open={snackbar.open}
        autoHideDuration={4000}
        onClose={() => setSnackbar((s) => ({ ...s, open: false }))}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }}
      >
        <Alert severity={snackbar.severity} onClose={() => setSnackbar((s) => ({ ...s, open: false }))}>
          {snackbar.message}
        </Alert>
      </Snackbar>
    </Box>
  );
}
