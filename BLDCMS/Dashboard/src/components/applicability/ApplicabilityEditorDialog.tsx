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
  FormControl,
  FormControlLabel,
  FormLabel,
  InputLabel,
  MenuItem,
  Radio,
  RadioGroup,
  Select,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import { useEffect, useMemo, useState } from 'react';
import { apiService } from '../../services/apiService';
import type { ApplicabilityBulkResult, ApplicabilityItem, TemplateItem } from '../../types';
import { getErrorMessage } from '../../utils/apiError';
import { STAGE_LABELS, editorDefaults, hasChanges, stagesForTemplate, summarizeChanges } from '../../utils/applicabilityConfig';
import { ScheduleVariantCheckboxes, type VariantState } from './ScheduleVariantCheckboxes';

const FAMILY = 'MINOR';

/** One applicability configuration for a template and workflow stage: tick the Minor schedule
 * variants, choose Required / Optional, review the exact per-variant effect, save in one request.
 * The backend keeps one row per variant (ids preserved, nothing deleted) and applies the save in one
 * transaction; removals and open visits without a frozen work package must be confirmed. */
export function ApplicabilityEditorDialog({
  open,
  onClose,
  onSaved,
  templates,
  templateLabel,
  initialTemplateId,
  initialStage,
  lockTemplate = false,
}: {
  open: boolean;
  onClose: () => void;
  onSaved: (result: ApplicabilityBulkResult) => void;
  templates: TemplateItem[];
  templateLabel: (template: TemplateItem | undefined, id: number | undefined) => string;
  initialTemplateId?: number;
  initialStage?: string;
  lockTemplate?: boolean;
}) {
  const [templateId, setTemplateId] = useState<number | null>(initialTemplateId ?? null);
  const [stage, setStage] = useState<string>(initialStage ?? 'SCHEDULE_INSPECTION');
  const [rows, setRows] = useState<ApplicabilityItem[]>([]);
  const [signature, setSignature] = useState<string | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [required, setRequired] = useState(true);
  const [mixedRequired, setMixedRequired] = useState(false);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [plan, setPlan] = useState<ApplicabilityBulkResult | null>(null);
  const [confirmRemoval, setConfirmRemoval] = useState(false);
  const [ackOpenVisits, setAckOpenVisits] = useState(false);
  const [reloadTick, setReloadTick] = useState(0);

  const template = templates.find((t) => t.id === templateId);
  const stages = stagesForTemplate(template);

  useEffect(() => {
    if (!open) return;
    setTemplateId(initialTemplateId ?? null);
    setStage(initialStage ?? 'SCHEDULE_INSPECTION');
    setPlan(null);
    setError(null);
  }, [open, initialTemplateId, initialStage]);

  useEffect(() => {
    if (template && !stages.includes(stage)) setStage(stages[0]);
  }, [template, stages, stage]);

  useEffect(() => {
    if (!open || templateId == null) {
      setRows([]);
      setSignature(null);
      setSelected([]);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setPlan(null);
    apiService
      .getApplicabilityConfig({ template_id: templateId, workflow_stage_type: stage, schedule_family: FAMILY })
      .then((res) => {
        if (cancelled) return;
        const defaults = editorDefaults(res.data.mappings);
        setRows(res.data.mappings);
        setSignature(res.data.signature);
        setSelected(defaults.selected);
        setRequired(defaults.required);
        setMixedRequired(defaults.mixedRequired);
        setError(null);
      })
      .catch((err) => !cancelled && setError(getErrorMessage(err, 'Unable to load this applicability.')))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [open, templateId, stage, reloadTick]);

  const current = useMemo<Record<string, VariantState>>(
    () => Object.fromEntries(rows.map((r) => [r.schedule_variant as string, { active: Boolean(r.is_active), required: Boolean(r.is_required) }])),
    [rows],
  );

  const payload = () => ({
    template_id: templateId as number,
    schedule_family: FAMILY,
    workflow_stage_type: stage,
    schedule_variants: selected,
    is_required: required,
    expected_signature: signature,
  });

  const review = async () => {
    if (templateId == null) {
      setError('Choose a template.');
      return;
    }
    if (selected.length === 0 && !rows.some((r) => r.is_active)) {
      setError('Select at least one schedule variant.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const res = await apiService.bulkApplicability({ ...payload(), dry_run: true });
      setPlan(res.data);
      setConfirmRemoval(false);
      setAckOpenVisits(false);
    } catch (err) {
      setError(getErrorMessage(err, 'Unable to check this change.'));
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    if (!plan) return;
    setBusy(true);
    setError(null);
    try {
      const res = await apiService.bulkApplicability({
        ...payload(),
        confirm_deactivate_removed: confirmRemoval,
        acknowledge_open_visits: ackOpenVisits,
      });
      onSaved(res.data);
    } catch (err) {
      setError(getErrorMessage(err, 'Unable to save this applicability.'));
    } finally {
      setBusy(false);
    }
  };

  const summary = plan ? summarizeChanges(plan.changes) : null;
  const needsRemovalConfirm = Boolean(plan && plan.removals_needing_confirmation.length > 0);
  const needsOpenVisitAck = Boolean(plan && plan.open_visits.unfrozen_open_visits > 0);
  const problems = plan?.problems ?? [];
  const canSave = Boolean(plan && problems.length === 0 && hasChanges(plan.changes) && (!needsRemovalConfirm || confirmRemoval) && (!needsOpenVisitAck || ackOpenVisits));

  return (
    <Dialog open={open} onClose={busy ? undefined : onClose} maxWidth="sm" fullWidth aria-labelledby="applicability-editor-title">
      <DialogTitle id="applicability-editor-title">Schedule applicability</DialogTitle>
      <DialogContent>
        <Stack spacing={2.2} sx={{ mt: 1 }}>
          {error ? (
            <Alert severity="error" role="alert"
              action={templateId != null ? <Button color="inherit" size="small" onClick={() => { setPlan(null); setError(null); setReloadTick((n) => n + 1); }}>Reload</Button> : undefined}>
              {error}
            </Alert>
          ) : null}

          {lockTemplate ? (
            <TextField label="Template" value={templateLabel(template, templateId ?? undefined)} disabled fullWidth />
          ) : (
            <Autocomplete<TemplateItem, false, false, false>
              options={templates.filter((t) => t.lifecycle_status !== 'ARCHIVED')}
              getOptionLabel={(option) => templateLabel(option, option.id)}
              isOptionEqualToValue={(option, value) => option.id === value.id}
              value={template ?? null}
              onChange={(_, value) => setTemplateId(value?.id ?? null)}
              disabled={Boolean(plan)}
              renderInput={(params) => <TextField {...params} label="Template" placeholder="Search by name, code, or equipment" />}
            />
          )}

          <Stack direction="row" spacing={2}>
            <TextField label="Technology" value={template?.technology ?? ''} disabled sx={{ flex: 1 }} />
            <FormControl sx={{ flex: 1 }} disabled={Boolean(plan) || stages.length === 1}>
              <InputLabel id="applicability-stage-label">Workflow stage</InputLabel>
              <Select labelId="applicability-stage-label" label="Workflow stage" value={stage} onChange={(e) => setStage(e.target.value)}>
                {stages.map((s) => <MenuItem key={s} value={s}>{STAGE_LABELS[s] ?? s}</MenuItem>)}
              </Select>
            </FormControl>
          </Stack>

          {loading ? (
            <Box sx={{ display: 'flex', justifyContent: 'center', py: 2 }}><CircularProgress size={24} aria-label="Loading" /></Box>
          ) : !plan ? (
            <>
              <ScheduleVariantCheckboxes selected={selected} onChange={setSelected} current={templateId != null ? current : undefined}
                disabled={templateId == null} />
              <FormControl disabled={templateId == null}>
                <FormLabel id="applicability-required-label">Selected variants are</FormLabel>
                <RadioGroup row aria-labelledby="applicability-required-label" value={required ? 'required' : 'optional'}
                  onChange={(e) => setRequired(e.target.value === 'required')}>
                  <FormControlLabel value="required" control={<Radio />} label="Required" />
                  <FormControlLabel value="optional" control={<Radio />} label="Optional" />
                </RadioGroup>
              </FormControl>
              {mixedRequired ? (
                <Alert severity="info">Some selected variants are currently required and others optional. Saving applies the choice above to every selected variant.</Alert>
              ) : null}
              {rows.some((r) => r.is_active) && rows.some((r) => !r.is_active) ? (
                <Alert severity="info">Unticked variants that are currently inactive stay inactive. Unticking an active variant switches it off (you will be asked to confirm).</Alert>
              ) : null}
            </>
          ) : (
            <Stack spacing={1.2} aria-live="polite">
              <Typography variant="subtitle2">Review</Typography>
              {problems.map((p) => <Alert key={p} severity="error" role="alert">This cannot be saved. {p}</Alert>)}
              {!hasChanges(plan.changes) ? <Alert severity="success">Nothing to change - this is already the saved configuration.</Alert> : null}
              {summary && [
                ['Added', summary.added, 'success'],
                ['Switched back on', summary.reactivated, 'success'],
                [required ? 'Changed to required' : 'Changed to optional', summary.updated, 'info'],
                ['Switched off', summary.removed, 'warning'],
                ['Unchanged', summary.unchanged, 'default'],
              ].filter(([, list]) => (list as string[]).length > 0).map(([label, list, color]) => (
                <Stack key={label as string} direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
                  <Typography variant="body2" sx={{ minWidth: 140 }}>{label as string}</Typography>
                  {(list as string[]).map((v) => <Chip key={v} size="small" label={v} color={color as 'success' | 'info' | 'warning' | 'default'} />)}
                </Stack>
              ))}
              {plan.open_visits.frozen_open_visits > 0 ? (
                <Alert severity="info">{plan.open_visits.frozen_open_visits} open visit(s) on these schedules have a frozen work package and keep their current requirements.</Alert>
              ) : null}
              {needsOpenVisitAck ? (
                <Alert severity="warning">
                  {plan.open_visits.unfrozen_open_visits} open visit(s) on {plan.open_visits.affected_variants.join(', ')} have no frozen work package, so this change applies to their remaining work.
                  <FormControlLabel sx={{ display: 'flex' }} control={<Checkbox checked={ackOpenVisits} onChange={(e) => setAckOpenVisits(e.target.checked)} />}
                    label="I understand - apply it to those open visits" />
                </Alert>
              ) : null}
              {needsRemovalConfirm ? (
                <Alert severity="warning">
                  {plan.removals_needing_confirmation.join(', ')} will be switched off for this template. Existing checksheets and history are kept.
                  <FormControlLabel sx={{ display: 'flex' }} control={<Checkbox checked={confirmRemoval} onChange={(e) => setConfirmRemoval(e.target.checked)} />}
                    label="Confirm switching these off" />
                </Alert>
              ) : null}
            </Stack>
          )}
        </Stack>
      </DialogContent>
      <DialogActions sx={{ px: 3, pb: 3 }}>
        <Button onClick={onClose} disabled={busy}>Cancel</Button>
        {plan ? (
          <>
            <Button onClick={() => setPlan(null)} disabled={busy}>Back</Button>
            <Button variant="contained" onClick={save} disabled={busy || !canSave}>{busy ? 'Saving...' : 'Save'}</Button>
          </>
        ) : (
          <Button variant="contained" onClick={review} disabled={busy || loading || templateId == null}>{busy ? 'Checking...' : 'Review changes'}</Button>
        )}
      </DialogActions>
    </Dialog>
  );
}
