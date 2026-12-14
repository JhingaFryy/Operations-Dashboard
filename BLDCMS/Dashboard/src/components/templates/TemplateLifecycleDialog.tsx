import {
  Alert,
  Box,
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Divider,
  List,
  ListItem,
  ListItemText,
  MenuItem,
  Skeleton,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  Typography
} from '@mui/material';
import { useEffect, useState } from 'react';
import { apiService } from '../../services/apiService';
import type {
  TemplateComparison,
  TemplateItem,
  TemplatePreview,
  TemplateUsageReport,
  TemplateValidationReport
} from '../../types';
import { FIELD_TYPE_LABELS, STATUS_CHIP, boundsSummary, templateStatus } from '../../utils/adminCustomization';
import { getErrorMessage } from '../../utils/apiError';

export type LifecycleMode = 'duplicate' | 'newVersion' | 'publish' | 'archive' | 'restore' | 'usage' | 'preview';

const TITLES: Record<LifecycleMode, string> = {
  duplicate: 'Duplicate template',
  newVersion: 'Create a new version',
  publish: 'Validate and publish',
  archive: 'Archive template',
  restore: 'Restore template',
  usage: 'Usage and versions',
  preview: 'Preview',
};

const MINOR_VARIANTS = ['IA', 'IA0', 'IB', 'IC', 'IC0'];

interface Props {
  mode: LifecycleMode | null;
  template: TemplateItem | null;
  onClose: () => void;
  /** Called after a successful change with a message for the page's snackbar. */
  onDone: (message: string) => void;
}

function ValidationReport({ report }: { report: TemplateValidationReport }) {
  return (
    <Stack spacing={1}>
      {report.errors.length === 0
        ? <Alert severity="success">No blocking problems.</Alert>
        : report.errors.map((message) => <Alert key={message} severity="error">{message}</Alert>)}
      {report.warnings.map((message) => <Alert key={message} severity="warning">{message}</Alert>)}
    </Stack>
  );
}

export default function TemplateLifecycleDialog({ mode, template, onClose, onDone }: Props) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [code, setCode] = useState('');
  const [name, setName] = useState('');
  const [validation, setValidation] = useState<TemplateValidationReport | null>(null);
  const [usage, setUsage] = useState<TemplateUsageReport | null>(null);
  const [comparison, setComparison] = useState<TemplateComparison | null>(null);
  const [preview, setPreview] = useState<TemplatePreview | null>(null);
  const [variant, setVariant] = useState('');
  const [locoModel, setLocoModel] = useState('');

  const id = template?.id as number | undefined;
  const isMinor = Boolean(template?.minor_inspection_equipment_id);

  useEffect(() => {
    setError(null);
    setValidation(null);
    setUsage(null);
    setComparison(null);
    setPreview(null);
    setCode('');
    setName(template?.template_name ? `${template.template_name}${mode === 'duplicate' ? ' (copy)' : ''}` : '');
    setVariant(isMinor ? 'IA' : '');
    setLocoModel('');
    if (!mode || id === undefined) return;
    const load = async () => {
      try {
        if (mode === 'publish') setValidation((await apiService.validateTemplate(id)).data);
        if (mode === 'usage' || mode === 'archive' || mode === 'newVersion') setUsage((await apiService.getTemplateUsage(id)).data);
      } catch (err) {
        setError(getErrorMessage(err, 'Unable to load this template\'s details.'));
      }
    };
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, id]);

  useEffect(() => {
    if (mode !== 'preview' || id === undefined) return;
    const load = async () => {
      try {
        const response = await apiService.previewTemplate(id, {
          schedule_variant: variant || undefined,
          loco_model: locoModel.trim() || undefined,
        });
        setPreview(response.data);
        setError(null);
      } catch (err) {
        setError(getErrorMessage(err, 'Unable to preview this template.'));
      }
    };
    void load();
  }, [mode, id, variant, locoModel]);

  const run = async (action: () => Promise<string>) => {
    setBusy(true);
    setError(null);
    try {
      onDone(await action());
    } catch (err) {
      const detail = (err as { response?: { data?: { detail?: { errors?: string[]; warnings?: string[] } } } })
        .response?.data?.detail;
      if (detail && Array.isArray(detail.errors) && template) {
        setValidation({ template_id: id as number, status: templateStatus(template), valid: false,
          errors: detail.errors, warnings: detail.warnings ?? [] });
      }
      setError(getErrorMessage(err, 'The action could not be completed.'));
    } finally {
      setBusy(false);
    }
  };

  const compareWith = async (otherId: number) => {
    if (id === undefined) return;
    try {
      setComparison((await apiService.compareTemplates(otherId, id)).data);
    } catch (err) {
      setError(getErrorMessage(err, 'Unable to compare versions.'));
    }
  };

  if (!mode || !template) return null;
  const status = templateStatus(template);

  const confirm = (() => {
    switch (mode) {
      case 'duplicate':
        return {
          label: 'Create draft copy',
          disabled: !code.trim(),
          action: async () => {
            await apiService.duplicateTemplate(id as number, { template_code: code.trim(), template_name: name.trim() || undefined });
            return 'Draft copy created. Add or change its fields, then publish it.';
          },
        };
      case 'newVersion':
        return {
          label: 'Create draft version',
          disabled: false,
          action: async () => {
            const response = await apiService.createTemplateVersion(id as number, { template_name: name.trim() || undefined });
            return `Draft version ${response.data.version} created. The published version stays live until you publish it.`;
          },
        };
      case 'publish':
        return {
          label: 'Publish',
          disabled: !validation?.valid,
          action: async () => {
            await apiService.publishTemplate(id as number);
            return template.previous_version_id
              ? 'Published. The previous version is archived; open visits finish on it.'
              : 'Published. It is now offered for new work.';
          },
        };
      case 'archive':
        return {
          label: status === 'DRAFT' ? 'Discard draft' : 'Archive',
          disabled: false,
          action: async () => { await apiService.archiveTemplate(id as number); return 'Template archived.'; },
        };
      case 'restore':
        return {
          label: 'Restore as inactive',
          disabled: false,
          action: async () => {
            await apiService.restoreTemplate(id as number);
            return 'Template restored as inactive. Switch it on from Edit when it should be offered again.';
          },
        };
      default:
        return null;
    }
  })();

  return (
    <Dialog open onClose={busy ? undefined : onClose} maxWidth={mode === 'preview' || mode === 'usage' ? 'md' : 'sm'} fullWidth>
      <DialogTitle>
        <Stack direction="row" spacing={1} alignItems="center">
          <span>{TITLES[mode]}</span>
          <Chip size="small" label={STATUS_CHIP[status].label} color={STATUS_CHIP[status].color} />
        </Stack>
        <Typography variant="body2" color="text.secondary">
          {template.template_code} v{template.version} - {template.display_name || template.template_name}
        </Typography>
      </DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2}>
          {error ? <Alert severity="error">{error}</Alert> : null}

          {mode === 'duplicate' ? (
            <>
              <Alert severity="info">
                A duplicate is an independent draft with its own code: fields, headings, order, standards and
                schedules are copied; answers and applicability are not.
              </Alert>
              <TextField label="New template code" value={code} onChange={(e) => setCode(e.target.value)} required autoFocus />
              <TextField label="New template name" value={name} onChange={(e) => setName(e.target.value)} />
            </>
          ) : null}

          {mode === 'newVersion' ? (
            <>
              <Alert severity="info">
                Version {template.version} stays published while you edit the draft. Publishing the draft archives
                version {template.version} in the same step, so the two are never live together. Checksheets already
                filled keep version {template.version} exactly as it is.
              </Alert>
              {usage ? (
                <Typography variant="body2">
                  {usage.checksheet_count} checksheet(s) use this version; {usage.open_visit_count} open visit(s).
                </Typography>
              ) : <Skeleton variant="text" />}
              <TextField label="Template name for the new version" value={name} onChange={(e) => setName(e.target.value)} />
            </>
          ) : null}

          {mode === 'publish' ? (validation ? <ValidationReport report={validation} /> : <Skeleton variant="rectangular" height={56} />) : null}

          {mode === 'archive' ? (
            <>
              <Alert severity="warning">
                {status === 'DRAFT'
                  ? 'The draft is set aside; nothing live changes.'
                  : 'The template stops being offered for new work. Its checksheets, answers and PDFs are kept, and open visits that pinned it still finish on it.'}
              </Alert>
              {usage ? (
                <Typography variant="body2">
                  {usage.checksheet_count} checksheet(s); {usage.open_visit_count} open visit(s); {usage.applicability.active} active applicability row(s).
                </Typography>
              ) : null}
            </>
          ) : null}

          {mode === 'restore' ? (
            <Alert severity="info">
              Restoring makes the template available again but leaves it switched off, so it can never become a
              second live template for the same work by accident.
            </Alert>
          ) : null}

          {mode === 'usage' ? (usage ? (
            <>
              <Typography variant="subtitle2">Checksheets</Typography>
              <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
                {Object.keys(usage.checksheets_by_status).length === 0
                  ? <Typography variant="body2" color="text.secondary">None yet.</Typography>
                  : Object.entries(usage.checksheets_by_status).map(([key, count]) => (
                    <Chip key={key} size="small" label={`${key}: ${count}`} />
                  ))}
              </Stack>
              <Typography variant="body2">
                Open visits: {usage.open_visit_count} - applicability rows: {usage.applicability.active} active / {usage.applicability.inactive} inactive -
                revised fields: {usage.revised_field_count}
              </Typography>
              <Divider />
              <Typography variant="subtitle2">Versions of {template.template_code}</Typography>
              <List dense>
                {usage.versions.map((version) => (
                  <ListItem
                    key={version.id}
                    secondaryAction={version.id !== id ? (
                      <Button size="small" onClick={() => void compareWith(version.id)}>Compare with this</Button>
                    ) : null}
                  >
                    <ListItemText
                      primary={`v${version.version} - ${version.template_name}${version.id === id ? ' (this one)' : ''}`}
                      secondary={version.status}
                    />
                  </ListItem>
                ))}
              </List>
              {comparison ? (
                <Box>
                  <Typography variant="subtitle2" gutterBottom>
                    Changes from #{comparison.from_template_id} to #{comparison.to_template_id}
                  </Typography>
                  {comparison.added.length + comparison.removed.length + comparison.changed.length === 0
                    ? <Typography variant="body2" color="text.secondary">No field differences.</Typography>
                    : null}
                  {comparison.added.map((f) => <Typography key={`a-${f.field_key}`} variant="body2" color="success.main">+ {f.field_label}</Typography>)}
                  {comparison.removed.map((f) => <Typography key={`r-${f.field_key}`} variant="body2" color="error.main">- {f.field_label}</Typography>)}
                  {comparison.changed.map((f) => (
                    <Typography key={`c-${f.field_key}`} variant="body2">
                      ~ {f.field_label}: {Object.entries(f.changes).map(([attr, change]) => `${attr} ${String(change.from)} → ${String(change.to)}`).join('; ')}
                    </Typography>
                  ))}
                </Box>
              ) : null}
            </>
          ) : <Skeleton variant="rectangular" height={96} />) : null}

          {mode === 'preview' ? (
            <>
              <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
                {isMinor ? (
                  <TextField select label="Schedule" value={variant} onChange={(e) => setVariant(e.target.value)} sx={{ minWidth: 140 }}>
                    {MINOR_VARIANTS.map((v) => <MenuItem key={v} value={v}>{v}</MenuItem>)}
                  </TextField>
                ) : null}
                <TextField
                  label="Locomotive model (optional)"
                  value={locoModel}
                  onChange={(e) => setLocoModel(e.target.value)}
                  helperText="e.g. WAP-7 - rows scoped to other models are hidden, as on the device"
                />
              </Stack>
              {preview ? (
                <>
                  <ValidationReport report={preview.validation} />
                  {preview.pages.map((pageBlock) => (
                    <Box key={pageBlock.page_number}>
                      <Typography variant="overline">Page {pageBlock.page_number}</Typography>
                      <Table size="small">
                        <TableHead>
                          <TableRow>
                            <TableCell>Checkpoint</TableCell>
                            <TableCell>Input</TableCell>
                            <TableCell>Standard / limits</TableCell>
                          </TableRow>
                        </TableHead>
                        <TableBody>
                          {pageBlock.fields.map((field) => (
                            <TableRow key={field.id}>
                              <TableCell sx={{ pl: field.parent_field_id ? 4 : 2, fontWeight: field.field_type === 'group' ? 700 : 400 }}>
                                {field.field_label}{field.required && field.field_type !== 'group' ? ' *' : ''}
                              </TableCell>
                              <TableCell>
                                {FIELD_TYPE_LABELS[field.field_type ?? ''] ?? field.field_type}
                                {field.options ? ` (${field.options})` : ''}
                              </TableCell>
                              <TableCell>
                                {[field.standard_value, field.min_value != null || field.max_value != null ? boundsSummary(field) : null]
                                  .filter(Boolean).join(' - ')}
                              </TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </Box>
                  ))}
                  {preview.field_count === 0 ? <Alert severity="info">Nothing would be shown for this schedule / model.</Alert> : null}
                </>
              ) : <Skeleton variant="rectangular" height={120} />}
            </>
          ) : null}
        </Stack>
      </DialogContent>
      <DialogActions sx={{ px: 3, py: 2 }}>
        <Button onClick={onClose} disabled={busy}>{confirm ? 'Cancel' : 'Close'}</Button>
        {confirm ? (
          <Button
            variant="contained"
            color={mode === 'archive' ? 'warning' : 'primary'}
            disabled={busy || confirm.disabled}
            onClick={() => void run(confirm.action)}
          >
            {confirm.label}
          </Button>
        ) : null}
      </DialogActions>
    </Dialog>
  );
}
