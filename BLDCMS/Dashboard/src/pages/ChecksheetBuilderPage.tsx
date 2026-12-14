/**
 * Checksheet Builder - one page to configure a Major or Minor checksheet end to end.
 *
 * Everything is kept in a draft (backend table checksheet_builder_drafts, never read by any
 * technician endpoint) until an Admin publishes it; publishing creates equipment, mapping,
 * Minor Inspection equipment, template, fields and applicability in ONE backend transaction
 * (app/services/checksheet_builder_service.py). The existing configuration pages stay available.
 */
import {
  Alert,
  Autocomplete,
  Box,
  Button,
  Checkbox,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Divider,
  FormControl,
  FormControlLabel,
  FormHelperText,
  Grid,
  IconButton,
  InputLabel,
  List,
  ListItem,
  ListItemText,
  MenuItem,
  Paper,
  Radio,
  RadioGroup,
  Select,
  Stack,
  Switch,
  TextField,
  ToggleButton,
  ToggleButtonGroup,
  Tooltip,
  Typography,
} from '@mui/material';
import {
  Add,
  ArrowDownward,
  ArrowUpward,
  CheckCircle,
  ContentCopy,
  Delete,
  DesktopWindows,
  Edit,
  ErrorOutline,
  PhoneAndroid,
  Publish,
  Save,
  WarningAmber,
} from '@mui/icons-material';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useAuth } from '../contexts/AuthContext';
import {
  apiService,
  type BuilderDraftSummary,
  type BuilderEquipmentHit,
  type BuilderOptions,
  type BuilderPublishResult,
  type BuilderSlot,
  type BuilderSourceTemplate,
} from '../services/apiService';
import { getErrorMessage } from '../utils/apiError';
import {
  androidComponent,
  androidFieldNotes,
  appliesToSummary,
  canPublishStatus,
  canSubmitStatus,
  CHECKPOINT_LOCO_HELPER,
  DRAFT_STATUS_LABEL,
  locoTypeEffect,
  duplicateField,
  emptyDocument,
  emptyField,
  FIELD_TYPE_LABEL,
  fieldProblems,
  isMinorInspection,
  moveField,
  NUMERIC_TYPES,
  OPTION_TYPES,
  orderedTree,
  parentChoices,
  parseOptions,
  removeField,
  sameDocument,
  scheduleLabelFrom,
  scheduleLabelParts,
  uncoveredVariants,
  uniqueKey,
  withFamily,
  type BuilderDocument,
  type BuilderField,
  type BuilderPlan,
  type DraftStatus,
  type MinorKind,
} from '../utils/checksheetBuilder';

const KIND_FALLBACK: Record<MinorKind, string> = {
  INSPECTION: 'Minor Inspection',
  TEST_BEFORE: 'Test Before',
  TEST_AFTER: 'Test After',
  TEST_BEFORE_AND_AFTER: 'Test Before and Test After',
};

function Step({ n, title, hint, children }: { n: number; title: string; hint?: string; children: React.ReactNode }) {
  return (
    <Paper sx={{ p: 2.5, mb: 2 }}>
      <Stack direction="row" spacing={1.5} alignItems="center" mb={hint ? 0.5 : 2}>
        <Box sx={{ width: 28, height: 28, borderRadius: '50%', bgcolor: 'primary.main', color: 'primary.contrastText',
          display: 'grid', placeItems: 'center', fontWeight: 700, fontSize: 14 }}>{n}</Box>
        <Typography variant="h6" fontWeight={700}>{title}</Typography>
      </Stack>
      {hint && <Typography variant="body2" color="text.secondary" mb={2} ml={5.5}>{hint}</Typography>}
      {children}
    </Paper>
  );
}

const num = (v: string): number | null => (v.trim() === '' || Number.isNaN(Number(v)) ? null : Number(v));
const txt = (v: string): string | null => (v.trim() === '' ? null : v);

export default function ChecksheetBuilderPage() {
  const { role } = useAuth();
  const isAdmin = role === 'Admin';

  const [options, setOptions] = useState<BuilderOptions | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<BuilderDraftSummary[]>([]);

  const [doc, setDoc] = useState<BuilderDocument>(emptyDocument());
  const [savedDoc, setSavedDoc] = useState<BuilderDocument | null>(null);
  const [draftId, setDraftId] = useState<number | null>(null);
  const [revision, setRevision] = useState<number | null>(null);
  const [status, setStatus] = useState<string>('NEW');
  const [meta, setMeta] = useState<BuilderDraftSummary | null>(null);
  const [sectionFilter, setSectionFilter] = useState<number | ''>('');
  const [statusFilter, setStatusFilter] = useState<string>('OPEN');

  const [plan, setPlan] = useState<BuilderPlan | null>(null);
  const [planning, setPlanning] = useState(false);
  const [saving, setSaving] = useState(false);
  const [banner, setBanner] = useState<{ severity: 'success' | 'error' | 'info'; text: string } | null>(null);

  const [editing, setEditing] = useState<BuilderField | null>(null);
  const [reviewOpen, setReviewOpen] = useState(false);
  const [confirmReplace, setConfirmReplace] = useState<null | (() => void)>(null);

  const readOnly = status === 'PUBLISHED' || status === 'DISCARDED';
  const draftIdRef = useRef<number | null>(null);
  const revisionRef = useRef<number | null>(null);
  draftIdRef.current = draftId;
  revisionRef.current = revision;
  const versionMode = doc.template.mode === 'NEW_VERSION';
  const dirty = !sameDocument(doc, savedDoc ?? emptyDocument(options?.own_section_id ?? null));
  const kindLabel = useCallback(
    (k: MinorKind) => options?.minor_kinds.find((m) => m.value === k)?.label ?? KIND_FALLBACK[k],
    [options],
  );
  const sectionName = (id: number | null) => options?.sections.find((s) => s.id === id)?.name ?? '';

  const loadDrafts = useCallback(async () => {
    try {
      const { data } = await apiService.getBuilderDrafts(
        statusFilter !== 'OPEN', sectionFilter === '' ? null : sectionFilter,
        statusFilter === 'OPEN' || statusFilter === 'ALL' ? null : statusFilter);
      setDrafts(data);
    } catch (err) {
      setBanner({ severity: 'error', text: getErrorMessage(err, 'Unable to load drafts.') });
    }
  }, [sectionFilter, statusFilter]);

  useEffect(() => {
    (async () => {
      try {
        const { data } = await apiService.getBuilderOptions();
        setOptions(data);
        const fresh = emptyDocument(data.own_section_id);
        setDoc(fresh);
        setSavedDoc(fresh);
      } catch (err) {
        setLoadError(getErrorMessage(err, 'Unable to load the Checksheet Builder.'));
      }
    })();
  }, []);

  useEffect(() => { void loadDrafts(); }, [loadDrafts]);

  // Warn before leaving with unsaved edits.
  useEffect(() => {
    if (!dirty || readOnly) return undefined;
    const handler = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ''; };
    window.addEventListener('beforeunload', handler);
    return () => window.removeEventListener('beforeunload', handler);
  }, [dirty, readOnly]);

  // Live validation: the backend plan endpoint writes nothing.
  const planSeq = useRef(0);
  useEffect(() => {
    if (!options || readOnly) return undefined;
    const seq = ++planSeq.current;
    const timer = window.setTimeout(async () => {
      setPlanning(true);
      try {
        const { data } = await apiService.planBuilderDocument(doc);
        if (seq === planSeq.current) setPlan(data);
      } catch (err) {
        if (seq === planSeq.current) {
          setPlan({ valid: false, errors: [getErrorMessage(err, 'Unable to check this checksheet.')], warnings: [],
            compatibility: [], changes: [], requires_admin: [], template_code: null });
        }
      } finally {
        if (seq === planSeq.current) setPlanning(false);
      }
    }, 700);
    return () => window.clearTimeout(timer);
  }, [doc, options, readOnly]);

  const update = (fn: (d: BuilderDocument) => BuilderDocument) => { if (!readOnly) setDoc((d) => fn(d)); };
  const setBasic = (patch: Partial<BuilderDocument['basic']>) => update((d) => ({ ...d, basic: { ...d.basic, ...patch } }));
  const setEquipment = (patch: Partial<BuilderDocument['equipment']>) => update((d) => ({ ...d, equipment: { ...d.equipment, ...patch } }));

  const guardReplace = (action: () => void) => {
    if (dirty && !readOnly) setConfirmReplace(() => action);
    else action();
  };

  const startNew = () => guardReplace(() => {
    const fresh = emptyDocument(options?.own_section_id ?? null);
    setDoc(fresh); setSavedDoc(fresh); setDraftId(null); setRevision(null); setStatus('NEW'); setMeta(null); setPlan(null); setBanner(null);
  });

  const openDraft = (id: number) => guardReplace(async () => {
    try {
      const { data } = await apiService.getBuilderDraft(id);
      setDoc(data.document); setSavedDoc(data.document); setDraftId(data.id); setRevision(data.revision); setStatus(data.status);
      setMeta(data); setPlan(null);
      setBanner(data.status === 'PUBLISHED' ? { severity: 'info', text: 'This draft has been published and is read-only. Clone the published checksheet to change it.' }
        : data.status === 'DISCARDED' ? { severity: 'info', text: 'This draft was discarded and is read-only.' } : null);
    } catch (err) {
      setBanner({ severity: 'error', text: getErrorMessage(err, 'Unable to open the draft.') });
    }
  });

  const loadSource = (templateId: number, mode: 'CLONE' | 'NEW_VERSION') => guardReplace(async () => {
    try {
      const { data } = await apiService.getBuilderTemplateDocument(templateId, mode);
      setDoc(data); setSavedDoc(null); setDraftId(null); setRevision(null); setStatus('NEW'); setMeta(null); setPlan(null);
      setBanner({ severity: 'info', text: mode === 'CLONE'
        ? 'Copied. The original checksheet is not changed; save this as a draft to continue.'
        : 'Loaded as a new version. The current version stays in use until the new one is published.' });
    } catch (err) {
      setBanner({ severity: 'error', text: getErrorMessage(err, 'Unable to load that checksheet.') });
    }
  });

  const save = async (): Promise<boolean> => {
    setSaving(true);
    try {
      const { data } = draftId == null
        ? await apiService.createBuilderDraft(doc)
        : await apiService.updateBuilderDraft(draftId, doc, revision ?? 0);
      setDraftId(data.id); setRevision(data.revision); setStatus(data.status); setDoc(data.document); setSavedDoc(data.document);
      setMeta(data); draftIdRef.current = data.id; revisionRef.current = data.revision;
      setBanner({ severity: 'success', text: 'Draft saved. Technicians do not see drafts.' });
      void loadDrafts();
      return true;
    } catch (err) {
      setBanner({ severity: 'error', text: getErrorMessage(err, 'Unable to save the draft.') });
      return false;
    } finally {
      setSaving(false);
    }
  };

  const discard = async () => {
    if (draftId == null) return;
    try {
      const { data } = await apiService.discardBuilderDraft(draftId);
      setStatus('DISCARDED'); setMeta(data);
      setBanner({ severity: 'info', text: 'Draft discarded. Nothing was published.' });
      void loadDrafts();
    } catch (err) {
      setBanner({ severity: 'error', text: getErrorMessage(err, 'Unable to discard the draft.') });
    }
  };

  const openReview = async () => {
    if ((dirty || draftId == null) && !(await save())) return;
    setReviewOpen(true);
  };

  // Supervisor (or Admin) asks for review. Saves first, so the Admin reviews exactly what is on screen.
  const submitForReview = async () => {
    if ((dirty || draftId == null) && !(await save())) return;
    setSaving(true);
    try {
      const id = draftIdRef.current;
      const rev = revisionRef.current;
      if (id == null || rev == null) return;
      const { data } = await apiService.submitBuilderDraft(id, rev);
      setRevision(data.revision); setStatus(data.status); setMeta(data);
      setBanner({ severity: 'success', text: 'Submitted. An Admin reviews it and either publishes it or returns it with a note.' });
      void loadDrafts();
    } catch (err) {
      setBanner({ severity: 'error', text: getErrorMessage(err, 'Unable to submit the draft.') });
    } finally {
      setSaving(false);
    }
  };

  if (loadError) return <Alert severity="error">{loadError}</Alert>;
  if (!options) return <Box sx={{ display: 'grid', placeItems: 'center', py: 8 }}><CircularProgress /></Box>;

  const b = doc.basic;
  const minorInspection = isMinorInspection(doc);
  const statusLabel = (st: string) => DRAFT_STATUS_LABEL[st as DraftStatus] ?? st;
  const statusOrder = ['SUBMITTED', 'RETURNED', 'DRAFT', 'PUBLISHED', 'DISCARDED'];
  const sortedDrafts = [...drafts].sort((x, y) => statusOrder.indexOf(x.status) - statusOrder.indexOf(y.status));
  const waiting = drafts.filter((d) => d.status === 'SUBMITTED').length;
  const showReturnNote = meta?.review_note && (status === 'RETURNED' || status === 'DRAFT');

  return (
    <Box>
      <Stack direction={{ xs: 'column', md: 'row' }} justifyContent="space-between" alignItems={{ md: 'center' }} spacing={2} mb={2}>
        <Box>
          <Typography variant="h5" fontWeight={700}>Checksheet Builder</Typography>
          <Typography variant="body2" color="text.secondary">
            Configure a Major or Minor checksheet on one page: what it is, which equipment it covers, its checkpoints and
            how it looks on the tablet. Drafts are invisible to technicians until {isAdmin ? 'you publish them' : 'an Admin publishes them'}.
          </Typography>
        </Box>
        <Stack direction="row" spacing={1} flexShrink={0}>
          <Button variant="outlined" startIcon={<Add />} onClick={startNew}>New</Button>
          <Button variant="outlined" startIcon={saving ? <CircularProgress size={16} /> : <Save />}
            disabled={readOnly || saving || (!dirty && draftId != null)} onClick={() => void save()}>
            Save draft
          </Button>
          {isAdmin ? (
            <Button variant="contained" startIcon={<Publish />} disabled={readOnly || saving} onClick={() => void openReview()}>
              Review & publish
            </Button>
          ) : (
            <>
              <Button variant="outlined" disabled={readOnly || saving} onClick={() => void openReview()}>Review changes</Button>
              <Button variant="contained" startIcon={<Publish />} disabled={readOnly || saving || !(status === 'NEW' || canSubmitStatus(status) || dirty)}
                onClick={() => void submitForReview()}>
                Submit for Admin review
              </Button>
            </>
          )}
        </Stack>
      </Stack>

      <Paper sx={{ p: 2, mb: 2 }}>
        <Stack direction={{ xs: 'column', md: 'row' }} spacing={2} alignItems={{ md: 'center' }}>
          {isAdmin && (
            <FormControl size="small" sx={{ minWidth: 150 }}>
              <InputLabel id="cb-filter-section-label">Section</InputLabel>
              <Select labelId="cb-filter-section-label" label="Section" value={sectionFilter}
                onChange={(e) => setSectionFilter(e.target.value === '' ? '' : Number(e.target.value))}>
                <MenuItem value="">All sections</MenuItem>
                {options.sections.map((sct) => <MenuItem key={sct.id} value={sct.id}>{sct.name}</MenuItem>)}
              </Select>
            </FormControl>
          )}
          <FormControl size="small" sx={{ minWidth: 190 }}>
            <InputLabel id="cb-filter-status-label">Show</InputLabel>
            <Select labelId="cb-filter-status-label" label="Show" value={statusFilter} onChange={(e) => setStatusFilter(String(e.target.value))}>
              <MenuItem value="OPEN">Open drafts</MenuItem>
              <MenuItem value="SUBMITTED">Waiting for Admin review</MenuItem>
              <MenuItem value="RETURNED">Returned for correction</MenuItem>
              <MenuItem value="DRAFT">Not yet submitted</MenuItem>
              <MenuItem value="PUBLISHED">Published</MenuItem>
              <MenuItem value="DISCARDED">Discarded</MenuItem>
              <MenuItem value="ALL">All</MenuItem>
            </Select>
          </FormControl>
          <Autocomplete
            size="small"
            sx={{ minWidth: 360, flexGrow: 1 }}
            options={sortedDrafts}
            groupBy={(d) => statusLabel(d.status)}
            getOptionLabel={(d) => `${d.name || 'Untitled'} — ${sectionName(d.section_id) || 'no section'}`}
            isOptionEqualToValue={(x, y) => x.id === y.id}
            renderOption={(props, d) => (
              <li {...props} key={d.id}>
                <Box><Typography variant="body2">{d.name || 'Untitled'} — {sectionName(d.section_id) || 'no section'}</Typography>
                  <Typography variant="caption" color="text.secondary">
                    by {d.created_by_name ?? 'unknown'}{d.submitted_at ? ` · submitted ${new Date(d.submitted_at).toLocaleString()}` : ''}
                  </Typography></Box>
              </li>
            )}
            value={drafts.find((d) => d.id === draftId) ?? null}
            onChange={(_, d) => { if (d) void openDraft(d.id); }}
            renderInput={(params) => <TextField {...params}
              label={isAdmin && waiting ? `Open a draft (${waiting} waiting for review)` : `Open a draft (${drafts.length})`} />}
          />
        </Stack>
        <Stack direction="row" spacing={1} alignItems="center" mt={1.5} flexWrap="wrap" useFlexGap>
          <Chip size="small" label={statusLabel(status)}
            color={status === 'PUBLISHED' ? 'success' : status === 'DISCARDED' ? 'default' : status === 'SUBMITTED' ? 'info' : 'warning'} />
          {dirty && !readOnly && <Chip size="small" variant="outlined" color="warning" label="Unsaved changes" />}
          {meta && (
            <Typography variant="caption" color="text.secondary">
              Created by {meta.created_by_name ?? 'unknown'}
              {meta.updated_by_name && meta.updated_by_name !== meta.created_by_name ? ` · last saved by ${meta.updated_by_name}` : ''}
              {meta.submitted_by_name ? ` · submitted by ${meta.submitted_by_name}` : ''}
              {meta.published_by_name ? ` · published by ${meta.published_by_name}` : ''}
            </Typography>
          )}
          {draftId != null && !readOnly && (
            <Button size="small" color="inherit" onClick={() => void discard()}>Discard draft</Button>
          )}
        </Stack>
      </Paper>

      {showReturnNote && (
        <Alert severity="warning" sx={{ mb: 2 }}>
          <b>Returned for correction by {meta?.reviewed_by_name ?? 'an Admin'}:</b> {meta?.review_note}
          {status === 'DRAFT' && ' (submit again when corrected)'}
        </Alert>
      )}
      {status === 'SUBMITTED' && !isAdmin && (
        <Alert severity="info" sx={{ mb: 2 }}>Waiting for Admin review. Editing and saving takes it back to Draft; submit again afterwards.</Alert>
      )}

      {banner && <Alert severity={banner.severity} sx={{ mb: 2 }} onClose={() => setBanner(null)}>{banner.text}</Alert>}

      <Grid container spacing={2}>
        <Grid item xs={12} lg={7}>
          <StartStep doc={doc} isAdmin={isAdmin} readOnly={readOnly} onLoad={loadSource} />
          <BasicStep doc={doc} options={options} readOnly={readOnly} versionMode={versionMode} kindLabel={kindLabel}
            setBasic={setBasic} update={update} />
          <EquipmentStep doc={doc} options={options} isAdmin={isAdmin} readOnly={readOnly} versionMode={versionMode}
            sectionName={sectionName(b.section_id)} setEquipment={setEquipment} />
          <FieldsStep doc={doc} readOnly={readOnly} onEdit={(f) => setEditing({ ...f, options: [...f.options] })}
            onAdd={(type) => setEditing(emptyField(type))} update={update} />
        </Grid>
        <Grid item xs={12} lg={5}>
          <Box sx={{ position: { lg: 'sticky' }, top: { lg: 80 } }}>
            <ValidationPanel plan={plan} planning={planning} readOnly={readOnly} doc={doc} />
            <PreviewPanel doc={doc} title={b.name} summary={appliesToSummary(doc, kindLabel)} minorInspection={minorInspection} />
          </Box>
        </Grid>
      </Grid>

      {editing && (
        <FieldEditor field={editing} doc={doc} options={options} isAdmin={isAdmin}
          onClose={() => setEditing(null)}
          onSave={(f) => {
            update((d) => {
              const exists = d.fields.some((x) => x.client_id === f.client_id);
              return { ...d, fields: exists ? d.fields.map((x) => (x.client_id === f.client_id ? f : x)) : [...d.fields, f] };
            });
            setEditing(null);
          }} />
      )}

      {reviewOpen && draftId != null && (
        <ReviewDialog draftId={draftId} canPublish={options.can_publish} isAdmin={isAdmin} status={status} meta={meta}
          document={doc} sectionName={sectionName(b.section_id)}
          onClose={() => setReviewOpen(false)}
          onReturned={(d) => {
            setRevision(d.revision); setStatus(d.status); setMeta(d); setReviewOpen(false);
            setBanner({ severity: 'info', text: 'Returned to the section with your note. Nothing was published.' });
            void loadDrafts();
          }}
          onPublished={(r) => {
            setStatus('PUBLISHED');
            void apiService.getBuilderDraft(draftId).then(({ data }) => setMeta(data)).catch(() => undefined);
            setBanner({ severity: 'success', text: r.already_published
              ? 'This draft had already been published; nothing new was written.'
              : `Published${isAdmin && r.template_code ? ` ${r.template_code} v${r.version}` : ''}. Technicians receive it on their next work-list refresh.` });
            void loadDrafts();
          }} />
      )}

      <Dialog open={confirmReplace != null} onClose={() => setConfirmReplace(null)}>
        <DialogTitle>Leave unsaved changes?</DialogTitle>
        <DialogContent><Typography>The changes on this page have not been saved as a draft and will be lost.</Typography></DialogContent>
        <DialogActions>
          <Button onClick={() => setConfirmReplace(null)}>Keep editing</Button>
          <Button color="warning" onClick={() => { const a = confirmReplace; setConfirmReplace(null); a?.(); }}>Discard changes</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}

/* ---------------------------------------------------------------- 1. Start */

function StartStep({ doc, isAdmin, readOnly, onLoad }: {
  doc: BuilderDocument; isAdmin: boolean; readOnly: boolean; onLoad: (id: number, mode: 'CLONE' | 'NEW_VERSION') => void;
}) {
  const [mode, setMode] = useState<'NEW' | 'CLONE' | 'NEW_VERSION'>(doc.template.mode);
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<BuilderSourceTemplate[]>([]);
  const [picked, setPicked] = useState<BuilderSourceTemplate | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => { setMode(doc.template.mode); }, [doc.template.mode]);
  useEffect(() => {
    if (mode === 'NEW') return undefined;
    const t = window.setTimeout(async () => {
      setLoading(true);
      try { setResults((await apiService.searchBuilderTemplates(query)).data); } catch { setResults([]); } finally { setLoading(false); }
    }, 350);
    return () => window.clearTimeout(t);
  }, [query, mode]);

  const describe = (t: BuilderSourceTemplate) =>
    [t.section_name, t.equipment_name ?? t.minor_slot_name, `version ${t.version}`, t.status.toLowerCase()].filter(Boolean).join(' · ');

  return (
    <Step n={1} title="Start" hint="Build a new checksheet, copy an existing one, or prepare the next version of one in use.">
      <ToggleButtonGroup exclusive size="small" value={mode} disabled={readOnly} onChange={(_, v) => v && setMode(v)} sx={{ mb: 2 }}>
        <ToggleButton value="NEW">New checksheet</ToggleButton>
        <ToggleButton value="CLONE">Copy an existing one</ToggleButton>
        <ToggleButton value="NEW_VERSION">New version of one in use</ToggleButton>
      </ToggleButtonGroup>
      {mode === 'NEW' && doc.template.mode !== 'NEW' && (
        <Alert severity="info">Choose <b>New</b> on the toolbar above to start from an empty page.</Alert>
      )}
      {mode !== 'NEW' && (
        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5}>
          <Autocomplete
            fullWidth size="small" options={results} loading={loading} value={picked}
            filterOptions={(x) => x}
            onInputChange={(_, v) => setQuery(v)}
            onChange={(_, v) => setPicked(v)}
            getOptionLabel={(t) => (isAdmin ? `${t.name} (${t.code})` : t.name)}
            isOptionEqualToValue={(a, b2) => a.id === b2.id}
            renderOption={(props, t) => (
              <li {...props} key={t.id}>
                <Box><Typography variant="body2">{t.name}{isAdmin ? ` (${t.code})` : ''}</Typography>
                  <Typography variant="caption" color="text.secondary">{describe(t)}</Typography></Box>
              </li>
            )}
            renderInput={(params) => <TextField {...params} label="Find a checksheet" placeholder="Name, equipment or section" />}
          />
          <Button variant="outlined" disabled={!picked || readOnly} onClick={() => picked && onLoad(picked.id, mode)} sx={{ flexShrink: 0 }}>
            {mode === 'CLONE' ? 'Copy it' : 'Load it'}
          </Button>
        </Stack>
      )}
      {mode === 'NEW_VERSION' && (
        <FormHelperText>
          The version in use keeps serving technicians until the new one is published; then it is archived. Checksheets
          already filled in keep their checkpoints and answers.
        </FormHelperText>
      )}
    </Step>
  );
}

/* ---------------------------------------------------------------- 2. Basic information */

function BasicStep({ doc, options, readOnly, versionMode, kindLabel, setBasic, update }: {
  doc: BuilderDocument; options: BuilderOptions; readOnly: boolean; versionMode: boolean;
  kindLabel: (k: MinorKind) => string;
  setBasic: (p: Partial<BuilderDocument['basic']>) => void;
  update: (fn: (d: BuilderDocument) => BuilderDocument) => void;
}) {
  const b = doc.basic;
  const locked = readOnly || versionMode;
  const models = options.loco_models.filter((m) => !b.technology || !m.technology || m.technology === b.technology).map((m) => m.value);
  return (
    <Step n={2} title="What is this checksheet?" hint={versionMode ? 'A new version keeps the schedule type, section and technology of the version in use.' : undefined}>
      <Grid container spacing={2}>
        <Grid item xs={12} sm={8}>
          <TextField fullWidth size="small" label="Checksheet name" value={b.name} disabled={readOnly} inputProps={{ maxLength: 100 }}
            onChange={(e) => setBasic({ name: e.target.value })} />
        </Grid>
        <Grid item xs={12} sm={4}>
          <FormControl fullWidth size="small" disabled={locked || (options.sections.length <= 1 && b.section_id != null)}>
            <InputLabel id="cb-section-label">Section</InputLabel>
            <Select labelId="cb-section-label" label="Section" value={b.section_id ?? ''} onChange={(e) => setBasic({ section_id: e.target.value === '' ? null : Number(e.target.value) })}>
              {options.sections.map((s) => <MenuItem key={s.id} value={s.id}>{s.name}</MenuItem>)}
            </Select>
          </FormControl>
        </Grid>
        <Grid item xs={12}>
          <TextField fullWidth size="small" label="Description (optional)" value={b.description ?? ''} disabled={readOnly} multiline minRows={1}
            onChange={(e) => setBasic({ description: txt(e.target.value) })} />
        </Grid>
        <Grid item xs={12} sm={6}>
          <Typography variant="caption" color="text.secondary">Schedule</Typography>
          <ToggleButtonGroup fullWidth exclusive size="small" value={b.schedule_family} disabled={locked}
            onChange={(_, v) => v && update((d) => withFamily(d, v, v === 'MINOR' ? d.basic.minor_kind ?? 'INSPECTION' : null))}>
            <ToggleButton value="MAJOR">Major (IOH / TOH)</ToggleButton>
            <ToggleButton value="MINOR">Minor (IA / IB / IC)</ToggleButton>
          </ToggleButtonGroup>
        </Grid>
        <Grid item xs={12} sm={6}>
          <Typography variant="caption" color="text.secondary">Locomotive technology</Typography>
          <ToggleButtonGroup fullWidth exclusive size="small" value={b.technology} disabled={locked}
            onChange={(_, v) => v && setBasic({ technology: v, loco_models: [] })}>
            {options.technologies.map((t) => <ToggleButton key={t.value} value={t.value}>{t.label}</ToggleButton>)}
          </ToggleButtonGroup>
        </Grid>
        {b.schedule_family === 'MINOR' && (
          <>
            <Grid item xs={12} sm={6}>
              <FormControl fullWidth size="small" disabled={locked}>
                <InputLabel id="cb-minor-checksheet-type-label">Minor checksheet type</InputLabel>
                <Select labelId="cb-minor-checksheet-type-label" label="Minor checksheet type" value={b.minor_kind ?? ''}
                  onChange={(e) => update((d) => withFamily(d, 'MINOR', e.target.value as MinorKind))}>
                  {(Object.keys(KIND_FALLBACK) as MinorKind[]).map((k) => <MenuItem key={k} value={k}>{kindLabel(k)}</MenuItem>)}
                </Select>
              </FormControl>
            </Grid>
            <Grid item xs={12} sm={6}>
              <FormControlLabel disabled={readOnly} control={<Switch checked={b.required} onChange={(e) => setBasic({ required: e.target.checked })} />}
                label={b.required ? 'Required for the schedule to complete' : 'Optional'} />
            </Grid>
            <Grid item xs={12}>
              <Typography variant="caption" color="text.secondary">Offered on schedules</Typography>
              <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
                {options.schedule_variants.map((v) => {
                  const on = b.schedule_variants.includes(v);
                  return <Chip key={v} label={v} clickable={!readOnly} color={on ? 'primary' : 'default'} variant={on ? 'filled' : 'outlined'}
                    icon={on ? <CheckCircle /> : undefined}
                    onClick={() => !readOnly && setBasic({ schedule_variants: on ? b.schedule_variants.filter((x) => x !== v) : [...b.schedule_variants, v] })} />;
                })}
              </Stack>
            </Grid>
          </>
        )}
        {b.schedule_family === 'MAJOR' && (
          <Grid item xs={12} sm={6}>
            <TextField fullWidth size="small" label="Maintenance type (optional)" placeholder="e.g. GC, OVERHAUL" disabled={locked}
              value={b.maintenance_type ?? ''} inputProps={{ maxLength: 20 }}
              helperText="Only needed when one equipment has two different Major checksheets."
              onChange={(e) => setBasic({ maintenance_type: txt(e.target.value.toUpperCase()) })} />
          </Grid>
        )}
        <Grid item xs={12} sm={b.schedule_family === 'MAJOR' ? 6 : 12}>
          <Autocomplete multiple size="small" options={models} value={b.loco_models} disabled={readOnly}
            onChange={(_, v) => setBasic({ loco_models: v })}
            renderInput={(params) => <TextField {...params} label={locoTypeEffect(doc).label}
              helperText={locoTypeEffect(doc).helper} />} />
        </Grid>
      </Grid>
    </Step>
  );
}

/* ---------------------------------------------------------------- 3. Equipment */

function EquipmentStep({ doc, options, isAdmin, readOnly, versionMode, sectionName, setEquipment }: {
  doc: BuilderDocument; options: BuilderOptions; isAdmin: boolean; readOnly: boolean; versionMode: boolean; sectionName: string;
  setEquipment: (p: Partial<BuilderDocument['equipment']>) => void;
}) {
  const b = doc.basic;
  const e = doc.equipment;
  const locked = readOnly || versionMode;
  const [query, setQuery] = useState('');
  const [hits, setHits] = useState<BuilderEquipmentHit[]>([]);
  const [selected, setSelected] = useState<BuilderEquipmentHit | null>(null);
  const [slots, setSlots] = useState<BuilderSlot[]>([]);
  const [slotError, setSlotError] = useState<string | null>(null);

  useEffect(() => {
    if (b.schedule_family !== 'MAJOR' || e.mode !== 'EXISTING') return undefined;
    const t = window.setTimeout(async () => {
      try { setHits((await apiService.searchBuilderEquipment(query, b.technology)).data); } catch { setHits([]); }
    }, 300);
    return () => window.clearTimeout(t);
  }, [query, b.schedule_family, b.technology, e.mode]);

  // Resolve the saved equipment id to its name and mappings when a draft is opened.
  useEffect(() => {
    if (e.equipment_id == null) { setSelected(null); return; }
    if (selected?.id === e.equipment_id) return;
    const found = hits.find((h) => h.id === e.equipment_id);
    if (found) { setSelected(found); return; }
    void apiService.searchBuilderEquipment('', b.technology).then(({ data }) => {
      setSelected(data.find((h) => h.id === e.equipment_id) ?? null);
    }).catch(() => undefined);
  }, [e.equipment_id]); // eslint-disable-line react-hooks/exhaustive-deps

  const minorInspection = isMinorInspection(doc);
  useEffect(() => {
    if (!minorInspection || b.section_id == null || !b.technology) { setSlots([]); return; }
    apiService.getBuilderSlots(b.section_id, b.technology)
      .then(({ data }) => { setSlots(data); setSlotError(null); })
      .catch((err) => setSlotError(getErrorMessage(err, 'Unable to load Minor Inspection equipment.')));
  }, [minorInspection, b.section_id, b.technology]);

  if (b.schedule_family === 'MINOR' && !minorInspection) {
    return (
      <Step n={3} title="Equipment">
        <Alert severity="info">{KIND_FALLBACK[b.minor_kind ?? 'TEST_BEFORE']} checksheets belong to the section as a whole; no equipment is needed.</Alert>
      </Step>
    );
  }

  if (minorInspection) {
    return (
      <Step n={3} title="Minor Inspection equipment" hint="The equipment entry on the Minor Inspection work list this checksheet is filled for.">
        {(!b.section_id || !b.technology) && <Alert severity="info" sx={{ mb: 2 }}>Choose the section and technology first.</Alert>}
        {slotError && <Alert severity="error" sx={{ mb: 2 }}>{slotError}</Alert>}
        <RadioGroup row value={e.slot_mode} onChange={(ev) => setEquipment({ slot_mode: ev.target.value as 'EXISTING' | 'NEW', slot_id: null })}>
          <FormControlLabel value="EXISTING" disabled={locked} control={<Radio />} label="Existing equipment" />
          <FormControlLabel value="NEW" disabled={locked} control={<Radio />}
            label={options.can_create_equipment ? 'Add new equipment' : 'Propose new equipment'} />
        </RadioGroup>
        {e.slot_mode === 'NEW' && !options.can_create_equipment && (
          <Alert severity="info" sx={{ mb: 1.5 }}>Proposal only: nothing is created now. An Admin reviews it and creates the equipment when publishing.</Alert>
        )}
        {e.slot_mode === 'EXISTING' ? (
          <Autocomplete size="small" options={slots} disabled={locked || !b.section_id || !b.technology}
            value={slots.find((s) => s.id === e.slot_id) ?? null}
            getOptionLabel={(s) => s.name}
            onChange={(_, s) => setEquipment({ slot_id: s?.id ?? null })}
            renderOption={(props, s) => (
              <li {...props} key={s.id}><Box><Typography variant="body2">{s.name}</Typography>
                {s.loco_models?.length ? <Typography variant="caption" color="text.secondary">{s.loco_models.join(', ')}</Typography> : null}</Box></li>
            )}
            renderInput={(params) => <TextField {...params} label={`Equipment in ${sectionName || 'the section'}`} />} />
        ) : (
          <Grid container spacing={2}>
            <Grid item xs={12} sm={7}><TextField fullWidth size="small" label="Equipment name" disabled={locked} value={e.new_slot_name ?? ''}
              onChange={(ev) => setEquipment({ new_slot_name: txt(ev.target.value) })} /></Grid>
            <Grid item xs={12} sm={5}><TextField fullWidth size="small" label="Short code" disabled={locked} value={e.new_slot_code ?? ''}
              helperText="Capital letters, digits and _" inputProps={{ maxLength: 40 }}
              onChange={(ev) => setEquipment({ new_slot_code: txt(ev.target.value.toUpperCase().replace(/[^A-Z0-9_]/g, '')) })} /></Grid>
          </Grid>
        )}
        {isAdmin && (
          <TextField sx={{ mt: 2 }} size="small" label="Performa variant (optional)" disabled={locked} value={e.performa_variant ?? ''}
            helperText="Only when one equipment needs two different performas." onChange={(ev) => setEquipment({ performa_variant: txt(ev.target.value) })} />
        )}
      </Step>
    );
  }

  const thisMapping = selected?.mappings.find((m) => m.section_id === b.section_id);
  const otherMappings = selected?.mappings.filter((m) => m.section_id !== b.section_id && m.is_active) ?? [];
  return (
    <Step n={3} title="Equipment" hint="Major checksheets are filled per equipment, or once per section for a section-level checksheet.">
      <RadioGroup row value={e.mode} onChange={(ev) => setEquipment({ mode: ev.target.value as 'NONE' | 'EXISTING' | 'NEW', equipment_id: null, allow_shared_mapping: false })}>
        <FormControlLabel value="EXISTING" disabled={locked} control={<Radio />} label="Existing equipment" />
        <FormControlLabel value="NEW" disabled={locked} control={<Radio />}
          label={options.can_create_equipment ? 'Add new equipment' : 'Propose new equipment'} />
        <FormControlLabel value="NONE" disabled={locked} control={<Radio />} label="Section-level (no equipment)" />
      </RadioGroup>
      {e.mode === 'EXISTING' && (
        <>
          <Autocomplete size="small" options={hits} value={selected} disabled={locked} filterOptions={(x) => x}
            getOptionLabel={(h) => (isAdmin ? `${h.name} (${h.code})` : h.name)}
            isOptionEqualToValue={(a, c) => a.id === c.id}
            onInputChange={(_, v) => setQuery(v)}
            onChange={(_, h) => { setSelected(h); setEquipment({ equipment_id: h?.id ?? null, allow_shared_mapping: false }); }}
            renderOption={(props, h) => (
              <li {...props} key={h.id}><Box><Typography variant="body2">{h.name}{isAdmin ? ` (${h.code})` : ''}</Typography>
                <Typography variant="caption" color="text.secondary">
                  {h.mappings.length ? h.mappings.map((m) => `${m.section_name ?? '?'}${m.is_active ? '' : ' (inactive)'}`).join(', ') : 'Not in any section yet'}
                </Typography></Box></li>
            )}
            renderInput={(params) => <TextField {...params} label="Search equipment" placeholder="Name or code" />} />
          {selected && (
            <Box mt={1.5}>
              {thisMapping?.is_active && <Alert severity="success">Already listed under {sectionName}. No mapping change needed.</Alert>}
              {thisMapping && !thisMapping.is_active && (
                <Alert severity="error">Its listing under {sectionName} is switched off. Switch it back on in Section–Equipment Mapping first; the builder never re-activates it.</Alert>
              )}
              {!thisMapping && otherMappings.length > 0 && (
                <Alert severity="warning">
                  Shared equipment: already listed under {otherMappings.map((m) => m.section_name).join(', ')}. Those listings are not changed.
                  <FormControlLabel sx={{ display: 'block', mt: 1 }} disabled={locked}
                    control={<Checkbox checked={e.allow_shared_mapping} onChange={(ev) => setEquipment({ allow_shared_mapping: ev.target.checked })} />}
                    label={isAdmin ? `Also list it under ${sectionName || 'this section'}`
                      : `Propose also listing it under ${sectionName || 'this section'} (an Admin confirms when publishing)`} />
                </Alert>
              )}
              {!thisMapping && otherMappings.length === 0 && (
                <Alert severity="info">It will be listed under {sectionName || 'the chosen section'} when published.</Alert>
              )}
            </Box>
          )}
        </>
      )}
      {e.mode === 'NEW' && (
        <Grid container spacing={2}>
          <Grid item xs={12} sm={7}><TextField fullWidth size="small" label="Equipment name" disabled={locked} value={e.new_name ?? ''}
            onChange={(ev) => setEquipment({ new_name: txt(ev.target.value) })} /></Grid>
          <Grid item xs={12} sm={5}><TextField fullWidth size="small" label="Equipment code" disabled={locked} value={e.new_code ?? ''}
            onChange={(ev) => setEquipment({ new_code: txt(ev.target.value.toUpperCase()) })} /></Grid>
          <Grid item xs={12}><TextField fullWidth size="small" label="Description (optional)" disabled={locked} value={e.new_description ?? ''}
            onChange={(ev) => setEquipment({ new_description: txt(ev.target.value) })}
            helperText={options.can_create_equipment
              ? `Created and listed under ${sectionName || 'the chosen section'} only when the checksheet is published. Duplicates are checked.`
              : `Proposal only: an Admin reviews it and creates it under ${sectionName || 'the chosen section'} when publishing. Duplicates are checked now.`} /></Grid>
        </Grid>
      )}
      {e.mode === 'NONE' && <Alert severity="info">Filled once per visit for {sectionName || 'the section'}.</Alert>}
    </Step>
  );
}

/* ---------------------------------------------------------------- 4. Fields */

function FieldsStep({ doc, readOnly, onEdit, onAdd, update }: {
  doc: BuilderDocument; readOnly: boolean; onEdit: (f: BuilderField) => void; onAdd: (type: string) => void;
  update: (fn: (d: BuilderDocument) => BuilderDocument) => void;
}) {
  const rows = orderedTree(doc.fields);
  const missing = uncoveredVariants(doc);
  const versionMode = doc.template.mode === 'NEW_VERSION';
  return (
    <Step n={4} title="Checkpoints" hint="Add the checkpoints technicians fill in. Use headings to group them; headings can be nested.">
      <Stack direction="row" spacing={1} mb={2}>
        <Button size="small" variant="contained" startIcon={<Add />} disabled={readOnly} onClick={() => onAdd('text')}>Add checkpoint</Button>
        <Button size="small" variant="outlined" startIcon={<Add />} disabled={readOnly} onClick={() => onAdd('group')}>Add heading</Button>
      </Stack>
      {missing.length > 0 && <Alert severity="warning" sx={{ mb: 1.5 }}>No checkpoint appears on {missing.join(', ')} yet.</Alert>}
      {rows.length === 0 && <Typography color="text.secondary" variant="body2">No checkpoints yet.</Typography>}
      <List dense disablePadding>
        {rows.map(({ field: f, depth }) => {
          const problems = fieldProblems(f, doc);
          const notes = androidFieldNotes(f);
          const heading = f.field_type === 'group';
          return (
            <ListItem key={f.client_id} divider sx={{ pl: 1 + depth * 3, bgcolor: heading ? 'action.hover' : undefined, alignItems: 'flex-start' }}
              secondaryAction={!readOnly && !f.instance_metadata && (
                <Stack direction="row">
                  <Tooltip title="Move up"><IconButton size="small" onClick={() => update((d) => ({ ...d, fields: moveField(d.fields, f.client_id, -1) }))}><ArrowUpward fontSize="small" /></IconButton></Tooltip>
                  <Tooltip title="Move down"><IconButton size="small" onClick={() => update((d) => ({ ...d, fields: moveField(d.fields, f.client_id, 1) }))}><ArrowDownward fontSize="small" /></IconButton></Tooltip>
                  <Tooltip title="Duplicate"><IconButton size="small" onClick={() => update((d) => ({ ...d, fields: duplicateField(d.fields, f.client_id) }))}><ContentCopy fontSize="small" /></IconButton></Tooltip>
                  <Tooltip title="Edit"><IconButton size="small" onClick={() => onEdit(f)}><Edit fontSize="small" /></IconButton></Tooltip>
                  <Tooltip title={versionMode && f.source_field_id != null ? 'Remove from the new version (filled checksheets keep it)' : heading ? 'Remove heading and everything under it' : 'Remove'}>
                    <IconButton size="small" onClick={() => update((d) => ({ ...d, fields: removeField(d.fields, f.client_id) }))}><Delete fontSize="small" /></IconButton>
                  </Tooltip>
                </Stack>
              )}>
              <ListItemText sx={{ pr: 22 }}
                primary={
                  <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
                    <Typography fontWeight={heading ? 700 : 500}>{f.field_label || <i>Untitled</i>}{!heading && f.required ? ' *' : ''}</Typography>
                    {!heading && <Chip size="small" variant="outlined" label={FIELD_TYPE_LABEL[f.field_type] ?? f.field_type} />}
                    {f.unit && <Chip size="small" variant="outlined" label={f.unit} />}
                    {f.schedule_label && <Chip size="small" color="primary" variant="outlined" label={f.schedule_label} />}
                    {f.loco_models?.length ? <Chip size="small" variant="outlined" label={f.loco_models.join(', ')} /> : null}
                    {f.instance_metadata && <Chip size="small" label="Identification (kept as is)" />}
                    {notes.length > 0 && <Tooltip title={notes.join(' ')}><WarningAmber fontSize="small" color="warning" /></Tooltip>}
                  </Stack>
                }
                secondary={problems.length ? <Typography variant="caption" color="error">{problems.join(' ')}</Typography> : f.help_text} />
            </ListItem>
          );
        })}
      </List>
    </Step>
  );
}

function FieldEditor({ field, doc, options, isAdmin, onClose, onSave }: {
  field: BuilderField; doc: BuilderDocument; options: BuilderOptions; isAdmin: boolean;
  onClose: () => void; onSave: (f: BuilderField) => void;
}) {
  const [f, setF] = useState<BuilderField>(field);
  const [optionText, setOptionText] = useState(field.options.join('\n'));
  const [keyTouched, setKeyTouched] = useState(Boolean(field.field_key));
  const isNew = !doc.fields.some((x) => x.client_id === field.client_id);
  const heading = f.field_type === 'group';
  const minorInspection = isMinorInspection(doc);
  const set = (patch: Partial<BuilderField>) => setF((cur) => ({ ...cur, ...patch }));
  const candidate = { ...f, options: OPTION_TYPES.has(f.field_type) ? parseOptions(optionText) : [] };
  const docForCheck = { ...doc, fields: isNew ? [...doc.fields, candidate] : doc.fields.map((x) => (x.client_id === f.client_id ? candidate : x)) };
  const problems = fieldProblems(candidate, docForCheck);
  const parents = parentChoices(doc.fields, isNew ? null : f.client_id);
  const scheduleParts = scheduleLabelParts(f.schedule_label);
  const models = options.loco_models.filter((m) => !doc.basic.technology || !m.technology || m.technology === doc.basic.technology).map((m) => m.value);

  return (
    <Dialog open fullWidth maxWidth="md" onClose={onClose}>
      <DialogTitle>{isNew ? (heading ? 'Add heading' : 'Add checkpoint') : heading ? 'Edit heading' : 'Edit checkpoint'}</DialogTitle>
      <DialogContent dividers>
        <Grid container spacing={2}>
          <Grid item xs={12} sm={8}>
            <TextField autoFocus fullWidth size="small" label={heading ? 'Heading text' : 'Checkpoint (what to check)'} value={f.field_label}
              onChange={(e) => set({ field_label: e.target.value, ...(keyTouched ? {} : { field_key: uniqueKey(e.target.value, doc.fields, f.client_id) }) })} />
          </Grid>
          <Grid item xs={12} sm={4}>
            <FormControl fullWidth size="small">
              <InputLabel id="cb-answer-type-label">Answer type</InputLabel>
              <Select labelId="cb-answer-type-label" label="Answer type" value={f.field_type} onChange={(e) => set({ field_type: String(e.target.value), required: e.target.value === 'group' ? false : f.required })}>
                {options.field_types.map((t) => (
                  <MenuItem key={t} value={t}>{FIELD_TYPE_LABEL[t] ?? t}<Typography component="span" variant="caption" color="text.secondary" ml={1}>Tablet: {androidComponent(t)}</Typography></MenuItem>
                ))}
              </Select>
            </FormControl>
          </Grid>
          <Grid item xs={12} sm={6}>
            <FormControl fullWidth size="small">
              <InputLabel id="cb-under-heading-label">Under heading</InputLabel>
              <Select labelId="cb-under-heading-label" label="Under heading" value={f.parent_client_id ?? ''} onChange={(e) => set({ parent_client_id: e.target.value === '' ? null : String(e.target.value) })}>
                <MenuItem value="">(top level)</MenuItem>
                {parents.map((p) => <MenuItem key={p.client_id} value={p.client_id}>{p.field_label || 'Untitled heading'}</MenuItem>)}
              </Select>
            </FormControl>
          </Grid>
          {!heading && (
            <Grid item xs={12} sm={6}>
              <FormControlLabel control={<Switch checked={f.required} onChange={(e) => set({ required: e.target.checked })} />} label="Mandatory" />
            </Grid>
          )}
          {!heading && NUMERIC_TYPES.has(f.field_type) && (
            <>
              <Grid item xs={6} sm={3}><TextField fullWidth size="small" type="number" label="Minimum" value={f.min_value ?? ''} onChange={(e) => set({ min_value: num(e.target.value) })} /></Grid>
              <Grid item xs={6} sm={3}><TextField fullWidth size="small" type="number" label="Maximum" value={f.max_value ?? ''} onChange={(e) => set({ max_value: num(e.target.value) })} /></Grid>
              <Grid item xs={6} sm={3}><TextField fullWidth size="small" type="number" label="Decimal places" value={f.decimal_precision ?? ''} inputProps={{ min: 0, max: 6 }}
                onChange={(e) => set({ decimal_precision: num(e.target.value) })} /></Grid>
            </>
          )}
          {!heading && (
            <>
              <Grid item xs={6} sm={3}><TextField fullWidth size="small" label="Unit" placeholder="V, MΩ, mm" value={f.unit ?? ''} onChange={(e) => set({ unit: txt(e.target.value) })} /></Grid>
              <Grid item xs={12} sm={6}><TextField fullWidth size="small" label="Standard / expected value" value={f.standard_value ?? ''} onChange={(e) => set({ standard_value: txt(e.target.value) })} /></Grid>
              <Grid item xs={12} sm={6}><TextField fullWidth size="small" label="Default value" value={f.default_value ?? ''} onChange={(e) => set({ default_value: txt(e.target.value) })}
                helperText="Not pre-filled on Android 1.13." /></Grid>
            </>
          )}
          {OPTION_TYPES.has(f.field_type) && (
            <Grid item xs={12}><TextField fullWidth multiline minRows={3} size="small" label="Choices (one per line)" value={optionText} onChange={(e) => setOptionText(e.target.value)} /></Grid>
          )}
          <Grid item xs={12}><TextField fullWidth multiline size="small" label="Instructions for the technician (optional)" value={f.help_text ?? ''} onChange={(e) => set({ help_text: txt(e.target.value) })} /></Grid>
          {minorInspection && !heading && !f.instance_metadata && (
            <Grid item xs={12}>
              <Typography variant="caption" color="text.secondary">Appears on schedules</Typography>
              <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
                {options.schedule_variants.map((v) => {
                  const on = scheduleParts.includes(v);
                  return <Chip key={v} label={v} clickable color={on ? 'primary' : 'default'} variant={on ? 'filled' : 'outlined'}
                    onClick={() => set({ schedule_label: scheduleLabelFrom(on ? scheduleParts.filter((x) => x !== v) : [...scheduleParts, v]) })} />;
                })}
              </Stack>
            </Grid>
          )}
          {!heading && (
            <Grid item xs={12}>
              <Autocomplete multiple size="small" options={models} value={f.loco_models ?? []} onChange={(_, v) => set({ loco_models: v.length ? v : null })}
                renderInput={(params) => <TextField {...params} label="Locomotive types this checkpoint applies to (optional)"
                  helperText={f.required && f.loco_models?.length ? 'Android 1.13 cannot limit a mandatory checkpoint to locomotive types; make it optional or remove the types.'
                    : f.loco_models?.length ? CHECKPOINT_LOCO_HELPER : 'Leave empty for all locomotives.'}
                  error={Boolean(f.required && f.loco_models?.length && f.source_field_id == null)} />} />
            </Grid>
          )}
          {isAdmin && (
            <>
              <Grid item xs={12}><Divider><Typography variant="caption" color="text.secondary">Advanced</Typography></Divider></Grid>
              <Grid item xs={12} sm={4}><TextField fullWidth size="small" label="Field key" value={f.field_key}
                onChange={(e) => { setKeyTouched(true); set({ field_key: e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, '_') }); }} /></Grid>
              <Grid item xs={12} sm={4}><TextField fullWidth size="small" label="Reference (RDSO / manual)" value={f.authority_reference ?? ''} onChange={(e) => set({ authority_reference: txt(e.target.value) })} /></Grid>
              <Grid item xs={12} sm={4}><TextField fullWidth size="small" label="Validation message" value={f.validation_message ?? ''} onChange={(e) => set({ validation_message: txt(e.target.value) })}
                helperText="Shown on desktop only." /></Grid>
            </>
          )}
        </Grid>
        {problems.length > 0 && <Alert severity="error" sx={{ mt: 2 }}>{problems.join(' ')}</Alert>}
        {androidFieldNotes(candidate).length > 0 && <Alert severity="warning" sx={{ mt: 1 }}>Tablet: {androidFieldNotes(candidate).join(' ')}</Alert>}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={!f.field_label.trim()} onClick={() => onSave({ ...candidate, field_key: candidate.field_key || uniqueKey(candidate.field_label, doc.fields, f.client_id) })}>
          {isNew ? 'Add' : 'Apply'}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

/* ---------------------------------------------------------------- Validation + preview */

function ValidationPanel({ plan, planning, readOnly, doc }: { plan: BuilderPlan | null; planning: boolean; readOnly: boolean; doc: BuilderDocument }) {
  if (readOnly) return null;
  return (
    <Paper sx={{ p: 2, mb: 2 }}>
      <Stack direction="row" spacing={1} alignItems="center" mb={1}>
        <Typography variant="subtitle1" fontWeight={700}>Checks</Typography>
        {planning && <CircularProgress size={14} />}
        {plan && !planning && (plan.valid
          ? <Chip size="small" color="success" icon={<CheckCircle />} label="Ready to publish" />
          : <Chip size="small" color="error" icon={<ErrorOutline />} label={`${plan.errors.length} to fix`} />)}
      </Stack>
      {!plan && <Typography variant="body2" color="text.secondary">Checking…</Typography>}
      {plan && doc && (
        <Stack spacing={1}>
          {plan.errors.map((t) => <Alert key={`e${t}`} severity="error" sx={{ py: 0 }}>{t}</Alert>)}
          {plan.requires_admin.map((t) => <Alert key={`a${t}`} severity="info" sx={{ py: 0 }}>Needs an Admin: {t}</Alert>)}
          {plan.warnings.map((t) => <Alert key={`w${t}`} severity="warning" sx={{ py: 0 }}>{t}</Alert>)}
          {plan.compatibility.length > 0 && (
            <Alert severity="info" icon={<PhoneAndroid />} sx={{ py: 0 }}>
              <b>Tablet (Android 1.13)</b>
              <ul style={{ margin: 0, paddingLeft: 18 }}>{plan.compatibility.map((t) => <li key={t}>{t}</li>)}</ul>
            </Alert>
          )}
        </Stack>
      )}
    </Paper>
  );
}

function PreviewPanel({ doc, title, summary, minorInspection }: { doc: BuilderDocument; title: string; summary: string; minorInspection: boolean }) {
  const [view, setView] = useState<'android' | 'desktop'>('android');
  const [variant, setVariant] = useState<string>('');
  const rows = useMemo(() => {
    const tree = orderedTree(doc.fields);
    if (!minorInspection || !variant) return tree;
    return tree.filter(({ field: f }) => f.field_type === 'group' || f.instance_metadata || scheduleLabelParts(f.schedule_label).includes(variant));
  }, [doc.fields, minorInspection, variant]);

  return (
    <Paper sx={{ p: 2 }}>
      <Stack direction="row" justifyContent="space-between" alignItems="center" mb={1.5} spacing={1}>
        <Typography variant="subtitle1" fontWeight={700}>Preview</Typography>
        <Stack direction="row" spacing={1} alignItems="center">
          {minorInspection && doc.basic.schedule_variants.length > 0 && (
            <Select size="small" displayEmpty inputProps={{ "aria-label": "Preview schedule" }} value={variant} onChange={(e) => setVariant(String(e.target.value))} sx={{ minWidth: 110 }}>
              <MenuItem value="">All schedules</MenuItem>
              {doc.basic.schedule_variants.map((v) => <MenuItem key={v} value={v}>{v}</MenuItem>)}
            </Select>
          )}
          <ToggleButtonGroup exclusive size="small" value={view} onChange={(_, v) => v && setView(v)}>
            <ToggleButton value="android"><Tooltip title="Tablet (Android)"><PhoneAndroid fontSize="small" /></Tooltip></ToggleButton>
            <ToggleButton value="desktop"><Tooltip title="Desktop"><DesktopWindows fontSize="small" /></Tooltip></ToggleButton>
          </ToggleButtonGroup>
        </Stack>
      </Stack>
      {view === 'android' ? (
        <Box sx={{ mx: 'auto', width: 340, maxWidth: '100%', border: '10px solid', borderColor: 'grey.800', borderRadius: 4, bgcolor: '#f5f5f5', overflow: 'hidden' }}>
          <Box sx={{ bgcolor: 'primary.main', color: 'primary.contrastText', px: 1.5, py: 1 }}>
            <Typography fontWeight={700} fontSize={15} noWrap>{title || 'Untitled checksheet'}</Typography>
            <Typography fontSize={11} sx={{ opacity: 0.85 }}>{summary}</Typography>
          </Box>
          <Box sx={{ p: 1, maxHeight: 520, overflowY: 'auto' }}>
            {rows.length === 0 && <Typography variant="caption" color="text.secondary">Checkpoints appear here.</Typography>}
            {rows.map(({ field: f, depth }) => <AndroidRow key={f.client_id} f={f} depth={depth} />)}
          </Box>
        </Box>
      ) : (
        <Box>
          <Typography fontWeight={700}>{title || 'Untitled checksheet'}</Typography>
          <Typography variant="caption" color="text.secondary">{summary}</Typography>
          <Box component="table" sx={{ width: '100%', borderCollapse: 'collapse', mt: 1, '& td, & th': { border: '1px solid', borderColor: 'divider', p: 0.75, fontSize: 13, textAlign: 'left' } }}>
            <thead><tr><th>Checkpoint</th><th>Standard</th><th>Answer</th></tr></thead>
            <tbody>
              {rows.map(({ field: f, depth }) => f.field_type === 'group' ? (
                <tr key={f.client_id}><td colSpan={3} style={{ fontWeight: 700, paddingLeft: 6 + depth * 14, background: 'rgba(0,0,0,0.04)' }}>{f.field_label}</td></tr>
              ) : (
                <tr key={f.client_id}>
                  <td style={{ paddingLeft: 6 + depth * 14 }}>{f.field_label}{f.required ? ' *' : ''}{f.help_text && <div style={{ fontSize: 11, opacity: 0.7 }}>{f.help_text}</div>}</td>
                  <td>{f.standard_value ?? (f.min_value != null || f.max_value != null ? `${f.min_value ?? '…'} – ${f.max_value ?? '…'}` : '')}{f.unit ? ` ${f.unit}` : ''}</td>
                  <td>{FIELD_TYPE_LABEL[f.field_type] ?? f.field_type}{OPTION_TYPES.has(f.field_type) ? `: ${f.options.join(' / ')}` : ''}</td>
                </tr>
              ))}
            </tbody>
          </Box>
        </Box>
      )}
    </Paper>
  );
}

function AndroidRow({ f, depth }: { f: BuilderField; depth: number }) {
  const component = androidComponent(f.field_type);
  const notes = androidFieldNotes(f);
  if (f.field_type === 'group') {
    return <Typography sx={{ mt: 1, mb: 0.5, ml: depth * 1.5, fontWeight: 700, fontSize: 13, color: 'primary.main', textTransform: 'uppercase' }}>{f.field_label}</Typography>;
  }
  const label = `${f.field_label || 'Untitled'}${f.required ? ' *' : ''}`;
  const box = (content: React.ReactNode) => (
    <Box sx={{ border: '1px solid', borderColor: 'grey.400', borderRadius: 1, px: 1, py: 0.75, bgcolor: 'white', display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 13, color: 'text.secondary' }}>
      {content}{f.unit && <span style={{ fontWeight: 600 }}>{f.unit}</span>}
    </Box>
  );
  return (
    <Box sx={{ bgcolor: 'white', borderRadius: 1.5, p: 1, mb: 0.75, ml: depth * 1.5, boxShadow: 1, outline: component === 'Not supported' ? '2px solid red' : undefined }}>
      <Typography fontSize={13} fontWeight={600} mb={0.5}>{label}</Typography>
      {f.standard_value && <Typography fontSize={11} color="text.secondary">Standard: {f.standard_value}</Typography>}
      {component === 'Tick box' && <FormControlLabel control={<Checkbox size="small" disabled />} label={<Typography fontSize={12}>Done</Typography>} />}
      {component === 'Yes / No switch' && <FormControlLabel control={<Switch size="small" disabled />} label={<Typography fontSize={12}>No / Yes</Typography>} />}
      {component === 'Dropdown' && box(<span>{f.options[0] ? `${f.options.join(' · ')}` : 'Select…'} ▾</span>)}
      {component === 'Date picker' && box(<span>dd-mm-yyyy 📅</span>)}
      {component === 'Number keypad' && box(<span>{f.min_value != null || f.max_value != null ? `${f.min_value ?? ''} … ${f.max_value ?? ''}` : '0.0'}</span>)}
      {(component === 'Text box' || component === 'Multi-line text box') && box(<span style={{ minHeight: component === 'Text box' ? undefined : 36 }}>Enter text</span>)}
      {component === 'Not supported' && <Typography fontSize={12} color="error">Android cannot show this field.</Typography>}
      {f.help_text && <Typography fontSize={11} color="text.secondary" mt={0.5}>{f.help_text}</Typography>}
      {notes.length > 0 && <Typography fontSize={10.5} color="warning.dark" mt={0.5}>⚠ {notes.join(' ')}</Typography>}
    </Box>
  );
}

/* ---------------------------------------------------------------- Review & publish */

function ReviewDialog({ draftId, canPublish, isAdmin, status, meta, document: doc, sectionName, onClose, onPublished, onReturned }: {
  draftId: number; canPublish: boolean; isAdmin: boolean; status: string; meta: BuilderDraftSummary | null;
  document: BuilderDocument; sectionName: string;
  onClose: () => void; onPublished: (r: BuilderPublishResult) => void; onReturned: (d: BuilderDraftSummary) => void;
}) {
  const [plan, setPlan] = useState<BuilderPlan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [publishing, setPublishing] = useState(false);
  const [result, setResult] = useState<BuilderPublishResult | null>(null);
  const [returning, setReturning] = useState(false);
  const [note, setNote] = useState('');
  const inFlight = useRef(false);

  useEffect(() => {
    apiService.planBuilderDraft(draftId).then(({ data }) => setPlan(data)).catch((err) => setError(getErrorMessage(err, 'Unable to review the draft.')));
  }, [draftId]);

  const publish = async () => {
    if (!plan || plan.revision == null || inFlight.current) return; // one request per click, even on double-click
    inFlight.current = true;
    setPublishing(true);
    setError(null);
    try {
      const { data } = await apiService.publishBuilderDraft(draftId, plan.revision);
      setResult(data);
      onPublished(data);
    } catch (err) {
      setError(getErrorMessage(err, 'Publishing failed. Nothing was changed.'));
      inFlight.current = false;
    } finally {
      setPublishing(false);
    }
  };

  const sendBack = async () => {
    if (!plan || plan.revision == null || inFlight.current || !note.trim()) return;
    inFlight.current = true;
    setPublishing(true);
    setError(null);
    try {
      const { data } = await apiService.returnBuilderDraft(draftId, plan.revision, note.trim());
      onReturned(data);
    } catch (err) {
      setError(getErrorMessage(err, 'Unable to return the draft.'));
      inFlight.current = false;
    } finally {
      setPublishing(false);
    }
  };

  const rows = orderedTree(doc.fields);
  const publishable = canPublishStatus(status);
  const loco = locoTypeEffect(doc);

  return (
    <Dialog open fullWidth maxWidth="md" onClose={publishing ? undefined : onClose}>
      <DialogTitle>{result ? 'Published' : returning ? 'Return for correction' : 'Review changes'}</DialogTitle>
      <DialogContent dividers>
        {!plan && !error && <Box sx={{ display: 'grid', placeItems: 'center', py: 4 }}><CircularProgress /></Box>}
        {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
        {result && (
          <Alert severity="success">
            {result.already_published ? 'This draft had already been published; nothing new was written.' : 'Published in one step. Technicians receive it on their next work-list refresh.'}
          </Alert>
        )}
        {plan && !result && returning && (
          <>
            <Typography variant="body2" mb={1.5}>
              The draft goes back to {sectionName || 'its section'} with your note. Nothing is published or created.
              {meta?.created_by_name ? ` Author: ${meta.created_by_name}.` : ''}
            </Typography>
            <TextField autoFocus fullWidth multiline minRows={3} label="What needs correcting" value={note}
              inputProps={{ maxLength: 1000 }} helperText={`${note.length}/1000`} onChange={(e) => setNote(e.target.value)} />
          </>
        )}
        {plan && !result && !returning && (
          <>
            {meta && (
              <Typography variant="body2" color="text.secondary" mb={1.5}>
                {doc.basic.name || 'Untitled'} · {sectionName || 'no section'} · created by {meta.created_by_name ?? 'unknown'}
                {meta.submitted_by_name ? ` · submitted by ${meta.submitted_by_name}${meta.submitted_at ? ` on ${new Date(meta.submitted_at).toLocaleString()}` : ''}` : ' · not yet submitted'}
              </Typography>
            )}
            {status === 'RETURNED' && <Alert severity="warning" sx={{ mb: 2 }}>Returned for correction: it must be submitted again before it can be published.</Alert>}
            {!plan.valid && <Alert severity="error" sx={{ mb: 2 }}>Fix these first: {plan.errors.join(' ')}</Alert>}
            <Typography variant="subtitle2" gutterBottom>Publishing will:</Typography>
            <List dense disablePadding>
              {plan.changes.map((c, i) => <ListItem key={i} disableGutters><ListItemText primary={`• ${c.text}`} /></ListItem>)}
            </List>
            {plan.requires_admin.length > 0 && (
              <Alert severity="info" sx={{ mt: 1 }}>Needs an Admin: {plan.requires_admin.join('; ')}.</Alert>
            )}
            {doc.basic.loco_models.length > 0 && (
              <Alert severity={loco.applied ? 'info' : 'warning'} sx={{ mt: 1 }}>
                Locomotive types {doc.basic.loco_models.join(', ')}: {loco.applied ? loco.helper : `information only, not a filter. ${loco.helper}`}
              </Alert>
            )}
            {plan.warnings.length > 0 && <Alert severity="warning" sx={{ mt: 1 }}>{plan.warnings.join(' ')}</Alert>}
            {plan.compatibility.length > 0 && <Alert severity="info" sx={{ mt: 1 }} icon={<PhoneAndroid />}>{plan.compatibility.join(' ')}</Alert>}

            <Typography variant="subtitle2" mt={2} mb={0.5}>All checkpoints ({rows.filter((r) => r.field.field_type !== 'group').length})</Typography>
            <Box component="table" sx={{ width: '100%', borderCollapse: 'collapse', '& td, & th': { border: '1px solid', borderColor: 'divider', p: 0.5, fontSize: 12.5, textAlign: 'left', verticalAlign: 'top' } }}>
              <thead><tr><th>Checkpoint</th><th>Answer</th><th>Mandatory</th><th>Limits / unit</th><th>Schedules / loco types</th></tr></thead>
              <tbody>
                {rows.map(({ field: f, depth }) => f.field_type === 'group' ? (
                  <tr key={f.client_id}><td colSpan={5} style={{ fontWeight: 700, paddingLeft: 4 + depth * 14 }}>{f.field_label}</td></tr>
                ) : (
                  <tr key={f.client_id}>
                    <td style={{ paddingLeft: 4 + depth * 14 }}>{f.field_label}{f.source_field_id == null && doc.template.mode === 'NEW_VERSION' ? ' (new)' : ''}</td>
                    <td>{FIELD_TYPE_LABEL[f.field_type] ?? f.field_type}{OPTION_TYPES.has(f.field_type) ? `: ${f.options.join(' / ')}` : ''}</td>
                    <td>{f.required ? 'Yes' : 'No'}</td>
                    <td>{[f.min_value != null || f.max_value != null ? `${f.min_value ?? '…'} – ${f.max_value ?? '…'}` : '', f.unit ?? '', f.standard_value ? `std ${f.standard_value}` : ''].filter(Boolean).join(' ')}</td>
                    <td>{[f.schedule_label, f.loco_models?.join(', ')].filter(Boolean).join(' · ')}</td>
                  </tr>
                ))}
              </tbody>
            </Box>
            {!canPublish && (
              <Alert severity="info" sx={{ mt: 2 }}>
                An Admin reviews and publishes this draft. Use <b>Submit for Admin review</b> when it is ready.
              </Alert>
            )}
            {canPublish && isAdmin && plan.valid && publishable && (
              <Typography variant="body2" color="text.secondary" mt={2}>
                Everything above is written together; if any part fails, nothing is changed.
              </Typography>
            )}
          </>
        )}
      </DialogContent>
      <DialogActions>
        {returning ? (
          <>
            <Button onClick={() => setReturning(false)} disabled={publishing}>Back</Button>
            <Button variant="contained" color="warning" disabled={!note.trim() || publishing} onClick={() => void sendBack()}>Return to section</Button>
          </>
        ) : (
          <>
            <Button onClick={onClose} disabled={publishing}>{result ? 'Close' : 'Back'}</Button>
            {canPublish && isAdmin && !result && plan && (status === 'DRAFT' || status === 'SUBMITTED') && (
              <Button color="warning" disabled={publishing} onClick={() => setReturning(true)}>Return for correction</Button>
            )}
            {canPublish && !result && (
              <Button variant="contained" startIcon={publishing ? <CircularProgress size={16} color="inherit" /> : <Publish />}
                disabled={!plan || !plan.valid || publishing || !publishable} onClick={() => void publish()}>
                {publishing ? 'Publishing…' : 'Publish'}
              </Button>
            )}
          </>
        )}
      </DialogActions>
    </Dialog>
  );
}
