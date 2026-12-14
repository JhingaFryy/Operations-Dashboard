import { Box, Paper, Stack, Typography } from '@mui/material';
import type { ReactNode } from 'react';
import type { SvgIconComponent } from '@mui/icons-material';
import EmptyState from './EmptyState';

interface ChartPanelProps {
  title: string;
  /** Shown under the title - say what the chart means operationally, not how it was computed. */
  subtitle?: string;
  /** When false the chart is replaced by an empty state instead of rendering empty axes. */
  hasData: boolean;
  emptyTitle?: string;
  emptyMessage?: string;
  emptyIcon?: SvgIconComponent;
  height?: number;
  action?: ReactNode;
  children: ReactNode;
}

/**
 * Production-reset phase (Part L - fresh-start UX): a titled analytics panel that renders a
 * proper empty state instead of an axes-only chart.
 *
 * Immediately after the reset every one of these panels has zero rows. Recharts will happily draw
 * a chart frame with no series, which reads as "something is broken" rather than "no work has
 * been recorded yet" - so the panel decides between the two up front and never hands an empty
 * dataset to a chart.
 */
export default function ChartPanel({
  title,
  subtitle,
  hasData,
  emptyTitle = 'No checksheet activity yet.',
  emptyMessage = 'Data will appear after checksheets are submitted for active shed visits.',
  emptyIcon,
  height = 300,
  action,
  children
}: ChartPanelProps) {
  return (
    <Paper sx={{ p: 2.5, borderRadius: 3, height: '100%' }}>
      <Stack direction="row" alignItems="flex-start" justifyContent="space-between" spacing={1} mb={subtitle ? 0.5 : 1.5}>
        <Box>
          <Typography variant="h6" fontWeight={700}>{title}</Typography>
          {subtitle ? (
            <Typography variant="caption" color="text.secondary">{subtitle}</Typography>
          ) : null}
        </Box>
        {action}
      </Stack>
      {hasData ? (
        <Box sx={{ height, mt: 1.5 }}>{children}</Box>
      ) : (
        <EmptyState title={emptyTitle} message={emptyMessage} icon={emptyIcon} />
      )}
    </Paper>
  );
}
