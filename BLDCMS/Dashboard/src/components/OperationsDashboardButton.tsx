import { useState } from 'react';
import { Alert, Button, CircularProgress, Snackbar } from '@mui/material';
import OpenInNewIcon from '@mui/icons-material/OpenInNew';

import { apiService } from '../services/apiService';
import { useAuth } from '../contexts/AuthContext';
import { getErrorMessage } from '../utils/apiError';
import { canOpenOperationsDashboard } from '../utils/operationsDashboardAccess';

/**
 * Open the Operations Dashboard as the person already signed in here.
 *
 * WHY THIS IS NOT JUST A LINK. The two applications sign JWTs with different secrets, carry
 * different claims, and are served from different origins - so this Dashboard's session does
 * not travel, and its localStorage is not readable there. Rather than teaching either side to
 * trust the other's signing key, the backend mints an opaque, single-use, 60-second code; this
 * component hands that code to the Operations Dashboard, which redeems it server-to-server and
 * issues its own session under its own rules.
 *
 * WHAT NEVER GOES IN THE URL. The code is POSTed in a form body to the Operations Dashboard's
 * ROOT - there is no intermediate sign-in path to visit, so the address bar only ever shows the
 * root. nginx there routes POST / to the bootstrap endpoint and GET / to the SPA. The code
 * cannot reach browser history, a Referer header or an access log, and no token or password is
 * transferred at any point.
 *
 * WHO SEES IT. See utils/operationsDashboardAccess.canOpenOperationsDashboard - the rule lives
 * there so it can be unit-tested, since this project has no React test harness. In short:
 * everyone except a Technician, because the Operations Dashboard refuses those outright and a
 * button that can only fail is worse than none. This is presentation; the boundary is
 * server-side on both sides, and the Operations Dashboard re-checks its own entitlement when
 * the code is redeemed.
 */
/** `next`: an Operations Dashboard page to land on after sign-in. Only values the Operations
 *  Dashboard itself allow-lists are honoured there (app/api/auth.HANDOFF_NEXT_PATHS); anything
 *  else lands on its root. The form still posts to the root - no path is ever appended. */
export type OperationsDashboardLanding = '/schedule-planning';

export function OperationsDashboardButton({ baseUrl, next, label = 'Operations Dashboard' }: {
  baseUrl?: string;
  next?: OperationsDashboardLanding;
  label?: string;
}) {
  const { user } = useAuth();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!canOpenOperationsDashboard(user)) return null;

  // The Operations Dashboard's ROOT and nothing more - no path is ever appended to it.
  // Configurable so a change of host or port needs no code change.
  const target = (baseUrl || (import.meta.env.VITE_OPERATIONS_DASHBOARD_URL as string | undefined)
    || 'http://10.94.36.10:8090').replace(/\/+$/, '');

  const open = async () => {
    setBusy(true);
    setError(null);
    try {
      const { data } = await apiService.createOperationsHandoff();

      // A self-submitting POST to the OD root in a new tab. The code travels in the request
      // body, so it never appears in the address bar, in history, or in an access log - and
      // because the target is the root, the tab's URL is the root from the very first request.
      const form = document.createElement('form');
      form.method = 'POST';
      form.action = `${target}/`;
      form.target = '_blank';
      form.rel = 'noopener';
      form.style.display = 'none';

      const field = document.createElement('input');
      field.type = 'hidden';
      field.name = 'handoff_code';
      field.value = data.handoff_code;
      form.appendChild(field);
      if (next) {
        const landing = document.createElement('input');
        landing.type = 'hidden';
        landing.name = 'next';
        landing.value = next;
        form.appendChild(landing);
      }

      document.body.appendChild(form);
      form.submit();
      form.remove();
    } catch (err) {
      setError(getErrorMessage(err, 'Could not open the Operations Dashboard. Please try again.'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <Button
        variant="outlined"
        onClick={open}
        disabled={busy}
        startIcon={busy ? <CircularProgress size={16} /> : <OpenInNewIcon />}
      >
        {label}
      </Button>
      <Snackbar
        open={Boolean(error)}
        autoHideDuration={6000}
        onClose={() => setError(null)}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }}
      >
        <Alert severity="error" onClose={() => setError(null)}>{error}</Alert>
      </Snackbar>
    </>
  );
}
