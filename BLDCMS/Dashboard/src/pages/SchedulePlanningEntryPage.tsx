import { Alert, Box, Paper, Stack, Typography } from '@mui/material';

import { OperationsDashboardButton } from '../components/OperationsDashboardButton';
import { useAuth } from '../contexts/AuthContext';
import { canPlanSchedules } from '../utils/sectionCapability';

/**
 * PPIO Schedule Planning lives in the Operations Dashboard, which owns shed visits, their work
 * packages and stages. This BL-DCMS entry only explains it and opens that page with the usual
 * single-use sign-in handoff (landing on /schedule-planning). Nothing here assigns anything.
 */
export default function SchedulePlanningEntryPage() {
  const { user } = useAuth();
  const mayPlan = canPlanSchedules(user);
  return (
    <Box>
      <Paper sx={{ p: { xs: 3, md: 4 }, borderRadius: 3 }}>
        <Stack spacing={2}>
          <Typography variant="h4" fontWeight={700}>Schedule Planning</Typography>
          <Typography variant="body1" color="text.secondary">
            Locomotives are shed in without a schedule. PPIO assigns the maintenance schedule and its effective
            start on the Operations Dashboard; that creates the visit&apos;s checksheet work package and workflow
            stages. Until then technicians see &quot;Awaiting schedule assignment by PPIO.&quot; and no checksheets.
          </Typography>
          {mayPlan ? (
            <Box>
              <OperationsDashboardButton next="/schedule-planning" label="Open Schedule Planning" />
            </Box>
          ) : (
            <Alert severity="info">Schedules are assigned by PPIO.</Alert>
          )}
          <Alert severity="warning" variant="outlined">
            Changing a schedule that has already been assigned is not available yet (Phase 2).
          </Alert>
        </Stack>
      </Paper>
    </Box>
  );
}
