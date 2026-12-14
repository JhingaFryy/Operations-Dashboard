import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Chip,
  Divider,
  FormControl,
  FormControlLabel,
  Grid,
  InputLabel,
  MenuItem,
  Paper,
  Select,
  SelectChangeEvent,
  Stack,
  Switch,
  TextField,
  Typography,
  useTheme
} from '@mui/material';
import { DataGrid, GridColDef, GridPaginationModel } from '@mui/x-data-grid';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis
} from 'recharts';
import DownloadIcon from '@mui/icons-material/Download';
import AssessmentRoundedIcon from '@mui/icons-material/AssessmentRounded';
import DescriptionRoundedIcon from '@mui/icons-material/DescriptionRounded';
import SendRoundedIcon from '@mui/icons-material/SendRounded';
import CheckCircleRoundedIcon from '@mui/icons-material/CheckCircleRounded';
import CancelRoundedIcon from '@mui/icons-material/CancelRounded';
import TrainRoundedIcon from '@mui/icons-material/TrainRounded';

import { apiService } from '../services/apiService';
import { formatIST } from '../utils/formatDate';
import { getErrorMessage } from '../utils/apiError';
import { ALL_SCHEDULE_VARIANTS, familyForVariant, scheduleLabel } from '../utils/schedule';
import { useAuth } from '../contexts/AuthContext';
import { canViewUserDirectory } from '../utils/sectionCapability';
import { describeFailedLookups, settleLookups } from '../utils/filterLookups';
import { cyberColors, gradients, glow } from '../theme/palette';
import { statusMeta } from '../theme/statusMeta';
import StatCard from '../components/common/StatCard';
import StatusChip from '../components/common/StatusChip';
import ChartPanel from '../components/common/ChartPanel';
import EmptyState from '../components/common/EmptyState';
import type {
  ChecksheetAnalyticsFilters,
  ChecksheetAnalyticsSummary,
  ChecksheetItem,
  EquipmentItem,
  LocomotiveItem,
  SectionItem
} from '../types';

const STATUS_COLORS: Record<string, string> = {
  DRAFT: statusMeta('DRAFT').color,
  SUBMITTED: statusMeta('SUBMITTED').color,
  UNDER_REVIEW: statusMeta('UNDER_REVIEW').color,
  APPROVED: statusMeta('APPROVED').color,
  REJECTED: statusMeta('REJECTED').color
};

const STATUS_ORDER = ['DRAFT', 'SUBMITTED', 'UNDER_REVIEW', 'APPROVED', 'REJECTED'] as const;

/** Section heading for each analysis block, so Reports reads as an analysis tool not a gallery. */
function SectionHeading({ title, description }: { title: string; description: string }) {
  return (
    <Box sx={{ mt: 1 }}>
      <Typography variant="overline" sx={{ letterSpacing: 1.2, color: 'text.secondary' }}>
        {title}
      </Typography>
      <Typography variant="body2" color="text.secondary">{description}</Typography>
    </Box>
  );
}

export default function ReportsPage() {
  const { user } = useAuth();
  const theme = useTheme();
  const gridColor = theme.palette.divider;
  const tickColor = theme.palette.text.secondary;
  const tooltipStyle = {
    backgroundColor: theme.palette.background.paper,
    border: `1px solid ${theme.palette.divider}`,
    borderRadius: 8,
    color: theme.palette.text.primary
  };
  // The backend scopes Supervisors to their own section unconditionally (Module 27.5), so the
  // section picker is hidden rather than shown-but-inert.
  const isSupervisor = user?.role === 'Supervisor';

  const [analytics, setAnalytics] = useState<ChecksheetAnalyticsSummary | null>(null);
  const [analyticsError, setAnalyticsError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const [items, setItems] = useState<ChecksheetItem[]>([]);
  const [total, setTotal] = useState(0);

  const [sections, setSections] = useState<SectionItem[]>([]);
  const [locomotives, setLocomotives] = useState<LocomotiveItem[]>([]);
  const [equipment, setEquipment] = useState<EquipmentItem[]>([]);
  const [technicians, setTechnicians] = useState<{ id: number; name: string; mobile: string }[]>([]);

  // ---- filters: the operational dimensions this phase standardises on -----------------
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [sectionId, setSectionId] = useState<number | ''>('');
  const [locomotiveId, setLocomotiveId] = useState<number | ''>('');
  const [equipmentId, setEquipmentId] = useState<number | ''>('');
  const [scheduleVariant, setScheduleVariant] = useState<string>('');
  const [technicianMobile, setTechnicianMobile] = useState<string>('');
  const [status, setStatus] = useState<string>('');
  const [activeOnly, setActiveOnly] = useState(false);

  const [paginationModel, setPaginationModel] = useState<GridPaginationModel>({ page: 0, pageSize: 10 });

  // The user directory is Admin / planning-section only (backend require_users_view): a
  // maintenance Supervisor gets no Technician picker, and the directory is never requested for one.
  const mayListUsers = canViewUserDirectory(user);
  const [failedLookups, setFailedLookups] = useState<string[]>([]);
  const [lookupAttempt, setLookupAttempt] = useState(0);

  useEffect(() => {
    let mounted = true;
    // Each lookup settles on its own: one failure keeps the others' options and is named in a
    // notice. The analytics below load independently either way.
    settleLookups<{ sections: SectionItem[]; locomotives: LocomotiveItem[]; equipment: EquipmentItem[]; technicians: { id: number; name: string; mobile: string }[] }>({
      sections: () => apiService.getSections().then((res) => (Array.isArray(res.data) ? res.data : [])),
      locomotives: () => apiService.getLocomotives().then((res) => (Array.isArray(res.data) ? res.data : [])),
      equipment: () => apiService.getEquipment().then((res) => (Array.isArray(res.data) ? res.data : [])),
      technicians: mayListUsers
        ? () => apiService.getUsers({ skip: 0, limit: 1000, role: 'Technician' }).then((res) => res.data?.items ?? [])
        : undefined
    }).then(({ results, failed }) => {
      if (!mounted) return;
      if (results.sections) setSections(results.sections);
      if (results.locomotives) setLocomotives(results.locomotives);
      if (results.equipment) setEquipment(results.equipment);
      if (results.technicians) setTechnicians(results.technicians);
      const labels = { sections: 'Sections', locomotives: 'Locomotives', equipment: 'Equipment', technicians: 'Technicians' };
      setFailedLookups(failed.map((key) => labels[key]));
    });
    return () => { mounted = false; };
  }, [mayListUsers, lookupAttempt]);

  /** Shared filter payload - identical dimensions for the aggregates and the detail grid. */
  const analyticsFilters = useMemo<ChecksheetAnalyticsFilters>(() => {
    const params: ChecksheetAnalyticsFilters = {};
    if (dateFrom) params.date_from = dateFrom;
    if (dateTo) params.date_to = dateTo;
    if (sectionId) params.section_id = sectionId as number;
    if (locomotiveId) params.locomotive_id = locomotiveId as number;
    if (equipmentId) params.equipment_id = equipmentId as number;
    if (scheduleVariant) {
      params.schedule_variant = scheduleVariant;
      const family = familyForVariant(scheduleVariant);
      if (family) params.schedule_family = family;
    }
    if (technicianMobile) params.technician_mobile = technicianMobile;
    if (status) params.status = status;
    if (activeOnly) params.active_only = true;
    return params;
  }, [dateFrom, dateTo, sectionId, locomotiveId, equipmentId, scheduleVariant, technicianMobile, status, activeOnly]);

  const loadAnalytics = useCallback(async () => {
    setAnalyticsError(null);
    try {
      const res = await apiService.getChecksheetAnalytics(analyticsFilters);
      setAnalytics(res.data);
    } catch (err) {
      setAnalytics(null);
      setAnalyticsError(getErrorMessage(err, 'Unable to load analytics from the backend.'));
    }
  }, [analyticsFilters]);

  const loadRows = useCallback(async () => {
    setLoading(true);
    try {
      const res = await apiService.getChecksheets({
        skip: paginationModel.page * paginationModel.pageSize,
        limit: paginationModel.pageSize,
        ...analyticsFilters,
        // The list endpoint has no active_only concept - it is an analytics-side aggregate
        // filter - so it is intentionally not forwarded here.
        active_only: undefined
      } as Parameters<typeof apiService.getChecksheets>[0]);
      setItems(res.data?.items ?? []);
      setTotal(res.data?.total ?? 0);
    } catch {
      setItems([]);
      setTotal(0);
    } finally {
      setLoading(false);
    }
  }, [analyticsFilters, paginationModel.page, paginationModel.pageSize]);

  useEffect(() => { loadAnalytics(); }, [loadAnalytics]);
  useEffect(() => { loadRows(); }, [loadRows]);

  // ---- derived chart data (all server-aggregated; nothing tallied from a 10k row pull) ----
  const statusData = useMemo(
    () => STATUS_ORDER
      .map((key) => ({ name: key, value: analytics?.status_distribution?.[key] ?? 0 }))
      .filter((entry) => entry.value > 0),
    [analytics]
  );

  const totalChecksheets = useMemo(
    () => STATUS_ORDER.reduce((sum, key) => sum + (analytics?.status_distribution?.[key] ?? 0), 0),
    [analytics]
  );

  const scheduleData = useMemo(
    () => (analytics?.by_schedule ?? [])
      .map((row) => ({
        name: scheduleLabel(row.schedule_family, row.schedule_variant),
        value: row.count
      }))
      .sort((a, b) => b.value - a.value),
    [analytics]
  );

  const locomotiveData = useMemo(
    () => (analytics?.by_locomotive ?? [])
      .map((row) => ({ name: row.loco_number ?? 'Unknown', value: row.count }))
      .slice(0, 15),
    [analytics]
  );

  const sectionData = useMemo(
    () => (analytics?.by_section ?? []).map((row) => ({ name: row.section_name ?? 'Unknown', value: row.count })),
    [analytics]
  );

  const equipmentData = useMemo(
    () => (analytics?.by_equipment ?? [])
      .map((row) => ({ name: row.equipment_name ?? 'Unassigned', value: row.count }))
      .sort((a, b) => b.value - a.value)
      .slice(0, 15),
    [analytics]
  );

  const technicianData = useMemo(
    () => (analytics?.by_technician ?? [])
      .map((row) => ({ name: row.technician_name ?? row.technician_mobile ?? 'Unknown', value: row.count }))
      .slice(0, 15),
    [analytics]
  );

  const trendData = useMemo(
    () => (analytics?.daily_trend ?? []).map((point) => ({ name: point.date.slice(5), value: point.count })),
    [analytics]
  );
  const trendHasData = useMemo(() => trendData.some((point) => point.value > 0), [trendData]);

  const workload = analytics?.active_visit_workload ?? [];

  /** Human summary of what the equipment chart is currently scoped to (Part G). */
  const equipmentScope = useMemo(() => {
    const parts: string[] = [];
    if (locomotiveId) parts.push(`loco ${locomotives.find((l) => l.id === locomotiveId)?.loco_number ?? locomotiveId}`);
    if (scheduleVariant) parts.push(`schedule ${scheduleVariant}`);
    if (sectionId) parts.push(`section ${sections.find((s) => s.id === sectionId)?.name ?? sectionId}`);
    if (activeOnly) parts.push('in-shed work only');
    return parts.length ? `Scoped to ${parts.join(', ')}.` : 'Across all locomotives and schedules - narrow the filters above for an operational reading.';
  }, [locomotiveId, scheduleVariant, sectionId, activeOnly, locomotives, sections]);

  const resetFilters = () => {
    setDateFrom(''); setDateTo(''); setSectionId(''); setLocomotiveId('');
    setEquipmentId(''); setScheduleVariant(''); setTechnicianMobile(''); setStatus('');
    setActiveOnly(false);
    setPaginationModel((current) => ({ ...current, page: 0 }));
  };

  const exportCsv = () => {
    // created_at stays the API's raw value for anyone parsing the file; created_at_ist is the readable
    // 24-hour IST form ("23 Oct 2026, 14:05 IST").
    const header = ['id', 'status', 'loco_number', 'schedule', 'section_name', 'equipment_name', 'template_name', 'technician_name', 'created_at', 'created_at_ist'];
    const rows = items.map((item) => [
      item.id ?? '',
      item.status ?? '',
      item.locomotive_number ?? '',
      scheduleLabel(item.schedule_family, item.schedule_variant),
      item.section_name ?? '',
      item.equipment_name ?? '',
      item.template_name ?? '',
      item.technician_name ?? item.technician_mobile ?? '',
      item.created_at ?? '',
      item.created_at ? formatIST(item.created_at) : ''
    ].map((cell) => `"${String(cell).replace(/"/g, '""')}"`).join(','));
    const csv = [header.join(','), ...rows].join('\n');
    const blob = new Blob([csv], { type: 'text/csv' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = `checksheets_${Date.now()}.csv`;
    anchor.click();
    URL.revokeObjectURL(url);
  };

  const exportPdf = async () => {
    try {
      const res = await apiService.exportReportPdf(analyticsFilters as Record<string, unknown>);
      const blob = new Blob([res.data], { type: 'application/pdf' });
      const link = document.createElement('a');
      link.href = window.URL.createObjectURL(blob);
      link.download = 'checksheets_report.pdf';
      link.click();
      window.URL.revokeObjectURL(link.href);
    } catch {
      // Export failure is surfaced by the global axios error toast.
    }
  };

  const columns: GridColDef[] = [
    { field: 'id', headerName: 'ID', width: 80 },
    { field: 'status', headerName: 'Status', width: 140, renderCell: (params) => <StatusChip status={params.value as string} /> },
    { field: 'locomotive_number', headerName: 'Locomotive', width: 130 },
    {
      field: 'schedule',
      headerName: 'Schedule',
      width: 110,
      sortable: false,
      valueGetter: (_value, row: ChecksheetItem) => scheduleLabel(row.schedule_family, row.schedule_variant)
    },
    { field: 'section_name', headerName: 'Section', width: 130 },
    { field: 'equipment_name', headerName: 'Equipment', width: 160 },
    { field: 'template_name', headerName: 'Template', width: 220 },
    {
      field: 'technician_name',
      headerName: 'Technician',
      width: 160,
      valueGetter: (_value, row: ChecksheetItem) => row.technician_name ?? row.technician_mobile ?? ''
    },
    { field: 'created_at', headerName: 'Created', width: 180, valueFormatter: (value) => formatIST(value as string | undefined) }
  ];

  return (
    <Box>
      <Stack spacing={2.5}>
        <Paper sx={{ p: 3, borderRadius: 3 }}>
          <Typography variant="h4" fontWeight={700} mb={1}>Reports</Typography>
          <Typography variant="body1" color="text.secondary">
            Operational checksheet analysis by locomotive, shed visit, schedule, section, equipment,
            technician and time. Schedule is taken from each checksheet&apos;s shed visit.
          </Typography>
        </Paper>

        {analyticsError ? <Alert severity="error">{analyticsError}</Alert> : null}
        {analytics && !analytics.active_visits_available ? (
          <Alert severity="warning">
            Shed-visit context is unavailable (Operations Dashboard could not be reached), so
            in-shed workload is not shown. The figures below are otherwise complete.
          </Alert>
        ) : null}

        {/* ------------------------------------------------------------------ filters -- */}
        <Paper sx={{ p: 2.5, borderRadius: 3 }}>
          <Stack spacing={2}>
            {failedLookups.length > 0 && (
              <Alert
                severity="warning"
                action={<Button color="inherit" size="small" onClick={() => setLookupAttempt((n) => n + 1)}>Retry</Button>}
              >
                Couldn&apos;t load the {describeFailedLookups(failedLookups)} filter options. Those filters have no choices until they load.
              </Alert>
            )}
            <Stack direction="row" spacing={2} useFlexGap flexWrap="wrap" alignItems="center">
              <TextField size="small" label="From" type="date" InputLabelProps={{ shrink: true }}
                value={dateFrom} onChange={(e: React.ChangeEvent<HTMLInputElement>) => setDateFrom(e.target.value)} />
              <TextField size="small" label="To" type="date" InputLabelProps={{ shrink: true }}
                value={dateTo} onChange={(e: React.ChangeEvent<HTMLInputElement>) => setDateTo(e.target.value)} />

              <FormControl size="small" sx={{ minWidth: 160 }}>
                <InputLabel>Locomotive</InputLabel>
                <Select value={locomotiveId} label="Locomotive"
                  onChange={(e: SelectChangeEvent<number | ''>) => setLocomotiveId(e.target.value as number | '')}>
                  <MenuItem value="">All</MenuItem>
                  {locomotives.map((l) => <MenuItem key={l.id} value={l.id}>{l.loco_number}</MenuItem>)}
                </Select>
              </FormControl>

              <FormControl size="small" sx={{ minWidth: 150 }}>
                <InputLabel>Schedule</InputLabel>
                <Select value={scheduleVariant} label="Schedule"
                  onChange={(e: SelectChangeEvent<string>) => setScheduleVariant(e.target.value)}>
                  <MenuItem value="">All</MenuItem>
                  {ALL_SCHEDULE_VARIANTS.map((variant) => (
                    <MenuItem key={variant} value={variant}>{variant}</MenuItem>
                  ))}
                </Select>
              </FormControl>

              {isSupervisor ? null : (
                <FormControl size="small" sx={{ minWidth: 150 }}>
                  <InputLabel>Section</InputLabel>
                  <Select value={sectionId} label="Section"
                    onChange={(e: SelectChangeEvent<number | ''>) => setSectionId(e.target.value as number | '')}>
                    <MenuItem value="">All</MenuItem>
                    {sections.map((s) => <MenuItem key={s.id} value={s.id}>{s.name}</MenuItem>)}
                  </Select>
                </FormControl>
              )}

              <FormControl size="small" sx={{ minWidth: 170 }}>
                <InputLabel>Equipment</InputLabel>
                <Select value={equipmentId} label="Equipment"
                  onChange={(e: SelectChangeEvent<number | ''>) => setEquipmentId(e.target.value as number | '')}>
                  <MenuItem value="">All</MenuItem>
                  {equipment.map((eq) => <MenuItem key={eq.id} value={eq.id}>{eq.equipment_name}</MenuItem>)}
                </Select>
              </FormControl>

              {mayListUsers && (
                <FormControl size="small" sx={{ minWidth: 170 }}>
                  <InputLabel>Technician</InputLabel>
                  <Select value={technicianMobile} label="Technician"
                    onChange={(e: SelectChangeEvent<string>) => setTechnicianMobile(e.target.value)}>
                    <MenuItem value="">All</MenuItem>
                    {technicians.map((t) => <MenuItem key={t.id} value={t.mobile}>{t.name}</MenuItem>)}
                  </Select>
                </FormControl>
              )}

              <FormControl size="small" sx={{ minWidth: 150 }}>
                <InputLabel>Status</InputLabel>
                <Select value={status} label="Status"
                  onChange={(e: SelectChangeEvent<string>) => setStatus(e.target.value)}>
                  <MenuItem value="">All</MenuItem>
                  {STATUS_ORDER.map((s) => <MenuItem key={s} value={s}>{statusMeta(s).label}</MenuItem>)}
                </Select>
              </FormControl>
            </Stack>

            <Stack direction="row" spacing={2} useFlexGap flexWrap="wrap" alignItems="center">
              <FormControlLabel
                control={<Switch checked={activeOnly} onChange={(e) => setActiveOnly(e.target.checked)} />}
                label="Active shed work only"
              />
              <Typography variant="caption" color="text.secondary" sx={{ flexGrow: 1 }}>
                Restricts every figure on this page to locomotives currently in shed.
              </Typography>
              <Button onClick={resetFilters}>Reset</Button>
              <Button startIcon={<DownloadIcon />} onClick={exportCsv} disabled={!items.length}>Export CSV</Button>
              <Button startIcon={<DownloadIcon />} onClick={exportPdf}>Export PDF</Button>
            </Stack>
          </Stack>
        </Paper>

        {/* ------------------------------------------------------------------ summary -- */}
        <SectionHeading title="Summary" description="Total work and status distribution for the current filters." />
        <Grid container spacing={2}>
          <Grid item xs={12} sm={6} md={2.4}>
            <StatCard label="Total Checksheets" value={totalChecksheets} icon={AssessmentRoundedIcon} gradient={gradients.navy} glowColor={glow.cyan} />
          </Grid>
          <Grid item xs={12} sm={6} md={2.4}>
            <StatCard label="Draft" value={analytics?.status_distribution?.DRAFT ?? 0} icon={DescriptionRoundedIcon} gradient={gradients.navy} glowColor={glow.primary} />
          </Grid>
          <Grid item xs={12} sm={6} md={2.4}>
            <StatCard label="Submitted" value={analytics?.status_distribution?.SUBMITTED ?? 0} icon={SendRoundedIcon} gradient={gradients.primary} glowColor={glow.primary} />
          </Grid>
          <Grid item xs={12} sm={6} md={2.4}>
            <StatCard label="Approved" value={analytics?.status_distribution?.APPROVED ?? 0} icon={CheckCircleRoundedIcon} gradient={gradients.success} glowColor={glow.success} />
          </Grid>
          <Grid item xs={12} sm={6} md={2.4}>
            <StatCard label="Rejected" value={analytics?.status_distribution?.REJECTED ?? 0} icon={CancelRoundedIcon} gradient={gradients.error} glowColor={glow.error} />
          </Grid>
        </Grid>

        <Grid container spacing={2}>
          <Grid item xs={12} md={5}>
            <ChartPanel title="Status distribution" hasData={statusData.length > 0} height={280}>
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie data={statusData} dataKey="value" nameKey="name" outerRadius={90} label>
                    {statusData.map((entry) => (
                      <Cell key={entry.name} fill={STATUS_COLORS[entry.name] ?? cyberColors.purple} />
                    ))}
                  </Pie>
                  <Tooltip contentStyle={tooltipStyle} />
                  <Legend />
                </PieChart>
              </ResponsiveContainer>
            </ChartPanel>
          </Grid>

          {/* ------------------------------------------------ active shed visits (Part J) -- */}
          <Grid item xs={12} md={7}>
            <Paper sx={{ p: 2.5, borderRadius: 3, height: '100%' }}>
              <Typography variant="h6" fontWeight={700}>In shed now</Typography>
              <Typography variant="caption" color="text.secondary">
                Locomotives currently in shed, the schedule they are undergoing, and the checksheet
                work recorded against that visit.
              </Typography>
              {workload.length === 0 ? (
                <EmptyState
                  title={analytics?.active_visits_available === false ? 'Shed-visit context unavailable.' : 'No locomotives currently in shed.'}
                  message={
                    analytics?.active_visits_available === false
                      ? 'Operations Dashboard could not be reached.'
                      : 'Active shed visits will appear here as locomotives arrive.'
                  }
                  icon={TrainRoundedIcon}
                />
              ) : (
                <Stack divider={<Divider flexItem />} spacing={1.25} sx={{ mt: 1.5 }}>
                  {workload.map((visit) => (
                    <Stack key={visit.shed_visit_id} direction="row" alignItems="center" spacing={1.5} flexWrap="wrap" useFlexGap>
                      <Typography fontWeight={700} sx={{ minWidth: 84 }}>{visit.loco_number}</Typography>
                      <Chip size="small" label={scheduleLabel(visit.schedule_family, visit.schedule_variant)} />
                      <Box sx={{ flexGrow: 1 }} />
                      {visit.total === 0 ? (
                        <Typography variant="body2" color="text.secondary">No checksheets yet</Typography>
                      ) : (
                        <Stack direction="row" spacing={0.75} flexWrap="wrap" useFlexGap>
                          {visit.draft > 0 ? <StatusChip status="DRAFT" label={`${visit.draft} draft`} /> : null}
                          {visit.submitted > 0 ? <StatusChip status="SUBMITTED" label={`${visit.submitted} submitted`} /> : null}
                          {visit.under_review > 0 ? <StatusChip status="UNDER_REVIEW" label={`${visit.under_review} in review`} /> : null}
                          {visit.approved > 0 ? <StatusChip status="APPROVED" label={`${visit.approved} approved`} /> : null}
                          {visit.rejected > 0 ? <StatusChip status="REJECTED" label={`${visit.rejected} rejected`} /> : null}
                        </Stack>
                      )}
                    </Stack>
                  ))}
                </Stack>
              )}
            </Paper>
          </Grid>
        </Grid>

        {/* ------------------------------------------------------ locomotive / schedule -- */}
        <SectionHeading title="Locomotive analysis" description="Which locomotives the work was recorded against." />
        <ChartPanel title="Checksheets per locomotive" hasData={locomotiveData.length > 0} height={300}>
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={locomotiveData}>
              <CartesianGrid strokeDasharray="3 3" stroke={gridColor} />
              <XAxis dataKey="name" stroke={tickColor} tick={{ fill: tickColor, fontSize: 12 }} />
              <YAxis allowDecimals={false} stroke={tickColor} tick={{ fill: tickColor, fontSize: 12 }} />
              <Tooltip contentStyle={tooltipStyle} />
              <Bar dataKey="value" name="Checksheets" fill={cyberColors.electricBlue} radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </ChartPanel>

        <SectionHeading title="Schedule analysis" description="IA / IB / IC / IOH / TOH distribution, taken from each checksheet's shed visit." />
        <ChartPanel
          title="Checksheets by schedule"
          hasData={scheduleData.length > 0}
          height={300}
          emptyMessage="Schedule figures appear once checksheets are submitted against a shed visit."
        >
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={scheduleData}>
              <CartesianGrid strokeDasharray="3 3" stroke={gridColor} />
              <XAxis dataKey="name" stroke={tickColor} tick={{ fill: tickColor, fontSize: 12 }} />
              <YAxis allowDecimals={false} stroke={tickColor} tick={{ fill: tickColor, fontSize: 12 }} />
              <Tooltip contentStyle={tooltipStyle} />
              <Bar dataKey="value" name="Checksheets" fill={cyberColors.purple} radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </ChartPanel>

        {/* --------------------------------------------------------- section / equipment -- */}
        <SectionHeading title="Section analysis" description="Workload carried by each maintenance section." />
        <ChartPanel title="Checksheets by section" hasData={sectionData.length > 0} height={300}>
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={sectionData}>
              <CartesianGrid strokeDasharray="3 3" stroke={gridColor} />
              <XAxis dataKey="name" stroke={tickColor} tick={{ fill: tickColor, fontSize: 12 }} />
              <YAxis allowDecimals={false} stroke={tickColor} tick={{ fill: tickColor, fontSize: 12 }} />
              <Tooltip contentStyle={tooltipStyle} />
              <Bar dataKey="value" name="Checksheets" fill={cyberColors.neonGreen} radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </ChartPanel>

        <SectionHeading title="Equipment analysis" description="Equipment work counts - only meaningful inside a locomotive/schedule/section context." />
        <ChartPanel
          title="Checksheets by equipment"
          subtitle={equipmentScope}
          hasData={equipmentData.length > 0}
          height={300}
        >
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={equipmentData} layout="vertical" margin={{ left: 40 }}>
              <CartesianGrid strokeDasharray="3 3" stroke={gridColor} />
              <XAxis type="number" allowDecimals={false} stroke={tickColor} tick={{ fill: tickColor, fontSize: 12 }} />
              <YAxis type="category" dataKey="name" width={150} stroke={tickColor} tick={{ fill: tickColor, fontSize: 11 }} />
              <Tooltip contentStyle={tooltipStyle} />
              <Bar dataKey="value" name="Checksheets" fill={cyberColors.cyan} radius={[0, 4, 4, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </ChartPanel>

        {/* ------------------------------------------------------------ technician / time -- */}
        <SectionHeading title="Technician analysis" description="Who submitted the work under the current filters." />
        <ChartPanel title="Checksheets by technician" hasData={technicianData.length > 0} height={300}>
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={technicianData} layout="vertical" margin={{ left: 40 }}>
              <CartesianGrid strokeDasharray="3 3" stroke={gridColor} />
              <XAxis type="number" allowDecimals={false} stroke={tickColor} tick={{ fill: tickColor, fontSize: 12 }} />
              <YAxis type="category" dataKey="name" width={150} stroke={tickColor} tick={{ fill: tickColor, fontSize: 11 }} />
              <Tooltip contentStyle={tooltipStyle} />
              <Bar dataKey="value" name="Checksheets" fill={cyberColors.amber} radius={[0, 4, 4, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </ChartPanel>

        <SectionHeading title="Time analysis" description="Submissions over the trailing 30 days." />
        <ChartPanel
          title="Submitted over time"
          hasData={trendHasData}
          height={300}
          emptyMessage="The trend line appears once checksheets have been submitted."
        >
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={trendData}>
              <CartesianGrid strokeDasharray="3 3" stroke={gridColor} />
              <XAxis dataKey="name" stroke={tickColor} tick={{ fill: tickColor, fontSize: 11 }} />
              <YAxis allowDecimals={false} stroke={tickColor} tick={{ fill: tickColor, fontSize: 12 }} />
              <Tooltip contentStyle={tooltipStyle} />
              <Line type="monotone" dataKey="value" name="Submitted" stroke={cyberColors.purple} strokeWidth={2.5} dot={false} activeDot={{ r: 5 }} />
            </LineChart>
          </ResponsiveContainer>
        </ChartPanel>

        {/* ---------------------------------------------------------------- detail rows -- */}
        <SectionHeading title="Checksheet detail" description="Individual checksheets matching the filters above." />
        <Paper sx={{ p: 2, borderRadius: 3 }}>
          {!loading && total === 0 ? (
            <EmptyState
              title="No checksheet activity yet."
              message="Data will appear after checksheets are submitted for active shed visits."
            />
          ) : (
            <Box sx={{ height: 520, width: '100%' }}>
              <DataGrid
                rows={items}
                columns={columns}
                paginationModel={paginationModel}
                onPaginationModelChange={setPaginationModel}
                pageSizeOptions={[5, 10, 25, 50]}
                paginationMode="server"
                rowCount={total}
                loading={loading}
                disableRowSelectionOnClick
              />
            </Box>
          )}
        </Paper>
      </Stack>
    </Box>
  );
}
