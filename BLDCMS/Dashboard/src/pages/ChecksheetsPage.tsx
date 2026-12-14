import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import { checksheetTabs, type ChecksheetTab } from '../utils/checksheetTabs';
import { isPlanningUser } from '../utils/sectionCapability';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  Accordion,
  AccordionSummary,
  AccordionDetails,
  Box,
  Button,
  Grid,
  IconButton,
  Paper,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  Typography,
  MenuItem,
  Select,
  Switch,
  FormControl,
  FormControlLabel,
  InputLabel,
  TablePagination,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  CircularProgress
} from '@mui/material';
import EditIcon from '@mui/icons-material/Edit';
import DeleteIcon from '@mui/icons-material/Delete';
import SendIcon from '@mui/icons-material/Send';
import DownloadIcon from '@mui/icons-material/Download';
import DescriptionRoundedIcon from '@mui/icons-material/DescriptionRounded';
import SendRoundedIcon from '@mui/icons-material/SendRounded';
import CheckCircleRoundedIcon from '@mui/icons-material/CheckCircleRounded';
import CancelRoundedIcon from '@mui/icons-material/CancelRounded';
import ToggleButton from '@mui/material/ToggleButton';
import ToggleButtonGroup from '@mui/material/ToggleButtonGroup';
import MinorInspectionReview from '../components/checksheets/MinorInspectionReview';
import { TBTA_APPROVAL_NOTICE, APPROVE_WITHOUT_SIGNATURE_CONFIRMATION, apiErrorText, approvalRequiresSignature } from '../utils/individualDsc';
import ChecksheetsForm from './ChecksheetsForm';
import ChecksheetReviewDialog from './ChecksheetReviewDialog';
import DigitalSignatureDialogV2 from './DigitalSignatureDialogV2';
import { apiService } from '../services/apiService';
import { useAuth } from '../contexts/AuthContext';
import type { ChecksheetFilterOptions, ChecksheetItem, SectionItem, StatusDistribution, TemplateItem } from '../types';
import { ALL_SCHEDULE_VARIANTS, familyForVariant, scheduleLabel } from '../utils/schedule';
import { formatIST } from '../utils/formatDate';
import PictureAsPdfIcon from '@mui/icons-material/PictureAsPdf';
import VisibilityIcon from '@mui/icons-material/Visibility';
import { gradients, glow } from '../theme/palette';
import StatCard from '../components/common/StatCard';
import StatusChip from '../components/common/StatusChip';
import SignatureBadge from '../components/common/SignatureBadge';
import LegacyApprovalBadge from '../components/common/LegacyApprovalBadge';
import EmptyState from '../components/common/EmptyState';
import TableSkeleton from '../components/common/TableSkeleton';
import TestAfterRecheckDialog from './TestAfterRecheckDialog';
import { shouldOfferRecheck, shouldOfferRevalidate } from '../utils/testAfterRecheck';
import { isTbtaLocoOnly, latestOnly, retainLocoSelection } from '../utils/contextFilterOptions';

const EMPTY_STATUS_COUNTS: StatusDistribution = { DRAFT: 0, SUBMITTED: 0, UNDER_REVIEW: 0, APPROVED: 0, REJECTED: 0 };
const EMPTY_FILTER_OPTIONS: ChecksheetFilterOptions = { technicians: [], loco_numbers: [], equipment: [] };

export default function ChecksheetsPage() {
  const { user } = useAuth();
  // Migration 091: post-inspection recheck of provisional Test After readings (server-computed capability).
  const canRecheckTestAfter = Boolean(user?.capabilities?.can_recheck_test_after);
  const [recheckTargetId, setRecheckTargetId] = useState<number | null>(null);
  const [revalidateTargetId, setRevalidateTargetId] = useState<number | null>(null);
  const [searchParams, setSearchParams] = useSearchParams();
  const deepLinkHandled = useRef(false);

  const [items, setItems] = useState<ChecksheetItem[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<string | ''>('');
  // Supervisor Checksheet Filtering (Module 47b): three optional filters, used individually or
  // combined with each other and with the existing search/status - see loadChecksheets, which
  // ANDs whichever of these are non-empty onto the request alongside search/statusFilter.
  const [technicianFilter, setTechnicianFilter] = useState<string | ''>('');
  const [locoFilter, setLocoFilter] = useState<string | ''>('');
  const [equipmentFilter, setEquipmentFilter] = useState<string | ''>('');
  // Production-reset phase (Part F): the operational dimensions this page is scoped by. Schedule
  // comes from each checksheet's shed visit, never from its template name.
  const [scheduleFilter, setScheduleFilter] = useState<string>('');
  const [sectionFilter, setSectionFilter] = useState<number | ''>('');
  const [templateFilter, setTemplateFilter] = useState<number | ''>('');
  const [dateFrom, setDateFrom] = useState<string>('');
  const [dateTo, setDateTo] = useState<string>('');
  // Default ON: the primary operational view is work happening in the shed right now. Turning it
  // off widens to full history, which after the reset starts empty and grows from here.
  const [activeOnly, setActiveOnly] = useState<boolean>(true);
  // Which surface the page is showing. Minor Inspection first, because that is the day-to-day
  // review work; the full table stays one click away and is unchanged.
  const allowedTabs = checksheetTabs(user);
  const [requestedView, setView] = useState<ChecksheetTab>('minor');
  const view = allowedTabs.includes(requestedView) ? requestedView : allowedTabs[0];
  const [sections, setSections] = useState<SectionItem[]>([]);
  const [templates, setTemplates] = useState<TemplateItem[]>([]);
  const [filterOptions, setFilterOptions] = useState<ChecksheetFilterOptions>(EMPTY_FILTER_OPTIONS);
  const [page, setPage] = useState(0);
  const [rowsPerPage, setRowsPerPage] = useState(10);
  const [selected, setSelected] = useState<ChecksheetItem | null>(null);
  const [editDialogOpen, setEditDialogOpen] = useState(false);
  const [actionInProgress, setActionInProgress] = useState(false);
  const [rejectDialogOpen, setRejectDialogOpen] = useState(false);
  const [rejectReason, setRejectReason] = useState('');

  // Module 29.8: Supervisor Review screen - the only path to Approve/Reject for a Supervisor.
  // reviewChecksheet holds the freshly-fetched full detail (with values[]), not just the row's
  // summary data, so the dialog always shows the complete, current checking-point list.
  const [reviewDialogOpen, setReviewDialogOpen] = useState(false);
  const [reviewChecksheet, setReviewChecksheet] = useState<ChecksheetItem | null>(null);
  const [reviewLoading, setReviewLoading] = useState(false);

  // Module 40: "Approve & Sign" opens this instead of calling the status-change API directly -
  // signTargetV2 holds the checksheet being signed while the emBridge signing dialog is open.
  const [signDialogOpenV2, setSignDialogOpenV2] = useState(false);
  const [signTargetV2, setSignTargetV2] = useState<ChecksheetItem | null>(null);

  // Minor Inspection section sign-off: approving ONE equipment checksheet carries no signature,
  // so Approve must not open the emBridge dialog. It is still not one click - this holds the
  // checksheet awaiting an explicit confirmation, and NOTHING is sent until that confirmation.
  const [approveConfirmTarget, setApproveConfirmTarget] = useState<ChecksheetItem | null>(null);

  const [statusCounts, setStatusCounts] = useState<StatusDistribution>(EMPTY_STATUS_COUNTS);
  const [statsLoading, setStatsLoading] = useState(false);

  // Filters apply as they are changed, so several requests can be in flight at once - a slow
  // early one must never overwrite a fast later one. Every request takes a sequence number and
  // only the newest is allowed to write results.
  const requestSeq = useRef(0);

  const loadChecksheets = async (opts?: any) => {
    if (view !== "all" && view !== "tbta") return;
    const seq = ++requestSeq.current;
    setLoading(true);
    try {
      const params: any = {
        skip: (opts?.page ?? page) * (opts?.limit ?? rowsPerPage),
        limit: opts?.limit ?? rowsPerPage,
        dashboard_view: view,
        group_by_visit: view === "tbta",
      };
      if ((opts?.search ?? search) && (opts?.search ?? search).length > 0) params.search = opts?.search ?? search;
      if ((opts?.status ?? statusFilter) && (opts?.status ?? statusFilter) !== '') params.status = opts?.status ?? statusFilter;
      if ((opts?.technician ?? technicianFilter) && (opts?.technician ?? technicianFilter) !== '') params.technician_mobile = opts?.technician ?? technicianFilter;
      if ((opts?.loco ?? locoFilter) && (opts?.loco ?? locoFilter) !== '') params.loco_number = opts?.loco ?? locoFilter;
      if ((opts?.equipment ?? equipmentFilter) && (opts?.equipment ?? equipmentFilter) !== '') params.equipment_id = opts?.equipment ?? equipmentFilter;
      const schedule = opts?.schedule ?? scheduleFilter;
      if (schedule) {
        params.schedule_variant = schedule;
        const family = familyForVariant(schedule);
        if (family) params.schedule_family = family;
      }
      const sectionValue = opts?.section ?? sectionFilter;
      if (sectionValue !== '' && sectionValue !== undefined) params.section_id = sectionValue;
      const templateValue = opts?.template ?? templateFilter;
      if (templateValue !== '' && templateValue !== undefined) params.template_id = templateValue;
      if (opts?.dateFrom ?? dateFrom) params.date_from = opts?.dateFrom ?? dateFrom;
      if (opts?.dateTo ?? dateTo) params.date_to = opts?.dateTo ?? dateTo;
      if (opts?.activeOnly ?? activeOnly) params.active_only = true;
      const res = await apiService.getChecksheets(params);
      if (seq !== requestSeq.current) return;   // a newer request already answered
      setItems(res.data.items || []);
      setTotal(res.data.total || 0);
    } catch (err: any) {
      if (seq !== requestSeq.current) return;
      console.error(err);
    } finally {
      if (seq === requestSeq.current) setLoading(false);
    }
  };

  // Populates the three filter dropdowns - distinct values this user can see in the CURRENT context
  // (tab + "In shed now", see get_checksheet_filter_options). On TA/TB + In shed now the locomotives are
  // every in-shed visit with Test Before / Test After work, even before a checksheet exists. Reloaded
  // whenever the context changes; only the newest response may write, and a selected locomotive that is
  // no longer an option is cleared so the table never filters on a value the dropdown cannot show.
  const optionsGate = useRef(latestOnly());
  const loadContextFilterOptions = async () => {
    const token = optionsGate.current.begin();
    try {
      const res = await apiService.getChecksheetFilterOptions({ dashboard_view: view, active_only: activeOnly });
      if (!optionsGate.current.isCurrent(token)) return;   // a newer context already answered
      setFilterOptions(res.data);
      setLocoFilter((current) => retainLocoSelection(current, res.data.loco_numbers));
    } catch (err) {
      if (!optionsGate.current.isCurrent(token)) return;
      console.error(err);
    }
  };

  // Section/Template pickers, loaded with the tab as before.
  const loadFilterOptions = async () => {
    // Section/Template pickers come from the master lists rather than from distinct values
    // present among existing checksheets: immediately after the production reset there are no
    // checksheets at all, so a "distinct values actually seen" source would render them empty
    // and the page would look unfilterable.
    try {
      const [secs, tmpls] = await Promise.all([apiService.getSections(), apiService.getTemplates()]);
      setSections(Array.isArray(secs.data) ? secs.data : []);
      setTemplates(Array.isArray(tmpls.data) ? tmpls.data : []);
    } catch (err) {
      console.error(err);
    }
  };

  // Totals across every checksheet, independent of the table's own status filter/pagination -
  // reused from the existing analytics endpoint rather than a new one.
  const loadStats = async () => {
    setStatsLoading(true);
    try {
      const res = await apiService.getChecksheetAnalytics();
      setStatusCounts(res.data.status_distribution);
    } catch (err) {
      console.error(err);
    } finally {
      setStatsLoading(false);
    }
  };

  // Typing is debounced so a search runs when the user pauses, not on every keystroke.
  // Everything else - dropdowns, dates, section/template - applies immediately on change.
  const [debouncedSearch, setDebouncedSearch] = useState(search);
  useEffect(() => {
    const timer = setTimeout(() => setDebouncedSearch(search), 350);
    return () => clearTimeout(timer);
  }, [search]);

  // Any filter change returns to the first page: page 4 of the old result set is meaningless
  // against the new one, and an out-of-range skip would show an empty table.
  const firstFilterEffect = useRef(true);
  useEffect(() => {
    if (firstFilterEffect.current) { firstFilterEffect.current = false; return; }
    setPage(0);
  }, [debouncedSearch, statusFilter, technicianFilter, locoFilter, equipmentFilter,
      scheduleFilter, sectionFilter, templateFilter, dateFrom, dateTo, activeOnly, view]);

  useEffect(() => {
    loadChecksheets({ page, limit: rowsPerPage, search: debouncedSearch });
  }, [page, rowsPerPage, debouncedSearch, statusFilter, technicianFilter, locoFilter,
      equipmentFilter, scheduleFilter, sectionFilter, templateFilter, dateFrom, dateTo, activeOnly, view]);
  useEffect(() => { if (view === "all") loadStats(); }, [view]);
  useEffect(() => { if (view === "all" || view === "tbta") loadFilterOptions(); }, [view]);
  useEffect(() => { if (view === "all" || view === "tbta") loadContextFilterOptions(); }, [view, activeOnly]);

  // Global Search (Module 28) deep-links here as /checksheets?id=<id> - openEdit() already
  // re-fetches the full record by id regardless of what's currently loaded/filtered in the table.
  useEffect(() => {
    if (deepLinkHandled.current) return;
    const idParam = searchParams.get('id');
    if (!idParam) return;

    deepLinkHandled.current = true;
    openEdit({ id: Number(idParam) } as ChecksheetItem).finally(() => {
      searchParams.delete('id');
      setSearchParams(searchParams, { replace: true });
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  const refresh = () => loadChecksheets({ page, limit: rowsPerPage });
  // Used after any create/edit/delete/status-change action, so the stat cards never go stale.
  const refreshAll = () => { refresh(); loadStats(); };

  const openEdit = async (item: ChecksheetItem) => {
    setActionInProgress(true);
    try {
      const res = await apiService.getChecksheet(item.id!);
      setSelected(res.data);
      setEditDialogOpen(true);
    } catch (e) {
      console.error(e);
    } finally {
      setActionInProgress(false);
    }
  };

  const handleDelete = async (item: ChecksheetItem) => {
    if (!confirm('Delete this checksheet? This cannot be undone.')) return;
    setActionInProgress(true);
    try {
      await apiService.deleteChecksheet(item.id!);
      refreshAll();
    } catch (e: any) {
      alert(e?.response?.data?.detail || 'Unable to delete checksheet.');
      console.error(e);
    } finally { setActionInProgress(false); }
  };

  const handleSubmit = async (item: ChecksheetItem) => {
    if (!confirm('Submit this draft?')) return;
    setActionInProgress(true);
    try {
      await apiService.changeChecksheetStatus(item.id!, { status: 'SUBMITTED' });
      refreshAll();
    } catch (e: any) {
      alert(e?.response?.data?.detail || 'Unable to submit checksheet.');
      console.error(e);
    } finally { setActionInProgress(false); }
  };

  // The backend's status machine requires SUBMITTED checksheets to pass through UNDER_REVIEW
  // before APPROVED/REJECTED (VALID_STATUS_TRANSITIONS in checksheet_service.py) - there is no
  // separate "start review" action anywhere in this UI, so Approve/Reject silently drive both
  // steps as one action. Previously this second step was skipped entirely, so the backend
  // rejected the direct SUBMITTED->APPROVED/REJECTED request with a 400 that was never surfaced
  // to the user (see handleApprove/confirmReject's old bare `catch (e) { console.error(e); }`),
  // which is why the Dashboard appeared to do nothing after clicking Approve.
  const advanceToUnderReview = async (item: ChecksheetItem) => {
    if (item.status === 'SUBMITTED') {
      await apiService.changeChecksheetStatus(item.id!, { status: 'UNDER_REVIEW' });
    }
  };

  // No native confirm() here anymore - the Supervisor Review dialog (Module 29.8) that Approve is
  // now only ever reachable from already IS the "are you sure" step, since it requires actually
  // reviewing the checksheet's full content first.
  //
  // "Approve" no longer directly changes status - it advances to UNDER_REVIEW (as before) and then
  // opens the emBridge signing dialog. The actual APPROVED transition only ever happens inside
  // DigitalSignatureDialogV2's onSigned callback, once the checksheet has genuinely been digitally
  // signed.
  const handleApproveV2 = async (item: ChecksheetItem) => {
    // THE BRANCH. Read from the server-computed gate on the freshly-fetched detail, never from a
    // role or a guess: a SECTION_SIGNOFF checksheet is approved WITHOUT a signature, so the
    // signing dialog is not opened at all. Previously every Approve opened it, which is why a
    // Supervisor reached a certificate picker and then a 409.
    if (!approvalRequiresSignature(item)) {
      setApproveConfirmTarget(item);
      return;
    }
    setActionInProgress(true);
    try {
      await advanceToUnderReview(item);
      setSignTargetV2({ ...item, status: 'UNDER_REVIEW' });
      setSignDialogOpenV2(true);
    } catch (e: any) {
      // The backend refuses individual DSC on a section sign-off visit with an OBJECT detail
      // ({code, message}); apiErrorText surfaces that explanation instead of "[object Object]".
      // Reachable from a tab opened before the visit's mode was assigned, or a stale bundle.
      alert(apiErrorText(e?.response?.data?.detail, 'Unable to move checksheet to review.'));
      console.error(e);
    } finally { setActionInProgress(false); }
  };

  // The signed document is not read here - the page refetches instead - so the dialog's generic
  // result type is accepted as-is rather than being narrowed to a checksheet.
  /** Only reachable from the confirmation modal's own Approve button. */
  const confirmApproveWithoutSignature = async () => {
    const item = approveConfirmTarget;
    if (!item) return;
    setActionInProgress(true);
    try {
      // The ordinary status endpoint. For a SECTION_SIGNOFF visit it approves without a
      // signature and writes no digital_signatures row (see checksheet_service's APPROVED
      // branch); for anything else it refuses, which is why the gate above decides the route.
      await advanceToUnderReview(item);
      await apiService.changeChecksheetStatus(item.id!, { status: 'APPROVED' });
      setApproveConfirmTarget(null);
      closeReview();
      refreshAll();
    } catch (e: any) {
      alert(apiErrorText(e?.response?.data?.detail, 'Unable to approve checksheet.'));
      console.error(e);
    } finally { setActionInProgress(false); }
  };

  const handleSignedV2 = (_updated: unknown) => {
    setSignDialogOpenV2(false);
    setSignTargetV2(null);
    closeReview();
    refreshAll();
  };

  const closeSignDialogV2 = () => {
    setSignDialogOpenV2(false);
    setSignTargetV2(null);
  };

  const handleReject = (item: ChecksheetItem) => {
    setSelected(item);
    setRejectReason('');
    setRejectDialogOpen(true);
  };

  const confirmReject = async () => {
    if (!selected) return;
    if (!rejectReason || !rejectReason.trim()) { alert('Rejection reason is required'); return; }
    setActionInProgress(true);
    try {
      await advanceToUnderReview(selected);
      await apiService.changeChecksheetStatus(selected.id!, { status: 'REJECTED', rejection_reason: rejectReason });
      setRejectDialogOpen(false);
      closeReview();
      refreshAll();
    } catch (e: any) {
      alert(apiErrorText(e?.response?.data?.detail, 'Unable to reject checksheet.'));
      console.error(e);
    } finally { setActionInProgress(false); }
  };

  // Module 29.8: opens the read-only Supervisor Review dialog with the checksheet's full detail
  // (including values[] with Standard/Authority/Observation) - this is the only entry point to
  // Approve/Reject for a Supervisor now; there is no direct list-row shortcut anymore.
  const openReview = async (item: ChecksheetItem) => {
    setReviewDialogOpen(true);
    setReviewLoading(true);
    try {
      const res = await apiService.getChecksheet(item.id!);
      setReviewChecksheet(res.data);
    } catch (e) {
      console.error(e);
      alert('Unable to load checksheet for review.');
      setReviewDialogOpen(false);
    } finally {
      setReviewLoading(false);
    }
  };

  const closeReview = () => {
    setReviewDialogOpen(false);
    setReviewChecksheet(null);
  };

  const handleEditSaved = () => {
    setEditDialogOpen(false);
    setSelected(null);
    refreshAll();
  };

  const handleViewPdf = async (item: ChecksheetItem) => {
    if (!item.id) return;
    try {
      const res = await apiService.previewChecksheetPdf(item.id);
      const blobUrl = window.URL.createObjectURL(new Blob([res.data], { type: 'application/pdf' }));
      window.open(blobUrl, '_blank', 'noopener,noreferrer');
      setTimeout(() => window.URL.revokeObjectURL(blobUrl), 10000);
    } catch (e) {
      console.error(e);
    }
  };

  const handleDownloadPdf = async (item: ChecksheetItem) => {
    if (!item.id) return;
    try {
      const res = await apiService.downloadChecksheetPdf(item.id);
      const blob = new Blob([res.data], { type: 'application/pdf' });
      const link = document.createElement('a');
      link.href = window.URL.createObjectURL(blob);
      link.download = `checksheet_${item.id}.pdf`;
      link.click();
      window.URL.revokeObjectURL(link.href);
    } catch (e) {
      console.error(e);
    }
  };

  const handleRegeneratePdf = async (item: ChecksheetItem) => {
    if (!item.id) return;
    setActionInProgress(true);
    try {
      await apiService.generateChecksheetPdf(item.id);
      refresh();
    } catch (e) {
      console.error(e);
    } finally {
      setActionInProgress(false);
    }
  };

  // Clears every user-applied filter. Search is included now: it is no longer a separate
  // action with its own button, it is a filter like the others, so leaving it set while
  // "Clear Filters" claimed to have cleared them would be misleading.
  const handleClearFilters = () => {
    setSearch('');
    setStatusFilter('');
    setTechnicianFilter('');
    setLocoFilter('');
    setEquipmentFilter('');
    setScheduleFilter('');
    setSectionFilter('');
    setTemplateFilter('');
    setDateFrom('');
    setDateTo('');
    setPage(0);
  };

  // activeOnly is deliberately excluded: it is the page's default operational scope, not a
  // user-applied filter, so "Clear Filters" must not silently widen the view to full history.
  const filtersActive =
    search !== '' || statusFilter !== '' ||
    technicianFilter !== '' || locoFilter !== '' || equipmentFilter !== '' ||
    scheduleFilter !== '' || sectionFilter !== '' || templateFilter !== '' ||
    dateFrom !== '' || dateTo !== '';
  // TA/TB filtered to one locomotive and nothing else: an in-shed locomotive can be a valid option before
  // SHIFT has created any Test Before / Test After checksheet - say so rather than "no match".
  const tbtaLocoOnly = isTbtaLocoOnly({ view, loco: locoFilter, others: [search, statusFilter, technicianFilter,
    equipmentFilter, scheduleFilter, sectionFilter, templateFilter, dateFrom, dateTo] });

  const visitGroups = Array.from(items.reduce((groups, item) => {
    const key = item.shed_visit_id != null ? `visit:${item.shed_visit_id}` : `legacy:${item.id}`;
    if (!groups.has(key)) groups.set(key, { key, items: [] as ChecksheetItem[] });
    groups.get(key)!.items.push(item);
    return groups;
  }, new Map<string, { key: string; items: ChecksheetItem[] }>()).values());

  const renderChecksheetTable = (rows: ChecksheetItem[]) => (
                <Table size="small">
                  <TableHead>
                    <TableRow>
                      <TableCell>ID</TableCell>
                      <TableCell>Status</TableCell>
                      <TableCell>Locomotive</TableCell>
                      <TableCell>Schedule</TableCell>
                      <TableCell>Technician</TableCell>
                      <TableCell>Section</TableCell>
                      <TableCell>Equipment</TableCell>
                      <TableCell>Created</TableCell>
                      <TableCell>Actions</TableCell>
                    </TableRow>
                  </TableHead>
                  {loading ? (
                    <TableSkeleton rows={rowsPerPage > 10 ? 10 : rowsPerPage} columns={9} />
                  ) : rows.length === 0 ? (
                    <TableBody>
                      <TableRow>
                        <TableCell colSpan={9} sx={{ border: 0 }}>
                          {/* Production-reset phase (Part L): distinguish "nothing has been
                              recorded yet" from "your filters excluded everything", so a
                              freshly-reset system does not look broken. */}
                          <EmptyState
                            title={tbtaLocoOnly
                              ? 'No Test Before or Test After checksheets have been created for this locomotive.'
                              : filtersActive ? 'No checksheets match these filters.' : 'No checksheet activity yet.'}
                            message={
                              tbtaLocoOnly
                                ? 'They will appear here once SHIFT records Test Before or Test After for this visit.'
                                : filtersActive
                                ? 'Try widening the filters above.'
                                : activeOnly
                                  ? 'Data will appear after checksheets are submitted for active shed visits.'
                                  : 'No checksheets have been recorded yet.'
                            }
                          />
                        </TableCell>
                      </TableRow>
                    </TableBody>
                  ) : (
                  <TableBody>
                    {rows.map((item) => (
                      <TableRow key={item.id}>
                        <TableCell>{item.id}</TableCell>
                        <TableCell>
                          <Box>
                            <StatusChip status={item.status} label={item.digital_signature ? 'Digitally Signed' : undefined} />
                            {item.workflow_stage_type === 'TEST_AFTER' && item.ta_submission_provisional ? (
                              <Typography variant="caption" color="warning.main" display="block" sx={{ mt: 0.4 }}>
                                Submitted provisionally - SHIFT Supervisor revalidation after maintenance required
                              </Typography>
                            ) : item.workflow_stage_type === 'TEST_AFTER' && item.ta_recheck_required ? (
                              <Typography variant="caption" color="warning.main" display="block" sx={{ mt: 0.4 }}>
                                Provisional readings - SHIFT Supervisor recheck after maintenance required
                              </Typography>
                            ) : item.workflow_stage_type === 'TEST_AFTER' && item.ta_recheck_confirmed_at ? (
                              <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 0.4 }}>
                                Rechecked after maintenance · {formatIST(item.ta_recheck_confirmed_at)}
                              </Typography>
                            ) : null}
                            {item.digital_signature ? (
                              <Box sx={{ mt: 0.5 }}>
                                <SignatureBadge signature={item.digital_signature} />
                                <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 0.4 }}>
                                  {item.digital_signature.supervisor_name} · {formatIST(item.digital_signature.signing_timestamp)}
                                </Typography>
                              </Box>
                            ) : item.status === 'APPROVED' ? (
                              <Box sx={{ mt: 0.5 }}>
                                <LegacyApprovalBadge />
                              </Box>
                            ) : null}
                          </Box>
                        </TableCell>
                        <TableCell>{item.locomotive_number ?? '-'}</TableCell>
                        {/* Schedule is the checksheet's own shed-visit-derived value. A dash here
                            reads "Unscheduled" for a pre-reset legacy row, never a parsed template name. */}
                        <TableCell>{scheduleLabel(item.schedule_family, item.schedule_variant)}{item.workflow_stage_type === "TEST_BEFORE" ? " · Test Before" : item.workflow_stage_type === "TEST_AFTER" ? " · Test After" : ""}</TableCell>
                        <TableCell>{item.technician_name || item.technician_mobile}</TableCell>
                        <TableCell>{item.section_name ?? item.section_id}</TableCell>
                        <TableCell>{item.equipment_name ?? item.equipment_id}</TableCell>
                        <TableCell>{formatIST(item.created_at)}</TableCell>
                        <TableCell>
                          <Stack direction="row" spacing={1}>
                            {user?.role === 'Technician' && item.status === 'DRAFT' && (
                              <>
                                <IconButton size="small" onClick={() => openEdit(item)}><EditIcon /></IconButton>
                                <IconButton size="small" onClick={() => handleDelete(item)}><DeleteIcon /></IconButton>
                                <IconButton size="small" onClick={() => handleSubmit(item)}><SendIcon /></IconButton>
                              </>
                            )}
                            {user?.role === 'Supervisor' && !isPlanningUser(user) && (item.status === 'SUBMITTED' || item.status === 'UNDER_REVIEW') && (
                              <IconButton size="small" title="Review" onClick={() => openReview(item)}><VisibilityIcon /></IconButton>
                            )}
                            {user?.role === 'Admin' && (
                              <>
                                <IconButton size="small" onClick={() => openEdit(item)}><EditIcon /></IconButton>
                                {(item.status === 'DRAFT' || item.status === 'SUBMITTED' || item.status === 'UNDER_REVIEW') && (
                                  <IconButton size="small" onClick={() => handleDelete(item)}><DeleteIcon /></IconButton>
                                )}
                              </>
                            )}
                            {shouldOfferRecheck(item, canRecheckTestAfter) && (
                              <Button size="small" variant="outlined" color="warning" onClick={() => setRecheckTargetId(item.id ?? null)}>
                                Recheck
                              </Button>
                            )}
                            {shouldOfferRevalidate(item, canRecheckTestAfter) && (
                              <Button size="small" variant="text" color="warning" title="If maintenance changed after submission, re-confirm the readings"
                                onClick={() => setRevalidateTargetId(item.id ?? null)}>
                                Revalidate
                              </Button>
                            )}
                            {/* View/Download are available for every row regardless of status - the
                                backend generates the PDF on first request if one doesn't exist yet. */}
                            <IconButton size="small" title="View PDF" onClick={() => handleViewPdf(item)}><PictureAsPdfIcon /></IconButton>
                            <IconButton size="small" title="Download PDF" onClick={() => handleDownloadPdf(item)}><DownloadIcon /></IconButton>
                            {!isPlanningUser(user) && item.status === 'APPROVED' && (
                              <IconButton size="small" title="Regenerate PDF" onClick={() => handleRegeneratePdf(item)}><PictureAsPdfIcon /></IconButton>
                            )}
                          </Stack>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                  )}
                </Table>
  );

  return (
    <Box>
      <TestAfterRecheckDialog
        checksheetId={recheckTargetId}
        onClose={() => setRecheckTargetId(null)}
        onDone={() => { setRecheckTargetId(null); refreshAll(); }}
      />
      <TestAfterRecheckDialog
        mode="revalidate"
        checksheetId={revalidateTargetId}
        onClose={() => setRevalidateTargetId(null)}
        onDone={() => { setRevalidateTargetId(null); refreshAll(); }}
      />
      <Stack spacing={2.5}>
        <Paper sx={{ p: 3, borderRadius: 3 }}>
          <Typography variant="h4" fontWeight={700} mb={1}>Checksheet Dashboard</Typography>
          <Typography variant="body1" color="text.secondary">
            {view === 'tbta' ? 'Review Test Before and Test After checksheets. Approve Test Before, then approve and sign the combined TB/TA document after Test After.' : view !== 'all'
              ? 'Review each equipment checksheet, then digitally sign your section once all required checksheets are approved.'
              : activeOnly
                ? 'Checksheet work for locomotives currently in shed. Turn off "In shed now" to search full history.'
                : 'All checksheets, including locomotives that have left the shed.'}
          </Typography>

          {/* Minor Inspection is the day-to-day review surface, so it opens first. The full
              table is kept - it is still the only way to reach Major, TB/TA and history - but it
              is no longer where a Supervisor has to hunt for their section's Minor work. */}
          <ToggleButtonGroup
            size="small"
            exclusive
            value={view}
            onChange={(_event, next) => { if (next && allowedTabs.includes(next)) { setPage(0); setItems([]); setView(next); } }}
            sx={{ mt: 2 }}
          >
            {allowedTabs.includes('minor') && <ToggleButton value="minor">Minor Inspection</ToggleButton>}
            {allowedTabs.includes('major') && <ToggleButton value="major">TOH / IOH Inspection</ToggleButton>}
            {allowedTabs.includes('tbta') && <ToggleButton value="tbta">TA / TB</ToggleButton>}
            {allowedTabs.includes('all') && <ToggleButton value="all">All Checksheets</ToggleButton>}
          </ToggleButtonGroup>
        </Paper>

        {view === 'minor' && <MinorInspectionReview />}
        {view === 'major' && <MinorInspectionReview key="major" scheduleFamily="MAJOR" />}

        {(view === 'all' || view === 'tbta') && (
        <>
        {view === "all" && <Grid container spacing={2}>
          <Grid item xs={12} md={3}>
            <Paper sx={{ p: 2.5, height: '100%' }}>
              <Stack spacing={1.2}>
                <Typography variant="subtitle1" fontWeight={700}>Search</Typography>
                {/* No Search button: typing applies itself once the user pauses (debounced
                    above), and every dropdown/date applies on change. */}
                <TextField
                  fullWidth
                  size="small"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Search technician, work type, template"
                />
              </Stack>
            </Paper>
          </Grid>
          <Grid item xs={12} md={9}>
            <Grid container spacing={2}>
              <Grid item xs={6} sm={3}>
                <StatCard label="Draft" value={statusCounts.DRAFT} icon={DescriptionRoundedIcon} gradient={gradients.navy} glowColor={glow.primary} loading={statsLoading} />
              </Grid>
              <Grid item xs={6} sm={3}>
                <StatCard label="Submitted" value={statusCounts.SUBMITTED} icon={SendRoundedIcon} gradient={gradients.primary} glowColor={glow.primary} loading={statsLoading} />
              </Grid>
              <Grid item xs={6} sm={3}>
                <StatCard label="Approved" value={statusCounts.APPROVED} icon={CheckCircleRoundedIcon} gradient={gradients.success} glowColor={glow.success} loading={statsLoading} />
              </Grid>
              <Grid item xs={6} sm={3}>
                <StatCard label="Rejected" value={statusCounts.REJECTED} icon={CancelRoundedIcon} gradient={gradients.error} glowColor={glow.error} loading={statsLoading} />
              </Grid>
            </Grid>
          </Grid>
        </Grid>}

        <Paper sx={{ p: 2 }}>
          <Stack spacing={2}>
            <Stack direction="row" spacing={2} alignItems="center" flexWrap="wrap" useFlexGap>
              <FormControl sx={{ minWidth: 160 }}>
                <InputLabel>Status</InputLabel>
                <Select value={statusFilter} label="Status" onChange={(e) => { setStatusFilter(e.target.value as string); setPage(0); }}>
                  <MenuItem value="">All</MenuItem>
                  <MenuItem value="DRAFT">Draft</MenuItem>
                  <MenuItem value="SUBMITTED">Submitted</MenuItem>
                  <MenuItem value="UNDER_REVIEW">Under Review</MenuItem>
                  <MenuItem value="APPROVED">Approved</MenuItem>
                  <MenuItem value="REJECTED">Rejected</MenuItem>
                </Select>
              </FormControl>

              <FormControl sx={{ minWidth: 180 }}>
                <InputLabel>Technician</InputLabel>
                <Select value={technicianFilter} label="Technician" onChange={(e) => { setTechnicianFilter(e.target.value as string); setPage(0); }}>
                  <MenuItem value="">All</MenuItem>
                  {filterOptions.technicians.map((t) => (
                    <MenuItem key={t.technician_mobile} value={t.technician_mobile}>
                      {t.technician_name || t.technician_mobile}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>

              <FormControl sx={{ minWidth: 160 }}>
                <InputLabel>Loco Number</InputLabel>
                <Select value={locoFilter} label="Loco Number" onChange={(e) => { setLocoFilter(e.target.value as string); setPage(0); }}>
                  <MenuItem value="">All</MenuItem>
                  {filterOptions.loco_numbers.map((n) => (
                    <MenuItem key={n} value={n}>{n}</MenuItem>
                  ))}
                </Select>
              </FormControl>

              <FormControl sx={{ minWidth: 180 }}>
                <InputLabel>Equipment</InputLabel>
                <Select value={equipmentFilter} label="Equipment" onChange={(e) => { setEquipmentFilter(e.target.value as string); setPage(0); }}>
                  <MenuItem value="">All</MenuItem>
                  {filterOptions.equipment.map((eq) => (
                    <MenuItem key={eq.equipment_id} value={String(eq.equipment_id)}>{eq.equipment_name}</MenuItem>
                  ))}
                </Select>
              </FormControl>

              <FormControl sx={{ minWidth: 150 }}>
                <InputLabel>Schedule</InputLabel>
                <Select value={scheduleFilter} label="Schedule" onChange={(e) => { setScheduleFilter(e.target.value as string); setPage(0); }}>
                  <MenuItem value="">All</MenuItem>
                  {ALL_SCHEDULE_VARIANTS.map((variant) => <MenuItem key={variant} value={variant}>{variant}</MenuItem>)}
                </Select>
              </FormControl>

              <FormControl sx={{ minWidth: 160 }}>
                <InputLabel>Section</InputLabel>
                <Select value={sectionFilter} label="Section" onChange={(e) => { setSectionFilter(e.target.value as number | ''); setPage(0); }}>
                  <MenuItem value="">All</MenuItem>
                  {sections.map((sec) => <MenuItem key={sec.id} value={sec.id}>{sec.name}</MenuItem>)}
                </Select>
              </FormControl>

              <FormControl sx={{ minWidth: 200 }}>
                <InputLabel>Template</InputLabel>
                <Select value={templateFilter} label="Template" onChange={(e) => { setTemplateFilter(e.target.value as number | ''); setPage(0); }}>
                  <MenuItem value="">All</MenuItem>
                  {templates.map((tpl) => <MenuItem key={tpl.id} value={tpl.id}>{tpl.template_name}</MenuItem>)}
                </Select>
              </FormControl>

              <TextField
                size="small" label="From" type="date" InputLabelProps={{ shrink: true }}
                value={dateFrom} onChange={(e) => { setDateFrom(e.target.value); setPage(0); }}
              />
              <TextField
                size="small" label="To" type="date" InputLabelProps={{ shrink: true }}
                value={dateTo} onChange={(e) => { setDateTo(e.target.value); setPage(0); }}
              />

              <FormControlLabel
                control={<Switch checked={activeOnly} onChange={(e: React.ChangeEvent<HTMLInputElement>) => { setActiveOnly(e.target.checked); setPage(0); }} />}
                label="In shed now"
              />

              <Button variant="outlined" disabled={!filtersActive} onClick={handleClearFilters}>Clear Filters</Button>
            </Stack>

            <>
                {view === 'tbta' && !loading && items.length > 0 ? visitGroups.map((group) => (
                  <Accordion key={group.key} disableGutters sx={{ mb: 1.5, borderRadius: 2, '&:before': { display: 'none' } }}>
                    <AccordionSummary expandIcon={<ExpandMoreIcon />}>
                      <Stack spacing={0.5}>
                        <Typography fontWeight={700}>{group.items[0].locomotive_number ?? 'Unknown locomotive'} — {group.items[0].locomotive_type ?? ''} — {scheduleLabel(group.items[0].schedule_family, group.items[0].schedule_variant)}</Typography>
                        <Typography variant="caption" color="text.secondary">
                          TA / TB · Visit {group.items[0].shed_visit_id ?? 'not recorded'} · {group.items.length} checksheets · {group.items.filter(item => item.status === 'APPROVED').length} approved
                        </Typography>
                      </Stack>
                    </AccordionSummary>
                    <AccordionDetails sx={{ overflowX: 'auto' }}>
                      {['TEST_BEFORE', 'TEST_AFTER'].map(stage => {
                        const stageItems = group.items.filter(item => item.workflow_stage_type === stage);
                        return stageItems.length > 0 && <Box key={stage} sx={{ mb: 2 }}>
                          <Typography fontWeight={700} sx={{ mb: 1 }}>{stage === 'TEST_BEFORE' ? 'Test Before' : 'Test After'}</Typography>
                          {renderChecksheetTable(stageItems)}
                        </Box>;
                      })}
                    </AccordionDetails>
                  </Accordion>
                )) : renderChecksheetTable(items)}

                <TablePagination labelRowsPerPage={view === "tbta" ? "Locomotive visits per page:" : "Rows per page:"} component="div" count={total} page={page} onPageChange={(_, p) => setPage(p)} rowsPerPage={rowsPerPage} onRowsPerPageChange={(e) => { setRowsPerPage(Number(e.target.value)); setPage(0); }} />
              </>
          </Stack>
        </Paper>
        </>
        )}

        <Dialog open={editDialogOpen} fullWidth maxWidth="md" onClose={() => setEditDialogOpen(false)}>
          <DialogTitle>Edit Checksheet</DialogTitle>
          <DialogContent>
            {selected ? <ChecksheetsForm currentUser={user} initial={selected} onSaved={handleEditSaved} /> : <CircularProgress />}
          </DialogContent>
          <DialogActions>
            <Button onClick={() => setEditDialogOpen(false)}>Close</Button>
          </DialogActions>
        </Dialog>

        <Dialog open={rejectDialogOpen} onClose={() => setRejectDialogOpen(false)}>
          <DialogTitle>Reject Checksheet</DialogTitle>
          <DialogContent>
            <TextField fullWidth multiline minRows={3} value={rejectReason} onChange={(e) => setRejectReason(e.target.value)} placeholder="Enter rejection reason" />
          </DialogContent>
          <DialogActions>
            <Button onClick={() => setRejectDialogOpen(false)}>Cancel</Button>
            <Button variant="contained" onClick={confirmReject}>Reject</Button>
          </DialogActions>
        </Dialog>

        {/* Approval confirmation for a section-sign-off checksheet. Deliberately NOT one click,
            and deliberately explicit that no signature is involved - a Supervisor used to reach a
            certificate picker here, which taught the wrong thing about what Approve means. The
            API is called only from this dialog's own Approve button. */}
        <Dialog
          open={approveConfirmTarget !== null}
          onClose={() => setApproveConfirmTarget(null)}
          fullWidth
          maxWidth="sm"
        >
          <DialogTitle>Approve checksheet?</DialogTitle>
          <DialogContent dividers>
            <Typography variant="body2" sx={{ mb: 2 }}>
              {approveConfirmTarget?.signoff_mode === 'TBTA_PAIRED' ? TBTA_APPROVAL_NOTICE : APPROVE_WITHOUT_SIGNATURE_CONFIRMATION}
            </Typography>
            <Grid container spacing={1.5}>
              {([
                ['Locomotive', approveConfirmTarget?.locomotive_number],
                ['Schedule', approveConfirmTarget?.schedule_variant],
                ['Section', approveConfirmTarget?.section_name],
                ['Equipment', approveConfirmTarget?.minor_inspection_equipment_label
                  ?? approveConfirmTarget?.equipment_name],
                ['Checksheet', approveConfirmTarget?.id ? `#${approveConfirmTarget.id}` : null]
              ] as [string, string | number | null | undefined][]).map(([label, value]) => (
                <Grid item xs={12} sm={6} key={label}>
                  <Typography variant="caption" color="text.secondary">{label}</Typography>
                  <Typography variant="body2" fontWeight={600}>{value || '-'}</Typography>
                </Grid>
              ))}
            </Grid>
          </DialogContent>
          <DialogActions>
            <Button onClick={() => setApproveConfirmTarget(null)} disabled={actionInProgress}>
              Cancel
            </Button>
            <Button
              variant="contained"
              onClick={confirmApproveWithoutSignature}
              disabled={actionInProgress}
            >
              Approve checksheet
            </Button>
          </DialogActions>
        </Dialog>

        <ChecksheetReviewDialog
          open={reviewDialogOpen}
          checksheet={reviewChecksheet}
          loading={reviewLoading}
          actionInProgress={actionInProgress}
          onClose={closeReview}
          onReject={() => reviewChecksheet && handleReject(reviewChecksheet)}
          onApproveV2={() => reviewChecksheet && handleApproveV2(reviewChecksheet)}
        />

        <DigitalSignatureDialogV2
          open={signDialogOpenV2}
          checksheet={signTargetV2}
          onClose={closeSignDialogV2}
          onSigned={handleSignedV2}
        />
      </Stack>
    </Box>
  );
}
