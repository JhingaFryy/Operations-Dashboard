import {
  Alert,
  Box,
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  FormControlLabel,
  IconButton,
  InputLabel,
  MenuItem,
  Paper,
  Select,
  Skeleton,
  Snackbar,
  Stack,
  Switch,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Tooltip,
  Typography
} from '@mui/material';
import { Add, ArrowDownward, ArrowUpward, Edit, SwapHoriz } from '@mui/icons-material';
import { useEffect, useMemo, useState } from 'react';
import { apiService } from '../services/apiService';
import type {
  MinorEquipmentItem,
  MinorEquipmentTemplateItem,
  SectionItem
} from '../types';
import { getErrorMessage } from '../utils/apiError';

/**
 * Admin administration of the Minor Inspection equipment directory.
 *
 * THIS IS NOT THE EQUIPMENT PAGE. `/equipment` administers the generic `equipment` table used by
 * Test Before / Test After and the Major schedules. This page administers
 * `minor_inspection_equipment`, a separate directory whose rows are the per-(section, technology)
 * performa slots a Minor Inspection work package is generated from. They are different tables with
 * different identity rules, and editing one never affects the other.
 *
 * WHAT THE FORM DOES NOT OFFER, and why each omission is deliberate rather than unfinished:
 *
 *   - No description. The table has no such column, and a field whose contents the server throws
 *     away is worse than no field at all.
 *   - Code is read-only after creation. It is the stable section-local identifier that the seed
 *     and reference migrations resolve equipment by. The NAME can always be changed, which is what
 *     "rename this equipment" actually means.
 *   - Technology is fixed at creation. It scopes both unique constraints AND decides which
 *     locomotives resolve this equipment at all, so changing it is a re-identification.
 *   - No Delete. Deactivation is offered instead, and the dialog says what a delete would have had
 *     to destroy. There is no delete endpoint to call.
 *
 * MOVING AN EQUIPMENT BETWEEN SECTIONS is its own action with its own confirmation, because it is
 * the only edit here that changes which section owes future work. It does NOT rewrite history:
 * frozen visits keep the section recorded on their own checksheet rows. The dialog says so,
 * because an administrator cannot be expected to infer it.
 */

const TECHNOLOGIES = ['3_PHASE', 'CONVENTIONAL'] as const;

const technologyLabel = (value: string) => (value === '3_PHASE' ? '3-Phase' : 'Conventional');

interface CreateValues {
  section_id: string;
  technology: string;
  source_code: string;
  name: string;
  source_code_is_printed: boolean;
  loco_models: string;
}

const emptyCreateValues: CreateValues = {
  section_id: '',
  technology: '3_PHASE',
  source_code: '',
  name: '',
  source_code_is_printed: false,
  loco_models: ''
};

/** "WAP-7, wag9" -> ["WAP-7", "wag9"]. The SERVER canonicalizes; this only splits and trims, so
 *  there is exactly one place that decides what "WAP-7" means. */
const parseModels = (raw: string): string[] =>
  raw
    .split(',')
    .map((part) => part.trim())
    .filter((part) => part.length > 0);

export default function MinorInspectionEquipmentPage() {
  const [rows, setRows] = useState<MinorEquipmentItem[]>([]);
  const [sections, setSections] = useState<SectionItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [savingRow, setSavingRow] = useState<number | null>(null);

  const [sectionFilter, setSectionFilter] = useState('');
  const [technologyFilter, setTechnologyFilter] = useState('');
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');

  const [createOpen, setCreateOpen] = useState(false);
  const [createValues, setCreateValues] = useState<CreateValues>(emptyCreateValues);
  const [editing, setEditing] = useState<MinorEquipmentItem | null>(null);
  const [editName, setEditName] = useState('');
  const [editModels, setEditModels] = useState('');
  const [editTemplates, setEditTemplates] = useState<MinorEquipmentTemplateItem[] | null>(null);
  const [moving, setMoving] = useState<MinorEquipmentItem | null>(null);
  const [moveSectionId, setMoveSectionId] = useState('');
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [snackbar, setSnackbar] = useState<{ open: boolean; message: string; severity: 'success' | 'error' }>({
    open: false,
    message: '',
    severity: 'success'
  });

  const notify = (message: string, severity: 'success' | 'error' = 'success') =>
    setSnackbar({ open: true, message, severity });

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(search.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [search]);

  const loadSections = async () => {
    try {
      const response = await apiService.getSections();
      setSections(response.data || []);
    } catch {
      // Not fatal: the list still renders, only the create/move section pickers are unusable, and
      // those say so themselves rather than offering an empty dropdown that looks like "no
      // sections exist".
      setSections([]);
    }
  };

  const load = async () => {
    setLoading(true);
    try {
      const response = await apiService.getMinorInspectionEquipment({
        section_id: sectionFilter ? Number(sectionFilter) : undefined,
        technology: technologyFilter || undefined,
        search: debouncedSearch || undefined
      });
      setRows(response.data || []);
      setError(null);
    } catch (err) {
      setRows([]);
      setError(getErrorMessage(err, 'Unable to load Minor Inspection equipment.'));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadSections();
  }, []);

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sectionFilter, technologyFilter, debouncedSearch]);

  /** Rows grouped exactly as the unique constraints scope them: (section, technology). Reordering
   *  is only meaningful inside one such group, so the table is grouped the same way rather than
   *  presenting one flat list whose arrows would appear to move rows across a boundary. */
  const groups = useMemo(() => {
    const byKey = new Map<string, { section: string; technology: string; items: MinorEquipmentItem[] }>();
    rows.forEach((row) => {
      const key = `${row.section_id}::${row.technology}`;
      if (!byKey.has(key)) {
        byKey.set(key, { section: row.section_name, technology: row.technology, items: [] });
      }
      byKey.get(key)!.items.push(row);
    });
    return Array.from(byKey.entries()).map(([key, value]) => ({ key, ...value }));
  }, [rows]);

  const handleCreate = async () => {
    setFormError(null);
    if (!createValues.section_id) {
      setFormError('Choose a section.');
      return;
    }
    if (!createValues.name.trim()) {
      setFormError('Equipment name is required.');
      return;
    }
    if (!createValues.source_code.trim()) {
      setFormError('Equipment code is required.');
      return;
    }
    setSubmitting(true);
    try {
      await apiService.createMinorInspectionEquipment({
        section_id: Number(createValues.section_id),
        technology: createValues.technology,
        source_code: createValues.source_code.trim(),
        name: createValues.name.trim(),
        // Omitted on purpose: appended to the end of its section and technology, which is the one
        // choice that can never collide with an existing position.
        display_order: null,
        source_code_is_printed: createValues.source_code_is_printed,
        loco_models: parseModels(createValues.loco_models).length
          ? parseModels(createValues.loco_models)
          : null
      });
      setCreateOpen(false);
      setCreateValues(emptyCreateValues);
      notify('Minor Inspection equipment created.');
      await load();
    } catch (err) {
      setFormError(getErrorMessage(err, 'Unable to create this equipment.'));
    } finally {
      setSubmitting(false);
    }
  };

  const openEdit = async (row: MinorEquipmentItem) => {
    setEditing(row);
    setEditName(row.name);
    setEditModels((row.loco_models ?? []).join(', '));
    setEditTemplates(null);
    setFormError(null);
    try {
      const response = await apiService.getMinorInspectionEquipmentTemplates(row.id);
      setEditTemplates(response.data || []);
    } catch {
      setEditTemplates([]);
    }
  };

  const handleEditSave = async () => {
    if (!editing) return;
    setFormError(null);
    if (!editName.trim()) {
      setFormError('Equipment name is required.');
      return;
    }
    const models = parseModels(editModels);
    const originalModels = editing.loco_models ?? [];
    const modelsChanged =
      models.length !== originalModels.length || models.some((m, i) => m !== originalModels[i]);

    setSubmitting(true);
    try {
      await apiService.updateMinorInspectionEquipment(editing.id, {
        ...(editName.trim() !== editing.name ? { name: editName.trim() } : {}),
        // Sent only when it actually changed, because an explicit null CLEARS the model scope -
        // sending it unconditionally would wipe a restriction nobody touched.
        ...(modelsChanged ? { loco_models: models.length ? models : null } : {})
      });
      setEditing(null);
      notify('Equipment updated.');
      await load();
    } catch (err) {
      setFormError(getErrorMessage(err, 'Unable to update this equipment.'));
    } finally {
      setSubmitting(false);
    }
  };

  const handleToggleActive = async (row: MinorEquipmentItem) => {
    setSavingRow(row.id);
    try {
      await apiService.updateMinorInspectionEquipment(row.id, { is_active: !row.is_active });
      notify(
        row.is_active
          ? `${row.display_label} deactivated. Existing checksheets are unchanged; no new requirements will be generated for it.`
          : `${row.display_label} reactivated.`
      );
      await load();
    } catch (err) {
      notify(getErrorMessage(err, 'Unable to change the active state.'), 'error');
    } finally {
      setSavingRow(null);
    }
  };

  const handleMove = async () => {
    if (!moving || !moveSectionId) return;
    setFormError(null);
    setSubmitting(true);
    try {
      await apiService.changeMinorInspectionEquipmentSection(moving.id, Number(moveSectionId));
      setMoving(null);
      setMoveSectionId('');
      notify('Equipment moved. Existing frozen visits keep their original section.');
      await load();
    } catch (err) {
      setFormError(getErrorMessage(err, 'Unable to move this equipment.'));
    } finally {
      setSubmitting(false);
    }
  };

  /** Swap one row with its neighbour, then send the COMPLETE new order for that group. A partial
   *  list is refused by the server, and rightly so: renumbering part of a group would silently
   *  reposition the rest. */
  const handleNudge = async (
    group: { technology: string; items: MinorEquipmentItem[] },
    index: number,
    direction: -1 | 1
  ) => {
    const target = index + direction;
    if (target < 0 || target >= group.items.length) return;
    const ordered = [...group.items];
    [ordered[index], ordered[target]] = [ordered[target], ordered[index]];

    setSavingRow(group.items[index].id);
    try {
      await apiService.reorderMinorInspectionEquipment(
        group.items[0].section_id,
        group.technology,
        ordered.map((item) => item.id)
      );
      await load();
    } catch (err) {
      notify(getErrorMessage(err, 'Unable to reorder this equipment.'), 'error');
    } finally {
      setSavingRow(null);
    }
  };

  const reorderDisabled = Boolean(debouncedSearch);

  return (
    <Box>
      <Stack direction={{ xs: 'column', sm: 'row' }} justifyContent="space-between" alignItems={{ sm: 'center' }} spacing={2} mb={2}>
        <Box>
          <Typography variant="h5" fontWeight={700}>Minor Inspection Equipment</Typography>
          <Typography variant="body2" color="text.secondary">
            The per-section performa slots a Minor Inspection work package is generated from.
            Separate from the Equipment page, which administers Test Before / Test After and Major
            schedule equipment.
          </Typography>
        </Box>
        <Button variant="contained" startIcon={<Add />} onClick={() => { setCreateValues(emptyCreateValues); setFormError(null); setCreateOpen(true); }}>
          Add Equipment
        </Button>
      </Stack>

      <Paper sx={{ p: 2, mb: 2 }}>
        <Stack direction={{ xs: 'column', md: 'row' }} spacing={2}>
          <FormControl size="small" sx={{ minWidth: 200 }}>
            <InputLabel id="minor-equipment-section-filter">Section</InputLabel>
            <Select
              labelId="minor-equipment-section-filter"
              label="Section"
              value={sectionFilter}
              onChange={(event) => setSectionFilter(String(event.target.value))}
            >
              <MenuItem value="">All sections</MenuItem>
              {sections.map((section) => (
                <MenuItem key={section.id} value={String(section.id)}>{section.name}</MenuItem>
              ))}
            </Select>
          </FormControl>
          <FormControl size="small" sx={{ minWidth: 180 }}>
            <InputLabel id="minor-equipment-technology-filter">Technology</InputLabel>
            <Select
              labelId="minor-equipment-technology-filter"
              label="Technology"
              value={technologyFilter}
              onChange={(event) => setTechnologyFilter(String(event.target.value))}
            >
              <MenuItem value="">All technologies</MenuItem>
              {TECHNOLOGIES.map((technology) => (
                <MenuItem key={technology} value={technology}>{technologyLabel(technology)}</MenuItem>
              ))}
            </Select>
          </FormControl>
          <TextField
            size="small"
            label="Search name or code"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            sx={{ minWidth: 240 }}
          />
        </Stack>
        {reorderDisabled && (
          <Alert severity="info" sx={{ mt: 2 }}>
            Reordering is unavailable while a search is active, because a filtered list does not
            show every equipment in a section and the new order must cover all of them.
          </Alert>
        )}
      </Paper>

      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}

      {loading ? (
        <Stack spacing={1}>
          {[0, 1, 2].map((key) => <Skeleton key={key} variant="rectangular" height={56} />)}
        </Stack>
      ) : groups.length === 0 ? (
        <Paper sx={{ p: 4, textAlign: 'center' }}>
          <Typography color="text.secondary">
            No Minor Inspection equipment matches these filters.
          </Typography>
        </Paper>
      ) : (
        groups.map((group) => (
          <Paper key={group.key} sx={{ mb: 3 }}>
            <Box sx={{ px: 2, py: 1.5, borderBottom: 1, borderColor: 'divider' }}>
              <Typography variant="subtitle1" fontWeight={700}>
                {group.section} · {technologyLabel(group.technology)}
              </Typography>
              <Typography variant="caption" color="text.secondary">
                {group.items.length} equipment · order is unique within this section and technology
              </Typography>
            </Box>
            <TableContainer>
              <Table size="small">
                <TableHead>
                  <TableRow>
                    <TableCell width={90}>Order</TableCell>
                    <TableCell>Equipment</TableCell>
                    <TableCell>Code</TableCell>
                    <TableCell>Loco models</TableCell>
                    <TableCell>Performas</TableCell>
                    <TableCell>Active</TableCell>
                    <TableCell align="right">Actions</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {group.items.map((row, index) => (
                    <TableRow key={row.id} hover sx={{ opacity: row.is_active ? 1 : 0.6 }}>
                      <TableCell>
                        <Stack direction="row" alignItems="center" spacing={0.5}>
                          <Typography variant="body2">{row.display_order}</Typography>
                          <IconButton
                            size="small"
                            aria-label={`Move ${row.display_label} up`}
                            disabled={reorderDisabled || index === 0 || savingRow !== null}
                            onClick={() => void handleNudge(group, index, -1)}
                          >
                            <ArrowUpward fontSize="inherit" />
                          </IconButton>
                          <IconButton
                            size="small"
                            aria-label={`Move ${row.display_label} down`}
                            disabled={reorderDisabled || index === group.items.length - 1 || savingRow !== null}
                            onClick={() => void handleNudge(group, index, 1)}
                          >
                            <ArrowDownward fontSize="inherit" />
                          </IconButton>
                        </Stack>
                      </TableCell>
                      <TableCell>{row.name}</TableCell>
                      <TableCell>
                        <Stack direction="row" spacing={0.5} alignItems="center">
                          <Typography variant="body2" fontFamily="monospace">{row.source_code}</Typography>
                          {!row.source_code_is_printed && (
                            <Tooltip title="Internal code - not printed on the performa, so it is never shown to technicians.">
                              <Chip size="small" label="internal" variant="outlined" />
                            </Tooltip>
                          )}
                        </Stack>
                      </TableCell>
                      <TableCell>
                        {row.loco_models?.length
                          ? row.loco_models.join(', ')
                          : <Typography variant="caption" color="text.secondary">All models</Typography>}
                      </TableCell>
                      <TableCell>
                        {row.template_count === 0 ? (
                          <Tooltip title="No performa uses this equipment yet, so no requirement will be generated for it.">
                            <Chip size="small" color="warning" variant="outlined" label="none" />
                          </Tooltip>
                        ) : (
                          `${row.active_template_count} active / ${row.template_count}`
                        )}
                      </TableCell>
                      <TableCell>
                        <Switch
                          size="small"
                          checked={row.is_active}
                          disabled={savingRow !== null}
                          onChange={() => void handleToggleActive(row)}
                          inputProps={{ 'aria-label': `${row.is_active ? 'Deactivate' : 'Activate'} ${row.display_label}` }}
                        />
                      </TableCell>
                      <TableCell align="right">
                        <Tooltip title="Rename / model scope">
                          <IconButton size="small" aria-label={`Edit ${row.display_label}`} onClick={() => void openEdit(row)}>
                            <Edit fontSize="small" />
                          </IconButton>
                        </Tooltip>
                        <Tooltip title="Move to another section">
                          <IconButton
                            size="small"
                            aria-label={`Move ${row.display_label} to another section`}
                            onClick={() => { setMoving(row); setMoveSectionId(''); setFormError(null); }}
                          >
                            <SwapHoriz fontSize="small" />
                          </IconButton>
                        </Tooltip>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          </Paper>
        ))
      )}

      {/* ------------------------------------------------------------------------- create --- */}
      <Dialog open={createOpen} onClose={() => setCreateOpen(false)} fullWidth maxWidth="sm">
        <DialogTitle>Add Minor Inspection Equipment</DialogTitle>
        <DialogContent>
          <Stack spacing={2} mt={1}>
            <Alert severity="info">
              The section, technology and code are fixed once this is created. The name can always
              be changed afterwards. Creating equipment does not create a performa for it.
            </Alert>
            <FormControl fullWidth size="small">
              <InputLabel id="create-minor-equipment-section">Section</InputLabel>
              <Select
                labelId="create-minor-equipment-section"
                label="Section"
                value={createValues.section_id}
                onChange={(event) => setCreateValues((prev) => ({ ...prev, section_id: String(event.target.value) }))}
              >
                {sections.map((section) => (
                  <MenuItem key={section.id} value={String(section.id)}>{section.name}</MenuItem>
                ))}
              </Select>
            </FormControl>
            <FormControl fullWidth size="small">
              <InputLabel id="create-minor-equipment-technology">Technology</InputLabel>
              <Select
                labelId="create-minor-equipment-technology"
                label="Technology"
                value={createValues.technology}
                onChange={(event) => setCreateValues((prev) => ({ ...prev, technology: String(event.target.value) }))}
              >
                {TECHNOLOGIES.map((technology) => (
                  <MenuItem key={technology} value={technology}>{technologyLabel(technology)}</MenuItem>
                ))}
              </Select>
            </FormControl>
            <TextField
              label="Equipment name"
              size="small"
              fullWidth
              value={createValues.name}
              inputProps={{ maxLength: 200 }}
              onChange={(event) => setCreateValues((prev) => ({ ...prev, name: event.target.value }))}
            />
            <TextField
              label="Code"
              size="small"
              fullWidth
              value={createValues.source_code}
              inputProps={{ maxLength: 40 }}
              helperText="Letters, digits and underscore, starting with a letter. Unique within this section and technology, and not editable afterwards."
              onChange={(event) => setCreateValues((prev) => ({ ...prev, source_code: event.target.value.toUpperCase() }))}
            />
            <FormControlLabel
              control={
                <Switch
                  checked={createValues.source_code_is_printed}
                  onChange={(event) => setCreateValues((prev) => ({ ...prev, source_code_is_printed: event.target.checked }))}
                />
              }
              label="This code is printed on the performa"
            />
            <TextField
              label="Locomotive models (optional)"
              size="small"
              fullWidth
              value={createValues.loco_models}
              helperText="Comma-separated, e.g. WAP-7, WAG9. Leave blank to apply to every locomotive of this technology."
              onChange={(event) => setCreateValues((prev) => ({ ...prev, loco_models: event.target.value }))}
            />
            {formError && <Alert severity="error">{formError}</Alert>}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setCreateOpen(false)} disabled={submitting}>Cancel</Button>
          <Button variant="contained" onClick={() => void handleCreate()} disabled={submitting}>
            {submitting ? 'Creating…' : 'Create'}
          </Button>
        </DialogActions>
      </Dialog>

      {/* --------------------------------------------------------------------------- edit --- */}
      <Dialog open={Boolean(editing)} onClose={() => setEditing(null)} fullWidth maxWidth="sm">
        <DialogTitle>Edit Minor Inspection Equipment</DialogTitle>
        <DialogContent>
          {editing && (
            <Stack spacing={2} mt={1}>
              {/* Read-only identity. Shown because the administrator needs to see WHICH slot they
                  are editing, and not editable because each of these is fixed at creation. */}
              <Paper variant="outlined" sx={{ p: 1.5 }}>
                <Typography variant="caption" color="text.secondary">Section · Technology · Code</Typography>
                <Typography variant="body2" fontWeight={600}>
                  {editing.section_name} · {technologyLabel(editing.technology)} ·{' '}
                  <Box component="span" fontFamily="monospace">{editing.source_code}</Box>
                </Typography>
                <Typography variant="caption" color="text.secondary">
                  The code identifies this equipment across migrations and cannot be changed. Use
                  Move to another section to change the section.
                </Typography>
              </Paper>
              <TextField
                label="Equipment name"
                size="small"
                fullWidth
                value={editName}
                inputProps={{ maxLength: 200 }}
                onChange={(event) => setEditName(event.target.value)}
                helperText="Renaming keeps every existing checksheet attached to this same equipment."
              />
              <TextField
                label="Locomotive models"
                size="small"
                fullWidth
                value={editModels}
                helperText="Comma-separated. Leave blank to apply to every locomotive of this technology."
                onChange={(event) => setEditModels(event.target.value)}
              />
              {editTemplates === null ? (
                <Skeleton variant="rectangular" height={60} />
              ) : editTemplates.length === 0 ? (
                <Alert severity="warning">
                  No performa uses this equipment, so no Minor Inspection requirement is generated
                  for it.
                </Alert>
              ) : (
                <Box>
                  <Typography variant="caption" color="text.secondary">
                    Performas using this equipment
                  </Typography>
                  <Stack direction="row" flexWrap="wrap" gap={0.5} mt={0.5}>
                    {editTemplates.map((template) => (
                      <Chip
                        key={template.id}
                        size="small"
                        label={`${template.template_code}${template.is_active ? '' : ' (inactive)'}`}
                        variant={template.is_active ? 'filled' : 'outlined'}
                      />
                    ))}
                  </Stack>
                </Box>
              )}
              <Alert severity="info">
                There is no Delete. This equipment is referenced by its performas and by every
                checksheet ever raised against it, so deleting it would destroy historical records.
                Deactivate it instead: existing checksheets stay exactly as they are, and no new
                requirement is generated for it.
              </Alert>
              {formError && <Alert severity="error">{formError}</Alert>}
            </Stack>
          )}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setEditing(null)} disabled={submitting}>Cancel</Button>
          <Button variant="contained" onClick={() => void handleEditSave()} disabled={submitting}>
            {submitting ? 'Saving…' : 'Save Changes'}
          </Button>
        </DialogActions>
      </Dialog>

      {/* --------------------------------------------------------------------------- move --- */}
      <Dialog open={Boolean(moving)} onClose={() => setMoving(null)} fullWidth maxWidth="sm">
        <DialogTitle>Move to Another Section</DialogTitle>
        <DialogContent>
          {moving && (
            <Stack spacing={2} mt={1}>
              <Typography variant="body2">
                Moving <strong>{moving.display_label}</strong> from <strong>{moving.section_name}</strong>.
              </Typography>
              <Alert severity="info">
                This affects FUTURE work only. Shed visits whose work package is already frozen
                keep the section recorded on their own checksheets, and signed section sign-offs
                never move. The equipment is placed at the end of its new section&apos;s order.
              </Alert>
              {moving.template_count > 0 && (
                <Alert severity="warning">
                  {moving.template_count} performa{moving.template_count === 1 ? '' : 's'} use this
                  equipment. Check that the destination section is the one that should be filling
                  {moving.template_count === 1 ? ' it' : ' them'} from now on.
                </Alert>
              )}
              <FormControl fullWidth size="small">
                <InputLabel id="move-minor-equipment-section">New section</InputLabel>
                <Select
                  labelId="move-minor-equipment-section"
                  label="New section"
                  value={moveSectionId}
                  onChange={(event) => setMoveSectionId(String(event.target.value))}
                >
                  {sections
                    .filter((section) => section.id !== moving.section_id)
                    .map((section) => (
                      <MenuItem key={section.id} value={String(section.id)}>{section.name}</MenuItem>
                    ))}
                </Select>
              </FormControl>
              {formError && <Alert severity="error">{formError}</Alert>}
            </Stack>
          )}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setMoving(null)} disabled={submitting}>Cancel</Button>
          <Button variant="contained" onClick={() => void handleMove()} disabled={submitting || !moveSectionId}>
            {submitting ? 'Moving…' : 'Move Equipment'}
          </Button>
        </DialogActions>
      </Dialog>

      <Snackbar
        open={snackbar.open}
        autoHideDuration={6000}
        onClose={() => setSnackbar((prev) => ({ ...prev, open: false }))}
      >
        <Alert severity={snackbar.severity} onClose={() => setSnackbar((prev) => ({ ...prev, open: false }))}>
          {snackbar.message}
        </Alert>
      </Snackbar>
    </Box>
  );
}
