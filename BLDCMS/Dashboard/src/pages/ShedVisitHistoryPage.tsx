import { Fragment, useCallback, useEffect, useState, type FormEvent, type ReactNode } from 'react';
import {
  Accordion,
  AccordionDetails,
  AccordionSummary,
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Collapse,
  FormControl,
  InputLabel,
  MenuItem,
  Pagination,
  Paper,
  Select,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Typography
} from '@mui/material';
import ExpandMoreRoundedIcon from '@mui/icons-material/ExpandMoreRounded';
import ManageSearchRoundedIcon from '@mui/icons-material/ManageSearchRounded';

import { apiService } from '../services/apiService';
import { useAuth } from '../contexts/AuthContext';
import { getErrorMessage } from '../utils/apiError';
import { formatIST } from '../utils/formatDate';
import {
  NOT_RECORDED,
  familyLabel,
  formatDuration,
  groupChecksheets,
  historyStatusLabel,
  isAdminReset,
  signedDocumentChecksheetId
} from '../utils/visitHistory';
import EmptyState from '../components/common/EmptyState';
import ErrorState from '../components/common/ErrorState';
import type {
  ShedVisitBookingHistory,
  ShedVisitChecksheetHistory,
  ShedVisitHistoryDetail,
  ShedVisitHistoryEvent,
  ShedVisitHistoryFilters,
  ShedVisitHistoryPage,
  ShedVisitHistoryRow
} from '../types';

const PAGE_SIZE = 25;
const VARIANTS = ['IA', 'IA0', 'IB', 'IC', 'IC0', 'IOH', 'TOH'];

type DetailState = { loading: boolean; error: string | null; data: ShedVisitHistoryDetail | null };

/** A structured backend detail ({code, message}) carries a user-facing message; show it. */
function historyError(error: unknown, fallback: string): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (detail && typeof detail === 'object' && typeof (detail as { message?: unknown }).message === 'string') {
    return (detail as { message: string }).message;
  }
  return getErrorMessage(error, fallback);
}

/** A Blob error body (responseType: 'blob') hides the JSON detail; read it back out. */
async function blobError(error: unknown): Promise<string> {
  const data = (error as { response?: { data?: unknown } })?.response?.data;
  if (data instanceof Blob) {
    try {
      const parsed = JSON.parse(await data.text());
      return historyError({ response: { data: parsed } }, 'The signed checksheet could not be opened.');
    } catch {
      /* fall through */
    }
  }
  return historyError(error, 'The signed checksheet could not be opened.');
}

function When({ at }: { at: string | null | undefined }) {
  return at ? <>{formatIST(at)}</> : <Box component="span" sx={{ fontStyle: 'italic', color: 'text.secondary' }}>{NOT_RECORDED}</Box>;
}

function Muted({ children }: { children: ReactNode }) {
  return <Typography component="span" variant="body2" color="text.secondary">{children}</Typography>;
}

function EventList({ events, isAdmin }: { events: ShedVisitHistoryEvent[]; isAdmin: boolean }) {
  if (events.length === 0) return <Muted>No events recorded.</Muted>;
  return (
    <Stack component="ol" spacing={0.75} sx={{ m: 0, pl: 2.5 }}>
      {events.map((e, i) => (
        <li key={`${e.at}-${i}`}>
          <Typography variant="body2">
            <Muted>{formatIST(e.at)}</Muted> · {e.sentence}
            {e.remarks && <Muted> — “{e.remarks}”</Muted>}
          </Typography>
          {isAdmin && e.raw && (
            <details>
              <summary>Raw data (Admin)</summary>
              <Box component="pre" sx={{ whiteSpace: 'pre-wrap', fontSize: 12, m: 0 }}>{JSON.stringify(e.raw, null, 2)}</Box>
            </details>
          )}
        </li>
      ))}
    </Stack>
  );
}

// ---------------------------------------------------------------------------------- detail --

function SignedDocumentButton({ item }: { item: ShedVisitChecksheetHistory }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const checksheetId = signedDocumentChecksheetId(item.signed_document_url);
  if (checksheetId === null) return null;

  const open = async () => {
    setBusy(true);
    setError(null);
    // Opened inside the click so a popup blocker lets it through; filled once the PDF arrives.
    const win = window.open('', '_blank');
    try {
      const response = await apiService.getSignedChecksheetDocument(checksheetId);
      const blob = response.data.type === 'application/pdf' ? response.data : new Blob([response.data], { type: 'application/pdf' });
      const url = URL.createObjectURL(blob);
      if (win) {
        win.opener = null;
        win.location.href = url;
      } else {
        const link = document.createElement('a');
        link.href = url;
        link.download = `checksheet_${checksheetId}_signed.pdf`;
        link.click();
      }
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch (err) {
      win?.close();
      setError(await blobError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Stack spacing={0.5} alignItems="flex-start">
      <Button size="small" variant="outlined" onClick={open} disabled={busy}
        aria-label={`View signed checksheet #${item.checksheet_id}`}>
        {busy ? <CircularProgress size={16} /> : 'View signed checksheet'}
      </Button>
      {error && <Alert severity="error" sx={{ py: 0 }}>{error}</Alert>}
    </Stack>
  );
}

function BookingCard({ booking, isAdmin }: { booking: ShedVisitBookingHistory; isAdmin: boolean }) {
  const equipment = booking.equipment.name
    ? [...booking.equipment.path, booking.equipment.name].filter((v, i, a) => a.indexOf(v) === i).join(' → ')
    : booking.equipment.node_id != null
      ? `Equipment #${booking.equipment.node_id} (name unavailable)`
      : NOT_RECORDED;
  return (
    <Accordion disableGutters variant="outlined">
      <AccordionSummary expandIcon={<ExpandMoreRoundedIcon />}>
        <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
          <Typography fontWeight={600}>Booking #{booking.booking_id} · {equipment}</Typography>
          <Chip size="small" label={booking.booking_source_label} />
          <Chip size="small" variant="outlined" label={booking.status.replace(/_/g, ' ')} />
        </Stack>
      </AccordionSummary>
      <AccordionDetails>
        <Stack spacing={1}>
          <Typography variant="body2">Defect: {booking.defect_type ?? NOT_RECORDED} · Remarks: {booking.remarks}</Typography>
          <Typography variant="body2">
            Raised <When at={booking.created_at} /> by {booking.created_by_name}
            {booking.origin_checksheet_id != null && ` · from checksheet #${booking.origin_checksheet_id}`}
          </Typography>
          <Typography variant="body2">
            Responsible sections: {booking.responsible_sections.length ? booking.responsible_sections.join(', ') : 'None assigned'}
          </Typography>
          {booking.assignments.length > 0 && (
            <TableContainer>
              <Table size="small" aria-label={`Section work on booking #${booking.booking_id}`}>
                <TableHead>
                  <TableRow>
                    <TableCell>Section</TableCell>
                    <TableCell>Status</TableCell>
                    <TableCell>Assigned</TableCell>
                    <TableCell>Started</TableCell>
                    <TableCell>Attended</TableCell>
                    <TableCell>Reopened</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {booking.assignments.map((a) => (
                    <TableRow key={a.assignment_id}>
                      <TableCell>{a.section_name ?? a.section_code ?? `Section ${a.section_id}`}</TableCell>
                      <TableCell>{a.status.replace(/_/g, ' ')}</TableCell>
                      <TableCell><When at={a.assigned_at} /><br /><Muted>{a.assigned_by_name ?? NOT_RECORDED}</Muted></TableCell>
                      <TableCell>{a.started_at ? <><When at={a.started_at} /><br /><Muted>{a.started_by_name ?? NOT_RECORDED}</Muted></> : '—'}</TableCell>
                      <TableCell>
                        {a.attended_at ? (
                          <>
                            <When at={a.attended_at} /><br /><Muted>{a.attended_by_name ?? NOT_RECORDED}</Muted>
                            {a.attendance_remarks && <><br />“{a.attendance_remarks}”</>}
                          </>
                        ) : '—'}
                      </TableCell>
                      <TableCell>
                        {a.reopens.length === 0 ? '—' : a.reopens.map((r, i) => (
                          <div key={i}>{formatIST(r.at)} · {r.by_name}{r.reason && ` — “${r.reason}”`}</div>
                        ))}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          )}
          <Typography variant="subtitle2">Booking history</Typography>
          <EventList events={booking.history} isAdmin={isAdmin} />
        </Stack>
      </AccordionDetails>
    </Accordion>
  );
}

function ChecksheetTable({ items, caption }: { items: ShedVisitChecksheetHistory[]; caption: string }) {
  return (
    <TableContainer>
      <Table size="small" aria-label={caption}>
        <TableHead>
          <TableRow>
            <TableCell>Equipment / checksheet</TableCell>
            <TableCell>Status</TableCell>
            <TableCell>Created</TableCell>
            <TableCell>Submitted</TableCell>
            <TableCell>Reviewed</TableCell>
            <TableCell>Signature</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {items.map((c) => (
            <TableRow key={c.checksheet_id}>
              <TableCell>
                <div>{c.equipment_label ?? c.template_name ?? `Checksheet #${c.checksheet_id}`}</div>
                <Muted>
                  #{c.checksheet_id}
                  {c.equipment_label && c.template_name ? ` · ${c.template_name}` : ''}
                  {c.maintenance_type ? ` · ${c.maintenance_type}` : ''}
                </Muted>
                {c.requirement && (!c.requirement.is_required || !c.requirement.is_active) && (
                  <Stack direction="row" spacing={0.5} sx={{ mt: 0.5 }}>
                    {!c.requirement.is_required && <Chip size="small" label="Optional" />}
                    {!c.requirement.is_active && <Chip size="small" label="Requirement deactivated" />}
                  </Stack>
                )}
              </TableCell>
              <TableCell>{c.status.replace(/_/g, ' ')}</TableCell>
              <TableCell><When at={c.created_at} /><br /><Muted>{c.created_by_name ?? NOT_RECORDED}</Muted></TableCell>
              <TableCell>{c.submitted_at ? <><When at={c.submitted_at} /><br /><Muted>{c.submitted_by_name ?? NOT_RECORDED}</Muted></> : '—'}</TableCell>
              <TableCell>
                {c.approved_at ? (
                  <><When at={c.approved_at} /><br /><Muted>{c.approved_by_name ?? NOT_RECORDED}</Muted></>
                ) : c.rejected_at ? (
                  <>
                    Rejected <When at={c.rejected_at} /><br /><Muted>{c.rejected_by_name ?? NOT_RECORDED}</Muted>
                    {c.rejection_reason && <><br />“{c.rejection_reason}”</>}
                  </>
                ) : '—'}
              </TableCell>
              <TableCell>
                {c.signed ? (
                  <Stack spacing={0.5}>
                    <span>Signed <When at={c.signed_at} /></span>
                    <Muted>{c.signed_by_name ?? NOT_RECORDED}{c.signature_verification ? ` · ${c.signature_verification}` : ''}</Muted>
                    {c.signed_document_url ? <SignedDocumentButton item={c} /> : <Muted>Signed document not available</Muted>}
                  </Stack>
                ) : (
                  <Muted>Not signed</Muted>
                )}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <Box component="section" aria-label={title}>
      <Typography variant="h6" sx={{ mb: 1 }}>{title}</Typography>
      {children}
    </Box>
  );
}

export function VisitDetail({ detail, isAdmin }: { detail: ShedVisitHistoryDetail; isAdmin: boolean }) {
  const { visit } = detail;
  const groups = groupChecksheets(detail.checksheets.items);
  return (
    <Stack spacing={3} sx={{ py: 2 }}>
      {visit.closure?.kind === 'ADMIN_RESET' && (
        <Alert severity="warning" role="note">
          This visit was closed administratively by a system reset
          {visit.closure.at ? ` on ${formatIST(visit.closure.at)}` : ''} — it was not a Shed Out.
          {visit.closure.reason ? ` Reason: ${visit.closure.reason}` : ''}
        </Alert>
      )}

      <Section title="Timings">
        <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: { xs: '1fr', md: '1fr 1fr' } }}>
          <Table size="small" aria-label="Milestones">
            <TableBody>
              {detail.timings.milestones.map((m) => (
                <TableRow key={m.key}>
                  <TableCell component="th" scope="row">{m.label}</TableCell>
                  <TableCell>
                    <When at={m.at} />
                    {m.at && m.actor_name && <Muted> · {m.actor_name}</Muted>}
                    {m.note && <Typography component="span" variant="body2" color="warning.main"> · {m.note}</Typography>}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <Table size="small" aria-label="Durations">
            <TableBody>
              {detail.timings.spans.map((s) => (
                <TableRow key={s.key}>
                  <TableCell component="th" scope="row">{s.label}</TableCell>
                  <TableCell>
                    {formatDuration(s.seconds)}
                    {s.seconds != null && s.running && <Muted> (still running)</Muted>}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Box>
      </Section>

      <Section title="Bookings by section">
        {detail.booking_scope === 'OWN_SECTION' && (
          <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>Showing your own section's bookings only.</Typography>
        )}
        {detail.bookings.length === 0 ? (
          <Muted>No bookings were raised on this visit.</Muted>
        ) : (
          detail.bookings.map((g) => (
            <Accordion key={g.section_id ?? 'unassigned'} disableGutters>
              <AccordionSummary expandIcon={<ExpandMoreRoundedIcon />}>
                <Typography fontWeight={600} sx={{ mr: 1 }}>{g.section_name}</Typography>
                <Muted>{g.booking_count} booking{g.booking_count === 1 ? '' : 's'}</Muted>
              </AccordionSummary>
              <AccordionDetails>
                <Stack spacing={1}>
                  {g.bookings.map((b) => <BookingCard key={b.booking_id} booking={b} isAdmin={isAdmin} />)}
                </Stack>
              </AccordionDetails>
            </Accordion>
          ))
        )}
      </Section>

      <Section title="Checksheets">
        {!detail.checksheets.available ? (
          <Alert severity="warning">{detail.checksheets.message ?? 'Checksheets are unavailable right now.'}</Alert>
        ) : groups.length === 0 ? (
          <Muted>No checksheets are recorded for this visit.</Muted>
        ) : (
          groups.map((g) => (
            <Accordion key={g.key} disableGutters>
              <AccordionSummary expandIcon={<ExpandMoreRoundedIcon />}>
                <Typography fontWeight={600} sx={{ mr: 1 }}>{g.label}</Typography>
                <Muted>{g.count} checksheet{g.count === 1 ? '' : 's'}</Muted>
              </AccordionSummary>
              <AccordionDetails>
                {g.sections.map((s) => (
                  <Box key={s.sectionName} sx={{ mb: 2 }}>
                    <Typography variant="subtitle2">{s.sectionName}</Typography>
                    <ChecksheetTable items={s.items} caption={`${g.label} checksheets of ${s.sectionName}`} />
                  </Box>
                ))}
              </AccordionDetails>
            </Accordion>
          ))
        )}
      </Section>

      <Section title="Visit events">
        <EventList events={detail.events} isAdmin={isAdmin} />
      </Section>
    </Stack>
  );
}

// ------------------------------------------------------------------------------------ page --

export default function ShedVisitHistoryPage() {
  const { user } = useAuth();
  const isAdmin = user?.role === 'Admin';

  const [draft, setDraft] = useState<ShedVisitHistoryFilters>({});
  const [applied, setApplied] = useState<ShedVisitHistoryFilters>({});
  const [page, setPage] = useState(1);
  const [result, setResult] = useState<ShedVisitHistoryPage | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [models, setModels] = useState<string[] | null>(null);
  const [expanded, setExpanded] = useState<Record<number, DetailState>>({});

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await apiService.getShedVisitHistory(applied, page, PAGE_SIZE);
      if (!response.data || !Array.isArray(response.data.items)) {
        throw new Error('Shed visit history did not come back from the backend in the expected shape.');
      }
      setResult(response.data);
    } catch (err) {
      setError(historyError(err, 'Shed visit history could not be loaded.'));
    } finally {
      setLoading(false);
    }
  }, [applied, page]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    apiService
      .getShedVisitHistoryLocoModels()
      .then((response) => setModels(Array.isArray(response.data) ? response.data : null))
      .catch(() => setModels(null));
  }, []);

  const set = (key: keyof ShedVisitHistoryFilters) => (value: string) => setDraft((d) => ({ ...d, [key]: value }));

  const submit = (event: FormEvent) => {
    event.preventDefault();
    setExpanded({});
    setPage(1);
    setApplied({ ...draft });
  };

  const clear = () => {
    setDraft({});
    setExpanded({});
    setPage(1);
    setApplied({});
  };

  const toggle = (visitId: number) => {
    if (expanded[visitId]) {
      setExpanded(({ [visitId]: _closed, ...rest }) => rest);
      return;
    }
    setExpanded((s) => ({ ...s, [visitId]: { loading: true, error: null, data: null } }));
    apiService
      .getShedVisitHistoryDetail(visitId)
      .then((response) =>
        setExpanded((s) => (s[visitId] ? { ...s, [visitId]: { loading: false, error: null, data: response.data } } : s))
      )
      .catch((err) =>
        setExpanded((s) =>
          s[visitId] ? { ...s, [visitId]: { loading: false, error: historyError(err, 'Visit details could not be loaded.'), data: null } } : s
        )
      );
  };

  const activeCount = Object.values(applied).filter((v) => typeof v === 'string' && v.trim()).length;
  const totalPages = result ? Math.max(1, Math.ceil(result.total / result.page_size)) : 1;

  const textField = (key: keyof ShedVisitHistoryFilters, label: string, type = 'text') => (
    <TextField size="small" label={label} type={type} value={draft[key] ?? ''} onChange={(e) => set(key)(e.target.value)}
      InputLabelProps={type === 'date' ? { shrink: true } : undefined} inputProps={{ 'aria-label': label }} />
  );

  const selectField = (key: keyof ShedVisitHistoryFilters, label: string, options: [string, string][], disabled = false, anyLabel = 'All') => (
    <FormControl size="small" sx={{ minWidth: 150 }} disabled={disabled}>
      <InputLabel id={`history-${key}`}>{label}</InputLabel>
      <Select labelId={`history-${key}`} label={label} value={draft[key] ?? ''} onChange={(e) => set(key)(String(e.target.value))}>
        <MenuItem value="">{anyLabel}</MenuItem>
        {options.map(([value, text]) => <MenuItem key={value} value={value}>{text}</MenuItem>)}
      </Select>
    </FormControl>
  );

  return (
    <Box>
      <Stack direction="row" spacing={1.5} alignItems="center" sx={{ mb: 1 }}>
        <ManageSearchRoundedIcon color="primary" />
        <Typography variant="h4" fontWeight={700}>Shed Visits</Typography>
      </Stack>
      <Typography color="text.secondary" sx={{ mb: 2 }}>
        Every shed visit — in shed, Ready, shed out or closed administratively — with its timings, bookings,
        checksheets and events. Read-only.
      </Typography>

      <Paper component="form" onSubmit={submit} aria-label="Search shed visits" sx={{ p: 2, mb: 2 }}>
        <Stack direction="row" spacing={1.5} useFlexGap flexWrap="wrap">
          {textField('loco_number', 'Loco number')}
          {selectField('loco_model', 'Loco type', (models ?? []).map((m) => [m, m]), models === null, models === null ? 'Unavailable' : 'All')}
          {selectField('schedule_family', 'Schedule family', [['MINOR', 'Minor'], ['MAJOR', 'Major']])}
          {selectField('schedule_variant', 'Schedule', VARIANTS.map((v) => [v, v]))}
          {selectField('status', 'Status', [['IN_SHED', 'In shed'], ['READY', 'Ready'], ['CLOSED', 'Closed']])}
          {selectField('departure_source', 'Closed by', [['DASHBOARD', 'Shed Out'], ['SYSTEM', 'System reset']], false, 'Any')}
          {selectField('booking_status', 'Has a booking that is',
            [['OPEN', 'Open'], ['IN_PROGRESS', 'In progress'], ['ATTENDED', 'Attended'], ['REOPENED', 'Reopened']], false, 'Any')}
          {textField('visit_id', 'Visit ID', 'number')}
          {textField('arrived_from', 'Arrived from', 'date')}
          {textField('arrived_to', 'Arrived to', 'date')}
          {textField('departed_from', 'Departed from', 'date')}
          {textField('departed_to', 'Departed to', 'date')}
        </Stack>
        <Stack direction="row" spacing={1} sx={{ mt: 2 }}>
          <Button type="submit" variant="contained">Search</Button>
          <Button type="button" onClick={clear}>Clear</Button>
        </Stack>
      </Paper>

      {loading && !result && (
        <Stack alignItems="center" sx={{ py: 5 }} role="status"><CircularProgress /><Muted>Loading shed visit history…</Muted></Stack>
      )}
      {error && <ErrorState message={error} onRetry={() => void load()} />}

      {result && !error && (
        <Paper sx={{ p: 2 }}>
          <Stack direction="row" justifyContent="space-between" alignItems="center" sx={{ mb: 1 }} flexWrap="wrap">
            <Typography variant="subtitle1">
              {result.total === 1 ? '1 visit' : `${result.total} visits`}
              {activeCount > 0 ? (result.total === 1 ? ' matches the filters' : ' match the filters') : ' recorded'}
            </Typography>
            {loading && <CircularProgress size={18} />}
          </Stack>
          {(!result.locomotive_details_available || !result.checksheet_counts_available) && (
            <Alert severity="warning" sx={{ mb: 1 }}>
              Loco types and checksheet counts could not be read, so they are not shown on this page.
            </Alert>
          )}
          {result.items.length === 0 ? (
            <EmptyState
              title={activeCount > 0 ? 'No shed visits match these filters' : 'No shed visits recorded yet'}
              message={activeCount > 0 ? 'Change or clear the filters to widen the search.' : undefined}
            />
          ) : (
            <>
              <TableContainer>
                <Table size="small" aria-label="Shed visits, newest first">
                  <TableHead>
                    <TableRow>
                      <TableCell>Visit</TableCell>
                      <TableCell>Locomotive</TableCell>
                      <TableCell>Schedule</TableCell>
                      <TableCell>Status</TableCell>
                      <TableCell>Arrived</TableCell>
                      <TableCell>Ready</TableCell>
                      <TableCell>Departed</TableCell>
                      <TableCell align="right">Bookings</TableCell>
                      <TableCell align="right">Checksheets</TableCell>
                      <TableCell />
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {result.items.map((row) => (
                      <HistoryRow key={row.shed_visit_id} row={row} state={expanded[row.shed_visit_id]}
                        onToggle={() => toggle(row.shed_visit_id)} isAdmin={isAdmin} />
                    ))}
                  </TableBody>
                </Table>
              </TableContainer>
              <Stack direction="row" justifyContent="center" sx={{ mt: 2 }}>
                <Pagination count={totalPages} page={result.page} disabled={loading}
                  onChange={(_, next) => { setExpanded({}); setPage(next); }} />
              </Stack>
            </>
          )}
        </Paper>
      )}
    </Box>
  );
}

function HistoryRow({ row, state, onToggle, isAdmin }: {
  row: ShedVisitHistoryRow; state?: DetailState; onToggle: () => void; isAdmin: boolean;
}) {
  return (
    <Fragment>
      <TableRow hover data-testid={`history-row-${row.shed_visit_id}`}>
        <TableCell>#{row.shed_visit_id}</TableCell>
        <TableCell>
          <Typography fontWeight={700}>{row.loco_number}</Typography>
          <Muted>{row.loco_model ?? 'Type unknown'}</Muted>
        </TableCell>
        <TableCell>{row.schedule_variant ?? '—'} <Chip size="small" label={familyLabel(row.schedule_family)} /></TableCell>
        <TableCell>
          <div>{historyStatusLabel(row)}</div>
          {row.status !== 'CLOSED' && <Muted>{row.display_label}</Muted>}
          {isAdminReset(row) && <Chip size="small" color="warning" label="Not a Shed Out" />}
        </TableCell>
        <TableCell>{formatIST(row.arrival_at)}</TableCell>
        <TableCell>{row.ready_at ? formatIST(row.ready_at) : '—'}</TableCell>
        <TableCell>{row.departed_at ? formatIST(row.departed_at) : row.status === 'CLOSED' ? '—' : 'In shed'}</TableCell>
        <TableCell align="right">{row.booking_count}</TableCell>
        <TableCell align="right">{row.checksheet_count == null ? <span title="Unavailable">—</span> : row.checksheet_count}</TableCell>
        <TableCell align="right">
          <Button size="small" onClick={onToggle} aria-expanded={Boolean(state)}
            aria-label={`${state ? 'Hide' : 'Show'} details for visit #${row.shed_visit_id} (${row.loco_number})`}>
            {state ? 'Hide' : 'Details'}
          </Button>
        </TableCell>
      </TableRow>
      <TableRow>
        <TableCell colSpan={10} sx={{ py: 0, borderBottom: state ? undefined : 'none' }}>
          <Collapse in={Boolean(state)} unmountOnExit>
            {state?.loading && <Stack alignItems="center" sx={{ py: 2 }} role="status"><CircularProgress size={24} /></Stack>}
            {state?.error && <Alert severity="error" sx={{ my: 2 }}>{state.error}</Alert>}
            {state?.data && <VisitDetail detail={state.data} isAdmin={isAdmin} />}
          </Collapse>
        </TableCell>
      </TableRow>
    </Fragment>
  );
}
