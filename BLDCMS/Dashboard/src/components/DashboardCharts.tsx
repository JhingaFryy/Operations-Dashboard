import { Box, Paper, Typography, useTheme } from '@mui/material';
import { motion } from 'framer-motion';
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
import type { ChecksheetAnalyticsSummary } from '../types';
import { scheduleLabel } from '../utils/schedule';
import { cyberColors } from '../theme/palette';
import { statusTones } from '../theme/palette';

// Module 33: Pie slice colors now come from the single shared status-color system (statusTones in
// theme/palette.ts) instead of this component's own hardcoded hex map, so "Submitted" here always
// matches the exact shade used by StatusChip/StatCard elsewhere. "Needs Correction" isn't a real
// backend ChecksheetStatus value, so it keeps its own neutral-ish tone rather than borrowing one.
const STATUS_SLICE_COLORS: Record<string, string> = {
  Submitted: statusTones.submitted.color,
  Review: statusTones.underReview.color,
  Signed: statusTones.approved.color,
  Rejected: statusTones.rejected.color,
  'Needs Correction': cyberColors.amber
};

function ChartPanel({
  title,
  subtitle,
  height = 260,
  isEmpty = false,
  emptyMessage,
  children
}: {
  title: string;
  /** What the chart means operationally - used to state an equipment chart's scope. */
  subtitle?: string;
  height?: number;
  isEmpty?: boolean;
  emptyMessage?: string;
  children: React.ReactElement;
}) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      whileInView={{ opacity: 1, y: 0 }}
      viewport={{ once: true, amount: 0.2 }}
      transition={{ duration: 0.3, ease: 'easeOut' }}
      style={{ height: '100%' }}
    >
      <Paper sx={{ p: 2, height: '100%' }}>
        <Typography variant="subtitle1" fontWeight={700} mb={subtitle ? 0.25 : 1}>{title}</Typography>
        {subtitle ? (
          <Typography variant="caption" color="text.secondary" display="block" mb={1}>{subtitle}</Typography>
        ) : null}
        <Box sx={{ height }}>
          {isEmpty ? (
            <EmptyChartMessage message={emptyMessage} />
          ) : (
            <ResponsiveContainer width="100%" height="100%">
              {children}
            </ResponsiveContainer>
          )}
        </Box>
      </Paper>
    </motion.div>
  );
}

/** Lazy-loaded (see DashboardPage) so recharts and this chart-rendering code is split into its own
 * chunk, only fetched once the Dashboard Analytics page actually mounts. */
export default function DashboardCharts({
  summary,
  equipmentScope
}: {
  summary: ChecksheetAnalyticsSummary;
  /** Human description of the loco/schedule/section context the equipment chart is scoped to. */
  equipmentScope?: string;
}) {
  const theme = useTheme();
  const gridColor = theme.palette.divider;
  const tickColor = theme.palette.text.secondary;

  const dailyTrend = summary.daily_trend.map((point) => ({
    date: point.date.slice(5),
    count: point.count
  }));

  const bySection = summary.by_section.map((row) => ({
    name: row.section_name ?? `Section ${row.section_id ?? '-'}`,
    count: row.count
  }));

  const byEquipment = summary.by_equipment.map((row) => ({
    name: row.equipment_name ?? `Equipment ${row.equipment_id ?? '-'}`,
    count: row.count
  }));

  // Production-reset phase: operational dimensions, all read from the checksheet's own
  // shed-visit-derived columns - never inferred from template names.
  const bySchedule = (summary.by_schedule ?? [])
    .map((row) => ({ name: scheduleLabel(row.schedule_family, row.schedule_variant), count: row.count }))
    .sort((a, b) => b.count - a.count);

  const byLocomotive = (summary.by_locomotive ?? [])
    .map((row) => ({ name: row.loco_number ?? `Loco ${row.locomotive_id ?? '-'}`, count: row.count }))
    .slice(0, 12);

  const byTechnician = (summary.by_technician ?? [])
    .map((row) => ({ name: row.technician_name ?? row.technician_mobile ?? 'Unknown', count: row.count }))
    .slice(0, 12);

  const trendHasData = dailyTrend.some((point) => point.count > 0);

  const statusDistribution = [
    { name: 'Submitted', value: summary.status_distribution.SUBMITTED },
    { name: 'Review', value: summary.status_distribution.UNDER_REVIEW },
    { name: 'Signed', value: summary.status_distribution.APPROVED },
    { name: 'Rejected', value: summary.status_distribution.REJECTED },
    { name: 'Needs Correction', value: summary.needs_correction }
  ];
  const statusHasData = statusDistribution.some((slice) => slice.value > 0);

  const tooltipStyle = {
    backgroundColor: theme.palette.background.paper,
    border: `1px solid ${theme.palette.divider}`,
    borderRadius: 8,
    color: theme.palette.text.primary
  };

  return (
    <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: '1fr 1fr' }, gap: 3 }}>
      <ChartPanel
        title="Checksheets Submitted per Day (last 30 days)"
        isEmpty={!trendHasData}
        emptyMessage="No submissions in the last 30 days yet."
      >
        <LineChart data={dailyTrend}>
          <CartesianGrid strokeDasharray="3 3" stroke={gridColor} />
          <XAxis dataKey="date" interval={2} stroke={tickColor} tick={{ fill: tickColor, fontSize: 12 }} />
          <YAxis allowDecimals={false} stroke={tickColor} tick={{ fill: tickColor, fontSize: 12 }} />
          <Tooltip contentStyle={tooltipStyle} />
          <Line type="monotone" dataKey="count" stroke={cyberColors.electricBlue} strokeWidth={2.5} dot={false} activeDot={{ r: 5, fill: cyberColors.cyan }} />
        </LineChart>
      </ChartPanel>

      <ChartPanel title="Status Distribution" isEmpty={!statusHasData}>
        <PieChart>
          <Pie data={statusDistribution} dataKey="value" nameKey="name" outerRadius={90} label>
            {statusDistribution.map((entry) => (
              <Cell key={entry.name} fill={STATUS_SLICE_COLORS[entry.name] ?? cyberColors.purple} />
            ))}
          </Pie>
          <Tooltip contentStyle={tooltipStyle} />
          <Legend wrapperStyle={{ color: tickColor, fontSize: 12 }} />
        </PieChart>
      </ChartPanel>

      <ChartPanel title="Checksheets by Section" isEmpty={bySection.length === 0}>
        <BarChart data={bySection}>
          <CartesianGrid strokeDasharray="3 3" stroke={gridColor} />
          <XAxis dataKey="name" stroke={tickColor} tick={{ fill: tickColor, fontSize: 12 }} />
          <YAxis allowDecimals={false} stroke={tickColor} tick={{ fill: tickColor, fontSize: 12 }} />
          <Tooltip contentStyle={tooltipStyle} />
          <Bar dataKey="count" fill={cyberColors.electricBlue} radius={[4, 4, 0, 0]} />
        </BarChart>
      </ChartPanel>

      {/* Equipment counts are only meaningful inside a locomotive/schedule/section context, so
          the panel always states what it is currently scoped to (Part G). */}
      <ChartPanel
        title="Checksheets by Equipment"
        subtitle={equipmentScope}
        isEmpty={byEquipment.length === 0}
      >
        <BarChart data={byEquipment}>
          <CartesianGrid strokeDasharray="3 3" stroke={gridColor} />
          <XAxis dataKey="name" stroke={tickColor} tick={{ fill: tickColor, fontSize: 12 }} />
          <YAxis allowDecimals={false} stroke={tickColor} tick={{ fill: tickColor, fontSize: 12 }} />
          <Tooltip contentStyle={tooltipStyle} />
          <Bar dataKey="count" fill={cyberColors.neonGreen} radius={[4, 4, 0, 0]} />
        </BarChart>
      </ChartPanel>

      <ChartPanel title="Checksheets by Schedule" isEmpty={bySchedule.length === 0}>
        <BarChart data={bySchedule}>
          <CartesianGrid strokeDasharray="3 3" stroke={gridColor} />
          <XAxis dataKey="name" stroke={tickColor} tick={{ fill: tickColor, fontSize: 12 }} />
          <YAxis allowDecimals={false} stroke={tickColor} tick={{ fill: tickColor, fontSize: 12 }} />
          <Tooltip contentStyle={tooltipStyle} />
          <Bar dataKey="count" name="Checksheets" fill={cyberColors.purple} radius={[4, 4, 0, 0]} />
        </BarChart>
      </ChartPanel>

      <ChartPanel title="Checksheets by Locomotive" isEmpty={byLocomotive.length === 0}>
        <BarChart data={byLocomotive}>
          <CartesianGrid strokeDasharray="3 3" stroke={gridColor} />
          <XAxis dataKey="name" stroke={tickColor} tick={{ fill: tickColor, fontSize: 12 }} />
          <YAxis allowDecimals={false} stroke={tickColor} tick={{ fill: tickColor, fontSize: 12 }} />
          <Tooltip contentStyle={tooltipStyle} />
          <Bar dataKey="count" name="Checksheets" fill={cyberColors.cyan} radius={[4, 4, 0, 0]} />
        </BarChart>
      </ChartPanel>

      <ChartPanel title="Technician Activity" isEmpty={byTechnician.length === 0}>
        <BarChart data={byTechnician} layout="vertical" margin={{ left: 30 }}>
          <CartesianGrid strokeDasharray="3 3" stroke={gridColor} />
          <XAxis type="number" allowDecimals={false} stroke={tickColor} tick={{ fill: tickColor, fontSize: 12 }} />
          <YAxis type="category" dataKey="name" width={130} stroke={tickColor} tick={{ fill: tickColor, fontSize: 11 }} />
          <Tooltip contentStyle={tooltipStyle} />
          <Bar dataKey="count" name="Checksheets" fill={cyberColors.amber} radius={[0, 4, 4, 0]} />
        </BarChart>
      </ChartPanel>
    </Box>
  );
}

/**
 * Production-reset phase (Part L): after the reset every chart starts at zero. Recharts will draw
 * a full chart frame from an all-zero or empty series, which reads as a broken widget rather than
 * "no work recorded yet" - so every panel below decides emptiness up front and shows this instead.
 */
function EmptyChartMessage({ message }: { message?: string }) {
  return (
    <Box sx={{ height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center', px: 2 }}>
      <Typography color="text.secondary" textAlign="center">
        {message ?? 'No checksheet activity yet. Data will appear after checksheets are submitted for active shed visits.'}
      </Typography>
    </Box>
  );
}
