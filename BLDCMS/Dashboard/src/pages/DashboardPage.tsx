import { Suspense, lazy, useEffect, useMemo, useState } from 'react';
import {
  Alert,
  Avatar,
  Box,
  Button,
  Chip,
  Divider,
  FormControl,
  FormControlLabel,
  Grid,
  InputLabel,
  List,
  ListItem,
  ListItemAvatar,
  ListItemText,
  MenuItem,
  Paper,
  Select,
  Stack,
  Switch,
  TextField,
  Typography,
  type SelectChangeEvent
} from '@mui/material';
import {
  Cancel,
  CheckCircle,
  Engineering,
  EditNote,
  GridOn,
  HourglassTop,
  LocalShipping,
  NoteAdd,
  PictureAsPdf,
  PrecisionManufacturing,
  Send,
  SupervisorAccount,
  TableRows,
  Today,
  Verified
} from '@mui/icons-material';
import { apiService } from '../services/apiService';
import { useAuth } from '../contexts/AuthContext';
import { canViewUserDirectory } from '../utils/sectionCapability';
import { describeFailedLookups, settleLookups } from '../utils/filterLookups';
import { OperationsDashboardButton } from '../components/OperationsDashboardButton';
import { downloadBlob } from '../utils/downloadBlob';
import { formatIST, formatISTWithSeconds } from '../utils/formatDate';
import { ALL_SCHEDULE_VARIANTS, familyForVariant, scheduleLabel } from '../utils/schedule';
import { gradients, glow } from '../theme/palette';
import StatCard from '../components/common/StatCard';
import EmptyState from '../components/common/EmptyState';
import ErrorState from '../components/common/ErrorState';
import type {
  ChecksheetAnalyticsSummary,
  EquipmentItem,
  LocomotiveItem,
  RecentActivityItem,
  SectionItem,
  UserListItem
} from '../types';

const DashboardCharts = lazy(() => import('../components/DashboardCharts'));

interface Filters {
  dateFrom: string;
  dateTo: string;
  sectionId: number | '';
  equipmentId: number | '';
  technology: string;
  locomotiveType: string;
  supervisorId: number | '';
  // Production-reset phase operational dimensions.
  locomotiveId: number | '';
  scheduleVariant: string;
  technicianMobile: string;
  status: string;
  activeOnly: boolean;
}

const EMPTY_FILTERS: Filters = {
  dateFrom: '',
  dateTo: '',
  sectionId: '',
  equipmentId: '',
  technology: '',
  locomotiveType: '',
  supervisorId: '',
  locomotiveId: '',
  scheduleVariant: '',
  technicianMobile: '',
  status: '',
  activeOnly: false
};

function buildSummaryRows(summary: ChecksheetAnalyticsSummary) {
  return [
    ['Total Locomotives', summary.total_locomotives],
    ['Total Equipment', summary.total_equipment],
    ['Total Technicians', summary.total_technicians],
    ['Total Supervisors', summary.total_supervisors],
    ["Today's Submitted Checksheets", summary.today_submitted],
    ['Pending Reviews', summary.pending_review],
    ['Digitally Signed', summary.signed],
    ['Rejected', summary.rejected],
    ['Needs Correction', summary.needs_correction]
  ] as const;
}

function eventLabel(item: RecentActivityItem): string {
  const actor = item.actor_name ? `${item.actor_name}${item.actor_role ? ` (${item.actor_role})` : ''}` : 'Someone';
  switch (item.event) {
    case 'SUBMITTED':
      return `${actor} submitted checksheet #${item.checksheet_id}`;
    case 'APPROVED':
      return `${actor} digitally signed checksheet #${item.checksheet_id}`;
    case 'REJECTED':
      return `${actor} rejected checksheet #${item.checksheet_id}`;
    default:
      return `Checksheet #${item.checksheet_id} was created`;
  }
}

function eventIcon(event: RecentActivityItem['event']) {
  switch (event) {
    case 'SUBMITTED':
      return <Send fontSize="small" />;
    case 'APPROVED':
      return <CheckCircle fontSize="small" />;
    case 'REJECTED':
      return <Cancel fontSize="small" />;
    default:
      return <NoteAdd fontSize="small" />;
  }
}

export default function DashboardPage() {
  const { user } = useAuth();
  // The backend enforces this unconditionally regardless of what section_id is sent (Module
  // 27.5) - hidden rather than merely disabled, since it would otherwise silently have no effect.
  const isSupervisor = user?.role === 'Supervisor';

  const [summary, setSummary] = useState<ChecksheetAnalyticsSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [exporting, setExporting] = useState<'pdf' | 'excel' | 'csv' | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);

  const [sections, setSections] = useState<SectionItem[]>([]);
  const [equipment, setEquipment] = useState<EquipmentItem[]>([]);
  const [locomotives, setLocomotives] = useState<LocomotiveItem[]>([]);
  const [supervisors, setSupervisors] = useState<UserListItem[]>([]);

  const [filters, setFilters] = useState<Filters>(EMPTY_FILTERS);
  const [appliedFilters, setAppliedFilters] = useState<Filters>(EMPTY_FILTERS);

  // The user directory is Admin / planning-section only (backend require_users_view): a
  // maintenance Supervisor gets no Supervisor filter, and the directory is never requested for one.
  const mayListUsers = canViewUserDirectory(user);
  const [failedLookups, setFailedLookups] = useState<string[]>([]);
  const [lookupAttempt, setLookupAttempt] = useState(0);

  useEffect(() => {
    let mounted = true;
    // Each lookup settles on its own: one failure keeps the others' options and is named in a
    // notice, instead of silently emptying every picker. The analytics summary loads separately.
    settleLookups<{ sections: SectionItem[]; equipment: EquipmentItem[]; locomotives: LocomotiveItem[]; supervisors: UserListItem[] }>({
      sections: () => apiService.getSections().then((res) => res.data || []),
      equipment: () => apiService.getEquipment().then((res) => res.data || []),
      locomotives: () => apiService.getLocomotives().then((res) => res.data || []),
      supervisors: mayListUsers
        ? () => apiService.getUsers({ skip: 0, limit: 1000, role: 'Supervisor' }).then((res) => res.data.items || [])
        : undefined
    }).then(({ results, failed }) => {
      if (!mounted) return;
      if (results.sections) setSections(results.sections);
      if (results.equipment) setEquipment(results.equipment);
      if (results.locomotives) setLocomotives(results.locomotives);
      if (results.supervisors) setSupervisors(results.supervisors);
      const labels = { sections: 'Sections', equipment: 'Equipment', locomotives: 'Locomotives', supervisors: 'Supervisors' };
      setFailedLookups(failed.map((key) => labels[key]));
    });
    return () => {
      mounted = false;
    };
  }, [mayListUsers, lookupAttempt]);

  const technologyOptions = useMemo(
    () => Array.from(new Set(locomotives.map((l) => l.technology).filter((v): v is string => !!v))).sort(),
    [locomotives]
  );
  const locomotiveTypeOptions = useMemo(
    () => Array.from(new Set(locomotives.map((l) => l.loco_model).filter((v): v is string => !!v))).sort(),
    [locomotives]
  );

  /**
   * What the "Checksheets by Equipment" chart is currently scoped to. An equipment tally with no
   * locomotive/schedule context is exactly the disconnected number this phase removes, so the
   * chart always states its context rather than presenting a bare count.
   */
  const equipmentScope = useMemo(() => {
    const parts: string[] = [];
    if (appliedFilters.locomotiveId) {
      parts.push(`loco ${locomotives.find((l) => l.id === appliedFilters.locomotiveId)?.loco_number ?? appliedFilters.locomotiveId}`);
    }
    if (appliedFilters.scheduleVariant) parts.push(`schedule ${appliedFilters.scheduleVariant}`);
    if (appliedFilters.sectionId) {
      parts.push(`section ${sections.find((sec) => sec.id === appliedFilters.sectionId)?.name ?? appliedFilters.sectionId}`);
    }
    if (appliedFilters.activeOnly) parts.push('in-shed work only');
    return parts.length
      ? `Scoped to ${parts.join(', ')}.`
      : 'Across all locomotives and schedules - filter by locomotive or schedule for an operational reading.';
  }, [appliedFilters, locomotives, sections]);

  const buildParams = (source: Filters) => {
    const params: Record<string, unknown> = {};
    if (source.dateFrom) params.date_from = source.dateFrom;
    if (source.dateTo) params.date_to = source.dateTo;
    if (source.sectionId) params.section_id = source.sectionId;
    if (source.equipmentId) params.equipment_id = source.equipmentId;
    if (source.technology) params.technology = source.technology;
    if (source.locomotiveType) params.locomotive_type = source.locomotiveType;
    if (source.supervisorId) params.supervisor_id = source.supervisorId;
    if (source.locomotiveId) params.locomotive_id = source.locomotiveId;
    if (source.scheduleVariant) {
      // Schedule is an authoritative shed-visit value; the family is implied by the variant
      // rather than asked for separately, so the two can never be sent contradicting each other.
      params.schedule_variant = source.scheduleVariant;
      const family = familyForVariant(source.scheduleVariant);
      if (family) params.schedule_family = family;
    }
    if (source.technicianMobile) params.technician_mobile = source.technicianMobile;
    if (source.status) params.status = source.status;
    if (source.activeOnly) params.active_only = true;
    return params;
  };

  const loadSummary = async (source: Filters) => {
    setLoading(true);
    setError(null);
    try {
      const response = await apiService.getChecksheetAnalytics(buildParams(source));
      setSummary(response.data);
    } catch {
      setError('Unable to load dashboard analytics.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadSummary(EMPTY_FILTERS);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const applyFilters = () => {
    setAppliedFilters(filters);
    loadSummary(filters);
  };

  const resetFilters = () => {
    setFilters(EMPTY_FILTERS);
    setAppliedFilters(EMPTY_FILTERS);
    loadSummary(EMPTY_FILTERS);
  };

  // Module 33: the 7 primary KPI cards named by the redesign spec, each backed by an existing
  // analytics field (no backend/business-logic changes) - "Active Technicians"/"Active
  // Supervisors" reuse the pre-existing total_technicians/total_supervisors counts, since the
  // analytics endpoint has never filtered those by is_active or login state.
  const primaryCards = summary
    ? [
        { label: 'Pending', value: summary.pending_review, icon: HourglassTop, gradient: gradients.warning, glowColor: glow.warning },
        { label: 'Submitted', value: summary.status_distribution.SUBMITTED, icon: Send, gradient: gradients.primary, glowColor: glow.primary },
        { label: 'Approved', value: summary.signed, icon: Verified, gradient: gradients.success, glowColor: glow.success },
        { label: 'Rejected', value: summary.rejected, icon: Cancel, gradient: gradients.error, glowColor: glow.error },
        { label: "Today's Checksheets", value: summary.today_submitted, icon: Today, gradient: gradients.purple, glowColor: glow.purple },
        { label: 'Active Technicians', value: summary.total_technicians, icon: Engineering, gradient: gradients.primary, glowColor: glow.cyan },
        { label: 'Active Supervisors', value: summary.total_supervisors, icon: SupervisorAccount, gradient: gradients.purple, glowColor: glow.purple }
      ]
    : [];

  // Secondary metrics retained from the original 9-card set that aren't part of the module's
  // named 7 - shown as a smaller supplementary row so no existing data disappears from the page.
  const secondaryCards = summary
    ? [
        { label: 'Total Locomotives', value: summary.total_locomotives, icon: LocalShipping, gradient: gradients.navy, glowColor: glow.primary },
        { label: 'Total Equipment', value: summary.total_equipment, icon: PrecisionManufacturing, gradient: gradients.navy, glowColor: glow.cyan },
        { label: 'Needs Correction', value: summary.needs_correction, icon: EditNote, gradient: gradients.warning, glowColor: glow.warning }
      ]
    : [];

  const exportCsv = () => {
    if (!summary) return;
    setExportError(null);
    const lines: string[] = ['Dashboard Analytics Summary', `Generated,"${formatISTWithSeconds(new Date().toISOString())}"`, ''];
    lines.push('Metric,Value');
    buildSummaryRows(summary).forEach(([label, value]) => lines.push(`"${label}",${value}`));
    lines.push('', 'Daily Trend (last 30 days)', 'Date,Count');
    summary.daily_trend.forEach((point) => lines.push(`${point.date},${point.count}`));
    lines.push('', 'By Section', 'Section,Count');
    summary.by_section.forEach((row) => lines.push(`"${(row.section_name ?? 'Unknown').replace(/"/g, '""')}",${row.count}`));
    lines.push('', 'By Equipment', 'Equipment,Count');
    summary.by_equipment.forEach((row) => lines.push(`"${(row.equipment_name ?? 'Unknown').replace(/"/g, '""')}",${row.count}`));
    lines.push(
      '',
      'Status Distribution',
      'Status,Count',
      `Submitted,${summary.status_distribution.SUBMITTED}`,
      `Under Review,${summary.status_distribution.UNDER_REVIEW}`,
      `Signed,${summary.status_distribution.APPROVED}`,
      `Rejected,${summary.status_distribution.REJECTED}`,
      `Needs Correction,${summary.needs_correction}`
    );

    const blob = new Blob([lines.join('\n')], { type: 'text/csv' });
    downloadBlob(blob, `dashboard_analytics_${Date.now()}.csv`);
  };

  const exportExcel = async () => {
    if (!summary) return;
    setExporting('excel');
    setExportError(null);
    try {
      const XLSX = await import('xlsx');
      const workbook = XLSX.utils.book_new();

      const summarySheet = XLSX.utils.json_to_sheet(
        buildSummaryRows(summary).map(([Metric, Value]) => ({ Metric, Value }))
      );
      XLSX.utils.book_append_sheet(workbook, summarySheet, 'Summary');

      const trendSheet = XLSX.utils.json_to_sheet(summary.daily_trend.map((p) => ({ Date: p.date, Count: p.count })));
      XLSX.utils.book_append_sheet(workbook, trendSheet, 'Daily Trend');

      const sectionSheet = XLSX.utils.json_to_sheet(
        summary.by_section.map((row) => ({ Section: row.section_name ?? 'Unknown', Count: row.count }))
      );
      XLSX.utils.book_append_sheet(workbook, sectionSheet, 'By Section');

      const equipmentSheet = XLSX.utils.json_to_sheet(
        summary.by_equipment.map((row) => ({ Equipment: row.equipment_name ?? 'Unknown', Count: row.count }))
      );
      XLSX.utils.book_append_sheet(workbook, equipmentSheet, 'By Equipment');

      const statusSheet = XLSX.utils.json_to_sheet([
        { Status: 'Submitted', Count: summary.status_distribution.SUBMITTED },
        { Status: 'Under Review', Count: summary.status_distribution.UNDER_REVIEW },
        { Status: 'Signed', Count: summary.status_distribution.APPROVED },
        { Status: 'Rejected', Count: summary.status_distribution.REJECTED },
        { Status: 'Needs Correction', Count: summary.needs_correction }
      ]);
      XLSX.utils.book_append_sheet(workbook, statusSheet, 'Status Distribution');

      XLSX.writeFile(workbook, `dashboard_analytics_${Date.now()}.xlsx`);
    } catch {
      setExportError('Unable to export Excel workbook.');
    } finally {
      setExporting(null);
    }
  };

  const exportPdf = async () => {
    setExporting('pdf');
    setExportError(null);
    try {
      const response = await apiService.exportReportPdf(buildParams(appliedFilters));
      downloadBlob(new Blob([response.data], { type: 'application/pdf' }), 'checksheets_report.pdf');
    } catch {
      setExportError('Unable to export PDF report.');
    } finally {
      setExporting(null);
    }
  };

  return (
    <Box>
      <Stack spacing={2.5}>
        <Paper sx={{ p: 3, borderRadius: 3 }}>
          <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2} alignItems={{ xs: 'flex-start', sm: 'flex-start' }} justifyContent="space-between">
            <Box>
              <Typography variant="h4" fontWeight={700} mb={1}>Dashboard Analytics</Typography>
              <Typography variant="body1" color="text.secondary">Workshop activity at a glance.</Typography>
            </Box>
            {/* Top-right: one click through to the Operations Dashboard as the same person. */}
            <OperationsDashboardButton />
          </Stack>
        </Paper>

        <Paper sx={{ p: 2.5 }}>
          <Stack spacing={2}>
            <Typography variant="subtitle1" fontWeight={700}>Filters</Typography>
            {failedLookups.length > 0 && (
              <Alert
                severity="warning"
                action={<Button color="inherit" size="small" onClick={() => setLookupAttempt((n) => n + 1)}>Retry</Button>}
              >
                Couldn&apos;t load the {describeFailedLookups(failedLookups)} filter options. Those filters have no choices until they load.
              </Alert>
            )}
            <Grid container spacing={2}>
              <Grid item xs={12} sm={6} md={3}>
                <TextField
                  label="From"
                  type="date"
                  fullWidth
                  InputLabelProps={{ shrink: true }}
                  value={filters.dateFrom}
                  onChange={(e) => setFilters((prev) => ({ ...prev, dateFrom: e.target.value }))}
                />
              </Grid>
              <Grid item xs={12} sm={6} md={3}>
                <TextField
                  label="To"
                  type="date"
                  fullWidth
                  InputLabelProps={{ shrink: true }}
                  value={filters.dateTo}
                  onChange={(e) => setFilters((prev) => ({ ...prev, dateTo: e.target.value }))}
                />
              </Grid>
              {isSupervisor ? null : (
                <Grid item xs={12} sm={6} md={3}>
                  <FormControl fullWidth>
                    <InputLabel>Section</InputLabel>
                    <Select
                      label="Section"
                      value={filters.sectionId}
                      onChange={(e: SelectChangeEvent<number | ''>) => setFilters((prev) => ({ ...prev, sectionId: e.target.value as number | '' }))}
                    >
                      <MenuItem value="">All</MenuItem>
                      {sections.map((s) => <MenuItem key={s.id} value={s.id}>{s.name}</MenuItem>)}
                    </Select>
                  </FormControl>
                </Grid>
              )}
              <Grid item xs={12} sm={6} md={3}>
                <FormControl fullWidth>
                  <InputLabel>Equipment</InputLabel>
                  <Select
                    label="Equipment"
                    value={filters.equipmentId}
                    onChange={(e: SelectChangeEvent<number | ''>) => setFilters((prev) => ({ ...prev, equipmentId: e.target.value as number | '' }))}
                  >
                    <MenuItem value="">All</MenuItem>
                    {equipment.map((eq) => <MenuItem key={eq.id} value={eq.id}>{eq.equipment_name}</MenuItem>)}
                  </Select>
                </FormControl>
              </Grid>
              <Grid item xs={12} sm={6} md={3}>
                <FormControl fullWidth>
                  <InputLabel>Technology</InputLabel>
                  <Select
                    label="Technology"
                    value={filters.technology}
                    onChange={(e: SelectChangeEvent<string>) => setFilters((prev) => ({ ...prev, technology: e.target.value }))}
                  >
                    <MenuItem value="">All</MenuItem>
                    {technologyOptions.map((t) => <MenuItem key={t} value={t}>{t}</MenuItem>)}
                  </Select>
                </FormControl>
              </Grid>
              <Grid item xs={12} sm={6} md={3}>
                <FormControl fullWidth>
                  <InputLabel>Locomotive Type</InputLabel>
                  <Select
                    label="Locomotive Type"
                    value={filters.locomotiveType}
                    onChange={(e: SelectChangeEvent<string>) => setFilters((prev) => ({ ...prev, locomotiveType: e.target.value }))}
                  >
                    <MenuItem value="">All</MenuItem>
                    {locomotiveTypeOptions.map((t) => <MenuItem key={t} value={t}>{t}</MenuItem>)}
                  </Select>
                </FormControl>
              </Grid>
              {mayListUsers && (
              <Grid item xs={12} sm={6} md={3}>
                <FormControl fullWidth>
                  <InputLabel>Supervisor</InputLabel>
                  <Select
                    label="Supervisor"
                    value={filters.supervisorId}
                    onChange={(e: SelectChangeEvent<number | ''>) => setFilters((prev) => ({ ...prev, supervisorId: e.target.value as number | '' }))}
                  >
                    <MenuItem value="">All</MenuItem>
                    {supervisors.map((s) => <MenuItem key={s.id} value={s.id}>{s.name}</MenuItem>)}
                  </Select>
                </FormControl>
              </Grid>
              )}
              <Grid item xs={12} sm={6} md={3}>
                <FormControl fullWidth>
                  <InputLabel>Locomotive</InputLabel>
                  <Select
                    label="Locomotive"
                    value={filters.locomotiveId}
                    onChange={(e: SelectChangeEvent<number | ''>) => setFilters((prev) => ({ ...prev, locomotiveId: e.target.value as number | '' }))}
                  >
                    <MenuItem value="">All</MenuItem>
                    {locomotives.map((l) => <MenuItem key={l.id} value={l.id}>{l.loco_number}</MenuItem>)}
                  </Select>
                </FormControl>
              </Grid>
              <Grid item xs={12} sm={6} md={3}>
                <FormControl fullWidth>
                  <InputLabel>Schedule</InputLabel>
                  <Select
                    label="Schedule"
                    value={filters.scheduleVariant}
                    onChange={(e: SelectChangeEvent<string>) => setFilters((prev) => ({ ...prev, scheduleVariant: e.target.value }))}
                  >
                    <MenuItem value="">All</MenuItem>
                    {ALL_SCHEDULE_VARIANTS.map((variant) => <MenuItem key={variant} value={variant}>{variant}</MenuItem>)}
                  </Select>
                </FormControl>
              </Grid>
              <Grid item xs={12} sm={6} md={3}>
                <FormControl fullWidth>
                  <InputLabel>Status</InputLabel>
                  <Select
                    label="Status"
                    value={filters.status}
                    onChange={(e: SelectChangeEvent<string>) => setFilters((prev) => ({ ...prev, status: e.target.value }))}
                  >
                    <MenuItem value="">All</MenuItem>
                    <MenuItem value="DRAFT">Draft</MenuItem>
                    <MenuItem value="SUBMITTED">Submitted</MenuItem>
                    <MenuItem value="UNDER_REVIEW">Under Review</MenuItem>
                    <MenuItem value="APPROVED">Approved</MenuItem>
                    <MenuItem value="REJECTED">Rejected</MenuItem>
                  </Select>
                </FormControl>
              </Grid>
              <Grid item xs={12} sm={6} md={3}>
                <FormControlLabel
                  control={
                    <Switch
                      checked={filters.activeOnly}
                      onChange={(e) => setFilters((prev) => ({ ...prev, activeOnly: e.target.checked }))}
                    />
                  }
                  label="Active shed work only"
                />
              </Grid>
            </Grid>

            <Stack direction="row" spacing={1.5} flexWrap="wrap" useFlexGap alignItems="center">
              <Button variant="contained" onClick={applyFilters} disabled={loading}>Apply Filters</Button>
              <Button variant="text" onClick={resetFilters} disabled={loading}>Reset</Button>
              <Box sx={{ flexGrow: 1 }} />
              <Button
                variant="outlined"
                startIcon={<PictureAsPdf />}
                onClick={exportPdf}
                disabled={!summary || exporting !== null}
              >
                {exporting === 'pdf' ? 'Exporting...' : 'Export PDF'}
              </Button>
              <Button
                variant="outlined"
                startIcon={<GridOn />}
                onClick={exportExcel}
                disabled={!summary || exporting !== null}
              >
                {exporting === 'excel' ? 'Exporting...' : 'Export Excel'}
              </Button>
              <Button
                variant="outlined"
                startIcon={<TableRows />}
                onClick={exportCsv}
                disabled={!summary || exporting !== null}
              >
                Export CSV
              </Button>
            </Stack>
            {exportError ? <Alert severity="error" onClose={() => setExportError(null)}>{exportError}</Alert> : null}
          </Stack>
        </Paper>

        {error ? (
          <Paper sx={{ p: 0 }}>
            <ErrorState message={error} onRetry={() => loadSummary(appliedFilters)} />
          </Paper>
        ) : null}

        {loading && !summary ? (
          <Grid container spacing={2.5}>
            {Array.from({ length: 7 }).map((_, i) => (
              <Grid item xs={12} sm={6} md={3} key={i}>
                <StatCard label="" value={0} icon={HourglassTop} gradient={gradients.navy} glowColor="none" loading />
              </Grid>
            ))}
          </Grid>
        ) : null}

        {summary ? (
          <>
            <Grid container spacing={2.5}>
              {primaryCards.map((card) => (
                <Grid item xs={12} sm={6} md={3} key={card.label}>
                  <StatCard label={card.label} value={card.value} icon={card.icon} gradient={card.gradient} glowColor={card.glowColor} />
                </Grid>
              ))}
            </Grid>

            <Grid container spacing={2.5}>
              {secondaryCards.map((card) => (
                <Grid item xs={12} sm={6} md={4} key={card.label}>
                  <StatCard label={card.label} value={card.value} icon={card.icon} gradient={card.gradient} glowColor={card.glowColor} />
                </Grid>
              ))}
            </Grid>

            {/* ---------------------------------------------- active shed work (Part J) -- */}
            <Paper sx={{ p: 2.5 }}>
              <Typography variant="h6" fontWeight={700}>In shed now</Typography>
              <Typography variant="caption" color="text.secondary">
                Locomotives currently in shed, the schedule each is undergoing, and the checksheet
                work recorded against that visit.
              </Typography>
              {summary.active_visits_available === false ? (
                <Alert severity="warning" sx={{ mt: 1.5 }}>
                  Shed-visit context is unavailable (Operations Dashboard could not be reached).
                </Alert>
              ) : (summary.active_visit_workload ?? []).length === 0 ? (
                <EmptyState
                  title="No locomotives currently in shed."
                  message="Active shed visits will appear here as locomotives arrive."
                />
              ) : (
                <Stack divider={<Divider flexItem />} spacing={1.25} sx={{ mt: 1.5 }}>
                  {(summary.active_visit_workload ?? []).map((visit) => (
                    <Stack key={visit.shed_visit_id} direction="row" alignItems="center" spacing={1.5} flexWrap="wrap" useFlexGap>
                      <Typography fontWeight={700} sx={{ minWidth: 86 }}>{visit.loco_number}</Typography>
                      <Chip size="small" label={scheduleLabel(visit.schedule_family, visit.schedule_variant)} />
                      <Box sx={{ flexGrow: 1 }} />
                      <Typography variant="body2" color="text.secondary">
                        {visit.total === 0
                          ? 'No checksheets yet'
                          : `${visit.total} total - ${visit.submitted} submitted, ${visit.approved} approved, ${visit.rejected} rejected`}
                      </Typography>
                    </Stack>
                  ))}
                </Stack>
              )}
            </Paper>

            <Suspense fallback={
              <Grid container spacing={2.5}>
                {Array.from({ length: 2 }).map((_, i) => (
                  <Grid item xs={12} md={6} key={i}>
                    <Paper sx={{ p: 3, height: 320 }} />
                  </Grid>
                ))}
              </Grid>
            }>
              <DashboardCharts summary={summary} equipmentScope={equipmentScope} />
            </Suspense>

            <Paper sx={{ p: 3 }}>
              <Typography variant="h6" fontWeight={700} mb={2}>Recent Activity</Typography>
              {summary.recent_activity.length === 0 ? (
                <EmptyState title="No recent activity" message="Nothing matches this filter yet - activity will appear here as checksheets are submitted, signed, or rejected." icon={NoteAdd} />
              ) : (
                <List>
                  {summary.recent_activity.map((item) => (
                    <ListItem key={`${item.checksheet_id}-${item.event}-${item.at}`} divider>
                      <ListItemAvatar>
                        <Avatar sx={{ bgcolor: 'primary.main' }}>{eventIcon(item.event)}</Avatar>
                      </ListItemAvatar>
                      <ListItemText
                        primary={eventLabel(item)}
                        secondary={`${[item.locomotive_number, item.equipment_name, item.section_name].filter(Boolean).join(' · ')} — ${formatIST(item.at)}`}
                      />
                    </ListItem>
                  ))}
                </List>
              )}
            </Paper>
          </>
        ) : null}
      </Stack>
    </Box>
  );
}
