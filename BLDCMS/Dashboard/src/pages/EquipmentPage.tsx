import {
  Alert,
  Box,
  Button,
  Checkbox,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  IconButton,
  MenuItem,
  Paper,
  Skeleton,
  Snackbar,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TablePagination,
  TableRow,
  TextField,
  Tooltip,
  Typography
} from '@mui/material';
import { Add, ContentCopy, Delete, Edit, PowerSettingsNew, Restore, Search } from '@mui/icons-material';
import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useAuth } from '../contexts/AuthContext';
import { apiService } from '../services/apiService';
import type { EquipmentDependencyReport, EquipmentDirectoryItem, EquipmentItem } from '../types';
import { dependencySummary, filterEquipment, type EquipmentStatusFilter } from '../utils/adminCustomization';
import { getErrorMessage } from '../utils/apiError';

interface EquipmentForm {
  equipment_code: string;
  equipment_name: string;
  description: string;
}

type Row = EquipmentDirectoryItem;

const emptyForm: EquipmentForm = { equipment_code: '', equipment_name: '', description: '' };

/** Non-Admins have no directory endpoint: their plain list is shown read-only, with zero counts. */
function toRow(item: EquipmentItem): Row {
  return {
    id: item.id as number,
    equipment_code: item.equipment_code ?? '',
    equipment_name: item.equipment_name ?? '',
    description: item.description ?? null,
    is_active: item.is_active !== false,
    used_in: item.used_in ?? 'Not Mapped',
    active_mapping_count: 0,
    template_count: 0,
    checksheet_count: 0,
  };
}

export default function EquipmentPage() {
  const { role } = useAuth();
  const isAdmin = role === 'Admin';
  const [searchParams, setSearchParams] = useSearchParams();
  const deepLinkHandled = useRef(false);

  const [items, setItems] = useState<Row[]>([]);
  const [loading, setLoading] = useState(true);
  const [page, setPage] = useState(0);
  const [rowsPerPage, setRowsPerPage] = useState(10);
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<EquipmentStatusFilter>('all');
  const [error, setError] = useState<string | null>(null);

  const [dialogOpen, setDialogOpen] = useState(false);
  const [selected, setSelected] = useState<Row | null>(null);
  const [formValues, setFormValues] = useState<EquipmentForm>(emptyForm);
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  // Deactivate / delete / restore all start from the dependency report.
  const [action, setAction] = useState<'deactivate' | 'delete' | 'restore' | null>(null);
  const [deps, setDeps] = useState<EquipmentDependencyReport | null>(null);
  const [depsError, setDepsError] = useState<string | null>(null);
  const [restoreMappings, setRestoreMappings] = useState<number[]>([]);

  const [cloneOpen, setCloneOpen] = useState(false);
  const [cloneForm, setCloneForm] = useState({ equipment_code: '', equipment_name: '', copy_mappings: true });

  const [snackbar, setSnackbar] = useState<{ open: boolean; message: string }>({ open: false, message: '' });
  const notify = (message: string) => setSnackbar({ open: true, message });

  const loadEquipment = async () => {
    setLoading(true);
    try {
      if (isAdmin) {
        const response = await apiService.getEquipmentDirectory();
        setItems(response.data || []);
      } else {
        const response = await apiService.getEquipment();
        setItems((response.data || []).map(toRow));
      }
      setError(null);
    } catch (err) {
      setItems([]);
      setError(getErrorMessage(err, 'Unable to load equipment from the backend.'));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadEquipment();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isAdmin]);

  // Global Search (Module 28) deep-links here as /equipment?id=<id>.
  useEffect(() => {
    if (deepLinkHandled.current || loading) return;
    const idParam = searchParams.get('id');
    if (!idParam) return;
    const match = items.find((item) => String(item.id) === idParam);
    if (match) {
      deepLinkHandled.current = true;
      if (isAdmin) openEditDialog(match);
      searchParams.delete('id');
      setSearchParams(searchParams, { replace: true });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [items, loading, searchParams]);

  const filteredItems = useMemo(() => filterEquipment(items, search, statusFilter), [items, search, statusFilter]);
  const pagedItems = useMemo(
    () => filteredItems.slice(page * rowsPerPage, page * rowsPerPage + rowsPerPage),
    [filteredItems, page, rowsPerPage],
  );
  const stats = useMemo(() => ({
    total: items.length,
    active: items.filter((item) => item.is_active).length,
    inactive: items.filter((item) => !item.is_active).length,
  }), [items]);

  // The code of anything already mapped, templated or used decides model resolution and appears on
  // its checksheets, so the server refuses to rename it (EQUIPMENT_CODE_IN_USE); say so up front.
  const codeLocked = Boolean(selected && (selected.active_mapping_count || selected.template_count || selected.checksheet_count));

  const resetDialog = () => {
    setDialogOpen(false);
    setSelected(null);
    setFormValues(emptyForm);
    setFormError(null);
  };

  const openCreateDialog = () => {
    setSelected(null);
    setFormValues(emptyForm);
    setFormError(null);
    setDialogOpen(true);
  };

  const openEditDialog = (row: Row) => {
    setSelected(row);
    setFormValues({ equipment_code: row.equipment_code, equipment_name: row.equipment_name, description: row.description ?? '' });
    setFormError(null);
    setDialogOpen(true);
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!formValues.equipment_code.trim()) { setFormError('Equipment code is required.'); return; }
    if (formValues.equipment_code.trim().length > 20) { setFormError('Equipment code must be at most 20 characters.'); return; }
    if (!formValues.equipment_name.trim()) { setFormError('Equipment name is required.'); return; }
    setSubmitting(true);
    setFormError(null);
    try {
      const payload = {
        equipment_code: formValues.equipment_code.trim(),
        equipment_name: formValues.equipment_name.trim(),
        description: formValues.description.trim(),
      };
      if (selected) {
        // Partial update: the active flag is changed only through Deactivate / Restore.
        await apiService.updateEquipment(selected.id, payload);
      } else {
        await apiService.createEquipment(payload);
      }
      notify(selected ? 'Equipment updated.' : 'Equipment created.');
      resetDialog();
      await loadEquipment();
    } catch (err) {
      setFormError(getErrorMessage(err, 'The equipment could not be saved.'));
    } finally {
      setSubmitting(false);
    }
  };

  const openAction = async (row: Row, next: 'deactivate' | 'delete' | 'restore') => {
    setSelected(row);
    setAction(next);
    setDeps(null);
    setDepsError(null);
    setRestoreMappings([]);
    try {
      const response = await apiService.getEquipmentDependencies(row.id);
      setDeps(response.data);
    } catch (err) {
      setDepsError(getErrorMessage(err, 'Unable to load what refers to this equipment.'));
    }
  };

  const closeAction = () => {
    setAction(null);
    setSelected(null);
    setDeps(null);
  };

  const confirmAction = async () => {
    if (!selected || !action) return;
    setSubmitting(true);
    try {
      if (action === 'deactivate') {
        const response = await apiService.deactivateEquipment(selected.id);
        const count = response.data.deactivated_mapping_ids.length;
        notify(`Equipment deactivated${count ? `; ${count} section mapping(s) switched off` : ''}.`);
      } else if (action === 'restore') {
        await apiService.restoreEquipment(selected.id, restoreMappings);
        notify('Equipment restored.');
      } else {
        await apiService.deleteEquipment(selected.id);
        notify('Equipment deleted.');
      }
      closeAction();
      await loadEquipment();
    } catch (err) {
      setDepsError(getErrorMessage(err, 'The action could not be completed.'));
    } finally {
      setSubmitting(false);
    }
  };

  const confirmClone = async () => {
    if (!selected) return;
    setSubmitting(true);
    try {
      await apiService.cloneEquipment(selected.id, {
        equipment_code: cloneForm.equipment_code.trim(),
        equipment_name: cloneForm.equipment_name.trim(),
        copy_mappings: cloneForm.copy_mappings,
      });
      notify('Equipment cloned as inactive. Add its templates, then restore it to make it live.');
      setCloneOpen(false);
      setSelected(null);
      await loadEquipment();
    } catch (err) {
      setFormError(getErrorMessage(err, 'The equipment could not be cloned.'));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Box>
      <Stack spacing={2.5}>
        <Paper sx={{ p: 3, borderRadius: 3 }}>
          <Typography variant="h4" fontWeight={700} mb={1}>Equipment</Typography>
          <Typography variant="body1" color="text.secondary">
            {isAdmin
              ? 'Create, describe, deactivate and restore equipment. Equipment with history is never deleted: deactivating it takes it out of new work only.'
              : 'Equipment inventory.'}
          </Typography>
        </Paper>

        <Stack direction={{ xs: 'column', md: 'row' }} spacing={2}>
          {loading ? (
            Array.from({ length: 3 }).map((_, index) => (
              <Paper key={index} sx={{ flex: 1, p: 2.5, borderRadius: 3 }}>
                <Skeleton variant="text" width="40%" />
                <Skeleton variant="text" width="70%" sx={{ mt: 1 }} />
              </Paper>
            ))
          ) : (
            [
              { label: 'Total Equipment', value: stats.total },
              { label: 'Active', value: stats.active },
              { label: 'Inactive', value: stats.inactive },
            ].map((card) => (
              <Paper key={card.label} sx={{ flex: 1, p: 2.5, borderRadius: 3 }}>
                <Typography variant="overline" color="text.secondary">{card.label}</Typography>
                <Typography variant="h4" fontWeight={700}>{card.value}</Typography>
              </Paper>
            ))
          )}
        </Stack>

        <Paper sx={{ p: 3, borderRadius: 3 }}>
          <Stack direction={{ xs: 'column', md: 'row' }} spacing={2} alignItems={{ xs: 'stretch', md: 'center' }} justifyContent="space-between">
            <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
              <TextField
                value={search}
                onChange={(event) => { setSearch(event.target.value); setPage(0); }}
                placeholder="Search code, name or description"
                inputProps={{ 'aria-label': 'Search equipment' }}
                InputProps={{ startAdornment: <Search sx={{ mr: 1, color: 'text.secondary' }} /> }}
                sx={{ minWidth: { xs: '100%', md: 320 } }}
              />
              <TextField
                select
                label="Status"
                value={statusFilter}
                onChange={(event) => { setStatusFilter(event.target.value as EquipmentStatusFilter); setPage(0); }}
                sx={{ minWidth: 160 }}
              >
                <MenuItem value="all">All</MenuItem>
                <MenuItem value="active">Active</MenuItem>
                <MenuItem value="inactive">Inactive</MenuItem>
              </TextField>
            </Stack>
            {isAdmin ? (
              <Button variant="contained" startIcon={<Add />} onClick={openCreateDialog}>Add Equipment</Button>
            ) : null}
          </Stack>
        </Paper>

        {error ? <Alert severity="error">{error}</Alert> : null}

        <Paper sx={{ borderRadius: 3, overflow: 'hidden' }}>
          {loading ? (
            <Box sx={{ p: 3 }}>
              <Skeleton variant="rectangular" height={56} sx={{ mb: 1.5 }} />
              <Skeleton variant="rectangular" height={48} sx={{ mb: 1 }} />
              <Skeleton variant="rectangular" height={48} />
            </Box>
          ) : filteredItems.length === 0 ? (
            <Box sx={{ p: 5, textAlign: 'center' }}>
              <Typography variant="h6" fontWeight={700} mb={1}>No equipment found</Typography>
              <Button variant="outlined" onClick={() => { setSearch(''); setStatusFilter('all'); setPage(0); }}>
                Reset filters
              </Button>
            </Box>
          ) : (
            <>
              <TableContainer>
                <Table size="small">
                  <TableHead>
                    <TableRow>
                      <TableCell>Code</TableCell>
                      <TableCell>Name</TableCell>
                      <TableCell>Used In</TableCell>
                      {isAdmin ? <TableCell align="right">Mappings / Templates / Checksheets</TableCell> : null}
                      <TableCell>Status</TableCell>
                      {isAdmin ? <TableCell align="right">Actions</TableCell> : null}
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {pagedItems.map((item) => (
                      <TableRow key={item.id} hover>
                        <TableCell>{item.equipment_code}</TableCell>
                        <TableCell>
                          <Typography variant="body2" fontWeight={600}>{item.equipment_name}</Typography>
                          {item.description ? (
                            <Typography variant="caption" color="text.secondary">{item.description}</Typography>
                          ) : null}
                        </TableCell>
                        <TableCell>{item.used_in || 'Not Mapped'}</TableCell>
                        {isAdmin ? (
                          <TableCell align="right">
                            {item.active_mapping_count} / {item.template_count} / {item.checksheet_count}
                          </TableCell>
                        ) : null}
                        <TableCell>
                          <Chip size="small" label={item.is_active ? 'Active' : 'Inactive'} color={item.is_active ? 'success' : 'default'} />
                        </TableCell>
                        {isAdmin ? (
                          <TableCell align="right">
                            <Stack direction="row" spacing={0.5} justifyContent="flex-end">
                              <Tooltip title="Edit name, code and description">
                                <IconButton size="small" aria-label={`Edit ${item.equipment_code}`} onClick={() => openEditDialog(item)}>
                                  <Edit fontSize="small" />
                                </IconButton>
                              </Tooltip>
                              <Tooltip title="Clone as a new, inactive equipment">
                                <IconButton
                                  size="small"
                                  aria-label={`Clone ${item.equipment_code}`}
                                  onClick={() => {
                                    setSelected(item);
                                    setFormError(null);
                                    setCloneForm({ equipment_code: '', equipment_name: `${item.equipment_name} (copy)`, copy_mappings: true });
                                    setCloneOpen(true);
                                  }}
                                >
                                  <ContentCopy fontSize="small" />
                                </IconButton>
                              </Tooltip>
                              {item.is_active ? (
                                <Tooltip title="Deactivate: take out of new work">
                                  <IconButton size="small" aria-label={`Deactivate ${item.equipment_code}`} onClick={() => void openAction(item, 'deactivate')}>
                                    <PowerSettingsNew fontSize="small" />
                                  </IconButton>
                                </Tooltip>
                              ) : (
                                <Tooltip title="Restore">
                                  <IconButton size="small" aria-label={`Restore ${item.equipment_code}`} onClick={() => void openAction(item, 'restore')}>
                                    <Restore fontSize="small" />
                                  </IconButton>
                                </Tooltip>
                              )}
                              <Tooltip title={item.template_count || item.checksheet_count || item.active_mapping_count
                                ? 'In use: deactivate instead' : 'Delete permanently'}>
                                <span>
                                  <IconButton
                                    size="small"
                                    color="error"
                                    aria-label={`Delete ${item.equipment_code}`}
                                    onClick={() => void openAction(item, 'delete')}
                                  >
                                    <Delete fontSize="small" />
                                  </IconButton>
                                </span>
                              </Tooltip>
                            </Stack>
                          </TableCell>
                        ) : null}
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </TableContainer>
              <TablePagination
                component="div"
                count={filteredItems.length}
                page={page}
                rowsPerPage={rowsPerPage}
                onPageChange={(_, nextPage) => setPage(nextPage)}
                onRowsPerPageChange={(event) => { setRowsPerPage(parseInt(event.target.value, 10)); setPage(0); }}
                rowsPerPageOptions={[5, 10, 25, 50]}
              />
            </>
          )}
        </Paper>
      </Stack>

      <Dialog open={dialogOpen} onClose={resetDialog} maxWidth="sm" fullWidth>
        <DialogTitle>{selected ? 'Edit Equipment' : 'Add Equipment'}</DialogTitle>
        <DialogContent>
          <Box component="form" id="equipment-form" onSubmit={handleSubmit} sx={{ mt: 1 }}>
            <Stack spacing={2.2}>
              {formError ? <Alert severity="error">{formError}</Alert> : null}
              <TextField
                label="Equipment Code"
                value={formValues.equipment_code}
                onChange={(event) => setFormValues((current) => ({ ...current, equipment_code: event.target.value }))}
                required
                disabled={codeLocked}
                inputProps={{ maxLength: 20 }}
                helperText={codeLocked
                  ? 'This equipment is mapped, templated or has checksheets, so its code is fixed: it decides model resolution and appears on its history.'
                  : 'Unique, up to 20 characters. A model suffix (e.g. -WAP7) selects which locomotive model it applies to.'}
              />
              <TextField
                label="Equipment Name"
                value={formValues.equipment_name}
                onChange={(event) => setFormValues((current) => ({ ...current, equipment_name: event.target.value }))}
                required
                inputProps={{ maxLength: 100 }}
              />
              <TextField
                label="Description"
                value={formValues.description}
                onChange={(event) => setFormValues((current) => ({ ...current, description: event.target.value }))}
                multiline
                minRows={2}
              />
            </Stack>
          </Box>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 3 }}>
          <Button onClick={resetDialog}>Cancel</Button>
          <Button type="submit" form="equipment-form" variant="contained" disabled={submitting}>
            {selected ? 'Save Changes' : 'Create Equipment'}
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog open={action !== null} onClose={closeAction} maxWidth="sm" fullWidth>
        <DialogTitle>
          {action === 'deactivate' ? 'Deactivate equipment' : action === 'restore' ? 'Restore equipment' : 'Delete equipment'}
          {selected ? ` - ${selected.equipment_code}` : ''}
        </DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ mt: 1 }}>
            {depsError ? <Alert severity="error">{depsError}</Alert> : null}
            {!deps && !depsError ? <Skeleton variant="rectangular" height={64} /> : null}
            {deps && action === 'deactivate' ? (
              <Alert severity="warning">
                {dependencySummary(deps)} Open visits that already pinned this equipment finish their work; new work will not include it.
              </Alert>
            ) : null}
            {deps && action === 'delete' ? (
              deps.deletable
                ? <Alert severity="info">Nothing refers to this equipment. Deleting it is permanent.</Alert>
                : <Alert severity="error">{dependencySummary(deps)} It cannot be deleted - deactivate it instead.</Alert>
            ) : null}
            {deps && action === 'restore' ? (
              <>
                <Typography variant="body2">
                  Choose which section mappings to switch back on. Unticked mappings stay off.
                </Typography>
                {deps.mappings.filter((m) => !m.is_active).length === 0 ? (
                  <Typography variant="body2" color="text.secondary">No inactive mappings.</Typography>
                ) : deps.mappings.filter((m) => !m.is_active).map((mapping) => (
                  <FormControlLabel
                    key={mapping.id}
                    control={(
                      <Checkbox
                        checked={restoreMappings.includes(mapping.id)}
                        onChange={(event) => setRestoreMappings((current) => (event.target.checked
                          ? [...current, mapping.id]
                          : current.filter((id) => id !== mapping.id)))}
                      />
                    )}
                    label={`${mapping.section_name ?? `Section ${mapping.section_id}`} - ${mapping.technology}`}
                  />
                ))}
              </>
            ) : null}
          </Stack>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 3 }}>
          <Button onClick={closeAction}>Cancel</Button>
          <Button
            variant="contained"
            color={action === 'restore' ? 'primary' : 'error'}
            onClick={() => void confirmAction()}
            disabled={submitting || !deps || (action === 'delete' && !deps.deletable)}
          >
            {action === 'deactivate' ? 'Deactivate' : action === 'restore' ? 'Restore' : 'Delete permanently'}
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog open={cloneOpen} onClose={() => setCloneOpen(false)} maxWidth="sm" fullWidth>
        <DialogTitle>Clone equipment{selected ? ` - ${selected.equipment_code}` : ''}</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ mt: 1 }}>
            {formError ? <Alert severity="error">{formError}</Alert> : null}
            <Alert severity="info">The copy is created inactive. Templates are not copied - duplicate them from the Templates page.</Alert>
            <TextField
              label="New equipment code"
              value={cloneForm.equipment_code}
              onChange={(event) => setCloneForm((current) => ({ ...current, equipment_code: event.target.value }))}
              inputProps={{ maxLength: 20 }}
              required
            />
            <TextField
              label="New equipment name"
              value={cloneForm.equipment_name}
              onChange={(event) => setCloneForm((current) => ({ ...current, equipment_name: event.target.value }))}
              required
            />
            <FormControlLabel
              control={(
                <Checkbox
                  checked={cloneForm.copy_mappings}
                  onChange={(event) => setCloneForm((current) => ({ ...current, copy_mappings: event.target.checked }))}
                />
              )}
              label="Copy section / technology mappings (inactive)"
            />
          </Stack>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 3 }}>
          <Button onClick={() => setCloneOpen(false)}>Cancel</Button>
          <Button
            variant="contained"
            onClick={() => void confirmClone()}
            disabled={submitting || !cloneForm.equipment_code.trim() || !cloneForm.equipment_name.trim()}
          >
            Clone
          </Button>
        </DialogActions>
      </Dialog>

      <Snackbar
        open={snackbar.open}
        autoHideDuration={4000}
        onClose={() => setSnackbar((current) => ({ ...current, open: false }))}
        message={snackbar.message}
      />
    </Box>
  );
}
