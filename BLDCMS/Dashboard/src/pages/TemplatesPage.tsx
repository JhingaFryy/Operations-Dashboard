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
  FormControl,
  FormControlLabel,
  IconButton,
  InputLabel,
  ListItemText,
  Menu,
  MenuItem,
  Paper,
  Select,
  SelectChangeEvent,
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
import { Add, Delete, Edit, MoreVert, Search } from '@mui/icons-material';
import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import TemplateLifecycleDialog, { type LifecycleMode } from '../components/templates/TemplateLifecycleDialog';
import { STATUS_CHIP, lifecycleActions, templateStatus, type LifecycleAction } from '../utils/adminCustomization';
import { apiService } from '../services/apiService';
import { useAuth } from '../contexts/AuthContext';
import { ApplicabilityEditorDialog } from '../components/applicability/ApplicabilityEditorDialog';
import { ScheduleVariantCheckboxes } from '../components/applicability/ScheduleVariantCheckboxes';
import { getErrorMessage as sharedGetErrorMessage } from '../utils/apiError';
import type {
  EquipmentItem,
  MinorEquipmentItem,
  SectionItem,
  TemplateCreatePayload,
  TemplateItem,
  TemplateFormValues,
  TemplateUpdatePayload
} from '../types';

const initialFormValues: TemplateFormValues = {
  template_code: '',
  version: 1,
  template_kind: 'equipment',
  equipment_id: '',
  section_id: '',
  technology: '',
  template_name: '',
  description: '',
  is_active: true,
  as_draft: false,
  minor_inspection_equipment_id: '',
  minor_inspection_performa_variant: ''
};

const ACTION_LABELS: Record<LifecycleAction, string> = {
  edit: 'Edit details',
  fields: 'Edit fields',
  preview: 'Preview',
  duplicate: 'Duplicate',
  newVersion: 'Create new version',
  publish: 'Validate and publish',
  archive: 'Archive',
  restore: 'Restore',
  usage: 'Usage and versions',
  delete: 'Delete'
};

const defaultTechnologies = ['CONVENTIONAL', '3_PHASE'];

export default function TemplatesPage() {
  const { role } = useAuth();
  const isAdmin = role === 'Admin';
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const deepLinkHandled = useRef(false);
  const [minorSlots, setMinorSlots] = useState<MinorEquipmentItem[]>([]);
  const [menuAnchor, setMenuAnchor] = useState<{ element: HTMLElement; template: TemplateItem } | null>(null);
  const [lifecycle, setLifecycle] = useState<{ mode: LifecycleMode; template: TemplateItem } | null>(null);

  const [items, setItems] = useState<TemplateItem[]>([]);
  const [equipment, setEquipment] = useState<EquipmentItem[]>([]);
  const [sections, setSections] = useState<SectionItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [page, setPage] = useState(0);
  const [rowsPerPage, setRowsPerPage] = useState(10);
  const [search, setSearch] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [selectedTemplate, setSelectedTemplate] = useState<TemplateItem | null>(null);
  const [formValues, setFormValues] = useState<TemplateFormValues>(initialFormValues);
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  // Minor performa: the schedule variants (and required/optional) chosen at creation, saved through the
  // bulk applicability endpoint once the draft exists. Nothing is published automatically.
  const [minorVariants, setMinorVariants] = useState<string[]>([]);
  const [minorRequired, setMinorRequired] = useState(true);
  // Editing a Minor template: its current Schedule Inspection applicability and the editor dialog.
  const [editApplicability, setEditApplicability] = useState<{ variants: string[]; inactive: string[]; optional: string[] } | null>(null);
  const [applicabilityEditorOpen, setApplicabilityEditorOpen] = useState(false);
  // Set when a Minor draft WAS created but saving its schedules failed: the dialog then edits that draft
  // (so Save can never create a second template) and offers to retry exactly these schedules.
  const [pendingSchedules, setPendingSchedules] = useState<{ variants: string[]; required: boolean } | null>(null);
  const [retryingSchedules, setRetryingSchedules] = useState(false);
  const [snackbar, setSnackbar] = useState<{ open: boolean; message: string; severity: 'success' | 'error' }>({
    open: false,
    message: '',
    severity: 'success'
  });

  const loadTemplates = async () => {
    setLoading(true);

    try {
      const [templatesResponse, equipmentResponse, sectionsResponse] = await Promise.all([
        apiService.getTemplates(),
        apiService.getEquipment(),
        apiService.getSections()
      ]);

      setItems(templatesResponse.data || []);
      setEquipment(equipmentResponse.data || []);
      setSections(sectionsResponse.data || []);
      setError(null);
      if (isAdmin) {
        try {
          setMinorSlots((await apiService.getMinorInspectionEquipment()).data || []);
        } catch {
          setMinorSlots([]);
        }
      }
    } catch (error) {
      const response = (error as { response?: { data?: { detail?: string; message?: string } } }).response;
      setError(response?.data?.detail || response?.data?.message || 'Unable to load templates from the backend.');
      setItems([]);
      setEquipment([]);
      setSections([]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    let mounted = true;
    const fetchData = async () => {
      if (!mounted) return;
      await loadTemplates();
    };

    fetchData();

    return () => { mounted = false; };
  }, []);

  // Global Search (Module 28) deep-links here as /templates?id=<id> - once the list has loaded,
  // resolve and open that record's existing edit dialog exactly once.
  useEffect(() => {
    if (deepLinkHandled.current || loading) return;
    const idParam = searchParams.get('id');
    if (!idParam) return;

    const match = items.find((item) => String(item.id) === idParam);
    if (match) {
      deepLinkHandled.current = true;
      openEditDialog(match);
      searchParams.delete('id');
      setSearchParams(searchParams, { replace: true });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [items, loading, searchParams]);

  const equipmentMap = useMemo(
    () => Object.fromEntries(equipment.map((item) => [item.id, item.equipment_name ?? ''])),
    [equipment]
  );

  const sectionMap = useMemo(
    () => Object.fromEntries(sections.map((item) => [item.id, item.name ?? ''])),
    [sections]
  );

  const scopeLabel = (item: TemplateItem) => {
    if (item.minor_inspection_equipment_id != null) return item.display_name || item.equipment_name || 'Minor Inspection';
    if (item.equipment_id != null) return equipmentMap[item.equipment_id] || 'Unknown equipment';
    if (item.section_id != null) return `Section Common: ${sectionMap[item.section_id] || 'Unknown section'}`;
    return 'Unassigned';
  };

  const technologyOptions = useMemo(() => {
    const unique = Array.from(new Set(items.map((item) => item.technology).filter(Boolean) as string[]));
    return unique.length ? unique : defaultTechnologies;
  }, [items]);

  const filteredItems = useMemo(() => {
    const term = search.trim().toLowerCase();
    if (!term) return items;

    return items.filter((item) => {
      const haystack = [
        item.template_code,
        item.template_name,
        item.technology,
        templateStatus(item),
        scopeLabel(item)
      ]
        .filter(Boolean)
        .join(' ')
        .toLowerCase();

      return haystack.includes(term);
    });
  }, [items, search, equipmentMap, sectionMap]);

  const pagedItems = useMemo(() => {
    const startIndex = page * rowsPerPage;
    return filteredItems.slice(startIndex, startIndex + rowsPerPage);
  }, [filteredItems, page, rowsPerPage]);

  const stats = useMemo(
    () => ({
      total: items.length,
      active: items.filter((item) => templateStatus(item) === 'PUBLISHED').length,
      inactive: items.filter((item) => templateStatus(item) === 'INACTIVE').length,
      drafts: items.filter((item) => templateStatus(item) === 'DRAFT').length,
      archived: items.filter((item) => templateStatus(item) === 'ARCHIVED').length
    }),
    [items]
  );

  const resetDialog = () => {
    setDialogOpen(false);
    setSelectedTemplate(null);
    setFormValues(initialFormValues);
    setFormError(null);
    setMinorVariants([]);
    setMinorRequired(true);
    setEditApplicability(null);
    setPendingSchedules(null);
  };

  const retryPendingSchedules = async () => {
    if (!pendingSchedules || selectedTemplate?.id == null) return;
    setRetryingSchedules(true);
    try {
      await apiService.bulkApplicability({
        template_id: selectedTemplate.id as number,
        schedule_family: 'MINOR',
        workflow_stage_type: 'SCHEDULE_INSPECTION',
        schedule_variants: pendingSchedules.variants,
        is_required: pendingSchedules.required,
      });
      setPendingSchedules(null);
      setFormError(null);
      await loadEditApplicability(selectedTemplate.id as number);
      setSnackbar({ open: true, message: `Schedules ${pendingSchedules.variants.join(', ')} saved for ${selectedTemplate.template_code}.`, severity: 'success' });
    } catch (retryError) {
      setFormError(`Schedules for ${selectedTemplate.template_code} were still not saved: ${getErrorMessage(retryError, 'unknown error')}. ` +
        'The draft is kept and not published; retry later or use "Change schedules".');
    } finally {
      setRetryingSchedules(false);
    }
  };

  const loadEditApplicability = async (templateId: number) => {
    try {
      const res = await apiService.getApplicabilityConfig({ template_id: templateId, workflow_stage_type: 'SCHEDULE_INSPECTION' });
      const rows = res.data.mappings;
      setEditApplicability({
        variants: rows.filter((r) => r.is_active).map((r) => r.schedule_variant as string),
        inactive: rows.filter((r) => !r.is_active).map((r) => r.schedule_variant as string),
        optional: rows.filter((r) => r.is_active && !r.is_required).map((r) => r.schedule_variant as string),
      });
    } catch {
      setEditApplicability(null);
    }
  };

  const openCreateDialog = () => {
    setSelectedTemplate(null);
    setFormValues(initialFormValues);
    setFormError(null);
    setMinorVariants([]);
    setMinorRequired(true);
    setDialogOpen(true);
  };

  const openEditDialog = (template: TemplateItem) => {
    setSelectedTemplate(template);
    setFormValues({
      template_code: template.template_code ?? '',
      version: template.version ?? 1,
      template_kind: template.minor_inspection_equipment_id != null
        ? 'minor'
        : template.equipment_id == null && template.section_id != null ? 'common' : 'equipment',
      equipment_id: template.equipment_id ?? '',
      section_id: template.section_id ?? '',
      technology: template.technology ?? '',
      template_name: template.template_name ?? '',
      description: template.description ?? '',
      is_active: template.is_active ?? true
    });
    setFormError(null);
    setEditApplicability(null);
    if (isAdmin && template.minor_inspection_equipment_id != null && template.id != null) {
      void loadEditApplicability(template.id);
    }
    setDialogOpen(true);
  };

  // The shared extractor always returns a string, including for structured refusals such as
  // { code: 'MINOR_TEMPLATE_RELATIONSHIP', message } - never render `detail` itself.
  const getErrorMessage = (error: unknown, fallback: string) => sharedGetErrorMessage(error, fallback);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();

    if (!formValues.template_code.trim()) {
      setFormError('Template code is required.');
      return;
    }

    if (!(formValues.version > 0)) {
      setFormError('Version must be a positive number.');
      return;
    }

    if (formValues.template_kind === 'equipment' && !formValues.equipment_id) {
      setFormError('Equipment selection is required.');
      return;
    }

    if (formValues.template_kind === 'common' && !formValues.section_id) {
      setFormError('Section selection is required for a section-wide common page template.');
      return;
    }

    const creatingMinor = !selectedTemplate && formValues.template_kind === 'minor';
    if (creatingMinor && !formValues.minor_inspection_equipment_id) {
      setFormError('Choose the Minor Inspection equipment this performa belongs to.');
      return;
    }

    if (!creatingMinor && !formValues.technology.trim()) {
      setFormError('Technology is required.');
      return;
    }

    if (!formValues.template_name.trim()) {
      setFormError('Template name is required.');
      return;
    }

    setSubmitting(true);
    setFormError(null);

    try {
      if (creatingMinor) {
        const slot = minorSlots.find((item) => item.id === Number(formValues.minor_inspection_equipment_id));
        const created = await apiService.createTemplate({
          template_code: formValues.template_code.trim(),
          version: Number(formValues.version),
          technology: slot?.technology ?? formValues.technology.trim(),
          template_name: formValues.template_name.trim(),
          description: formValues.description.trim() || undefined,
          minor_inspection_equipment_id: Number(formValues.minor_inspection_equipment_id),
          minor_inspection_performa_variant: formValues.minor_inspection_performa_variant?.trim() || null,
          as_draft: true
        });
        let message = 'Minor Inspection draft created. Add its checkpoints and schedules, then publish it.';
        if (minorVariants.length > 0 && created.data.id != null) {
          try {
            await apiService.bulkApplicability({
              template_id: created.data.id as number,
              schedule_family: 'MINOR',
              workflow_stage_type: 'SCHEDULE_INSPECTION',
              schedule_variants: minorVariants,
              is_required: minorRequired,
            });
            message = `Minor Inspection draft created for ${minorVariants.join(', ')}. Add its checkpoints, then validate and publish it.`;
          } catch (applicabilityError) {
            // PARTIAL CREATION: the draft exists (inactive, offered nowhere, never published by this flow);
            // only its schedules are missing. Switch the dialog to editing THAT draft - so Save cannot create
            // a duplicate - name it, and offer to retry exactly the chosen schedules.
            const draft = created.data;
            const variants = minorVariants;
            const required = minorRequired;
            await loadTemplates();
            openEditDialog(draft);
            setPendingSchedules({ variants, required });
            setFormError(
              `Draft ${draft.template_code} v${draft.version ?? 1} (template #${draft.id}) was created, but its schedules ` +
              `(${variants.join(', ')}) were not saved: ${getErrorMessage(applicabilityError, 'unknown error')}. ` +
              'Use "Retry saving schedules" below, or "Change schedules". The draft is not published.'
            );
            return;
          }
        }
        setSnackbar({ open: true, message, severity: 'success' });
        resetDialog();
        await loadTemplates();
        return;
      }

      // A Minor template keeps its slot (section / technology); only its metadata is sent.
      const payload: TemplateCreatePayload | TemplateUpdatePayload = {
        template_code: formValues.template_code.trim(),
        version: Number(formValues.version),
        template_name: formValues.template_name.trim(),
        description: formValues.description.trim() || undefined,
        ...(formValues.template_kind === 'minor'
          ? {}
          : {
            technology: formValues.technology.trim(),
            ...(formValues.template_kind === 'equipment'
              ? { equipment_id: Number(formValues.equipment_id) }
              : { section_id: Number(formValues.section_id) })
          })
      };

      if (selectedTemplate) {
        // Drafts go live only by publishing, archived ones only by restoring: never through Active.
        const lifecycleOwned = ['DRAFT', 'ARCHIVED'].includes(templateStatus(selectedTemplate));
        await apiService.updateTemplate(selectedTemplate.id as number, {
          ...payload,
          ...(lifecycleOwned ? {} : { is_active: formValues.is_active })
        });
        setSnackbar({ open: true, message: 'Template updated successfully.', severity: 'success' });
      } else {
        const createResponse = await apiService.createTemplate({
          ...(payload as TemplateCreatePayload),
          ...(isAdmin && formValues.as_draft ? { as_draft: true } : {})
        });
        if (!formValues.is_active && !(isAdmin && formValues.as_draft)) {
          await apiService.updateTemplate(createResponse.data.id as number, { is_active: false });
        }
        setSnackbar({
          open: true,
          message: isAdmin && formValues.as_draft ? 'Draft template created. Publish it when its fields are ready.' : 'Template created successfully.',
          severity: 'success'
        });
      }

      resetDialog();
      await loadTemplates();
    } catch (error) {
      setFormError(getErrorMessage(error, 'Unable to save template.'));
    } finally {
      setSubmitting(false);
    }
  };

  const handleDelete = async () => {
    if (!selectedTemplate?.id) return;

    try {
      await apiService.deleteTemplate(selectedTemplate.id);
      setSnackbar({ open: true, message: 'Template deleted successfully.', severity: 'success' });
      setDeleteDialogOpen(false);
      setSelectedTemplate(null);
      await loadTemplates();
    } catch (error) {
      setSnackbar({ open: true, message: getErrorMessage(error, 'Unable to delete template.'), severity: 'error' });
    }
  };

  return (
    <Box>
      <Stack spacing={2.5}>
        <Paper sx={{ p: 3, borderRadius: 3 }}>
          <Typography variant="h4" fontWeight={700} mb={1}>Templates</Typography>
          <Typography variant="body1" color="text.secondary">Manage templates with equipment mapping, versioning, and backend-powered operations.</Typography>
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
              { label: 'Total Templates', value: stats.total, color: 'primary' as const },
              { label: 'Published', value: stats.active, color: 'success' as const },
              { label: 'Inactive', value: stats.inactive, color: 'warning' as const },
              ...(isAdmin ? [
                { label: 'Drafts', value: stats.drafts, color: 'info' as const },
                { label: 'Archived', value: stats.archived, color: 'default' as const }
              ] : [])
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
            <TextField
              value={search}
              onChange={(event) => { setSearch(event.target.value); setPage(0); }}
              placeholder="Search by code, name, equipment, or technology"
              InputProps={{ startAdornment: <Search sx={{ mr: 1, color: 'text.secondary' }} /> }}
              sx={{ minWidth: { xs: '100%', md: 360 } }}
            />
            <Button variant="contained" startIcon={<Add />} onClick={openCreateDialog}>
              Add Template
            </Button>
          </Stack>
        </Paper>

        {error ? <Alert severity="error">{error}</Alert> : null}

        <Paper sx={{ borderRadius: 3, overflow: 'hidden' }}>
          {loading ? (
            <Box sx={{ p: 3 }}>
              <Skeleton variant="rectangular" height={56} sx={{ mb: 1.5 }} />
              <Skeleton variant="rectangular" height={48} sx={{ mb: 1 }} />
              <Skeleton variant="rectangular" height={48} sx={{ mb: 1 }} />
              <Skeleton variant="rectangular" height={48} />
            </Box>
          ) : filteredItems.length === 0 ? (
            <Box sx={{ p: 5, textAlign: 'center' }}>
              <Typography variant="h6" fontWeight={700} mb={1}>No templates found</Typography>
              <Typography variant="body2" color="text.secondary" mb={2}>Adjust your search or create a new template to get started.</Typography>
              <Button variant="outlined" onClick={() => { setSearch(''); setPage(0); }}>
                Reset search
              </Button>
            </Box>
          ) : (
            <>
              <TableContainer>
                <Table size="small">
                  <TableHead>
                    <TableRow>
                      <TableCell>Template Code</TableCell>
                      <TableCell>Version</TableCell>
                      <TableCell>Template Name</TableCell>
                      <TableCell>Scope</TableCell>
                      <TableCell>Technology</TableCell>
                      <TableCell>Status</TableCell>
                      <TableCell align="right">Actions</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {pagedItems.map((item) => (
                      <TableRow key={item.id ?? item.template_code} hover>
                        <TableCell>{item.template_code}</TableCell>
                        <TableCell>{item.version}</TableCell>
                        <TableCell>{item.template_name}</TableCell>
                        <TableCell>{scopeLabel(item)}</TableCell>
                        <TableCell>{item.technology}</TableCell>
                        <TableCell>
                          <Tooltip title={STATUS_CHIP[templateStatus(item)].hint}>
                            <Chip size="small" label={STATUS_CHIP[templateStatus(item)].label} color={STATUS_CHIP[templateStatus(item)].color} />
                          </Tooltip>
                        </TableCell>
                        <TableCell align="right">
                          {/* Source-generated (Minor Inspection performa) is provenance, not a lock: Admins
                              edit these live. They are deactivated rather than deleted - a hard delete
                              would destroy their source provenance, so no Delete button is offered. */}
                          <Stack direction="row" spacing={1} justifyContent="flex-end" alignItems="center">
                            {item.is_source_controlled ? (
                              <Chip size="small" variant="outlined" color="info" label="Source-generated" />
                            ) : null}
                            {lifecycleActions(item, isAdmin).includes('edit') ? (
                              <IconButton size="small" onClick={() => openEditDialog(item)} aria-label="Edit template">
                                <Edit fontSize="small" />
                              </IconButton>
                            ) : null}
                            {!isAdmin && !item.is_source_controlled && lifecycleActions(item, isAdmin).includes('delete') ? (
                              <IconButton size="small" color="error" onClick={() => { setSelectedTemplate(item); setDeleteDialogOpen(true); }} aria-label="Delete template">
                                <Delete fontSize="small" />
                              </IconButton>
                            ) : null}
                            {isAdmin ? (
                              <IconButton
                                size="small"
                                aria-label={`More actions for ${item.template_code}`}
                                aria-haspopup="menu"
                                onClick={(event) => setMenuAnchor({ element: event.currentTarget, template: item })}
                              >
                                <MoreVert fontSize="small" />
                              </IconButton>
                            ) : null}
                          </Stack>
                        </TableCell>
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
                rowsPerPageOptions={[5, 10, 25]}
              />
            </>
          )}
        </Paper>
      </Stack>

      <Dialog open={dialogOpen} onClose={resetDialog} maxWidth="sm" fullWidth>
        <DialogTitle>{selectedTemplate ? 'Edit Template' : 'Add Template'}</DialogTitle>
        <DialogContent>
          {/* noValidate: handleSubmit performs every required-field check and shows its message in the
              dialog. Browser-native validation must not run here - MUI puts `required` on hidden native
              inputs, and an empty hidden one blocked submission silently (no request, no message). */}
          <Box component="form" id="template-form" noValidate onSubmit={handleSubmit} sx={{ mt: 1 }}>
            <Stack spacing={2.2}>
              {formError ? <Alert severity="error">{formError}</Alert> : null}
              {selectedTemplate?.is_source_controlled ? (
                <Alert severity="info">
                  This template was generated from an approved source definition. Changes made here affect
                  the live template only and do not update the source file or historical migration. Its
                  section, technology and type belong to its inspection slot and cannot be changed; use
                  Active to retire it.
                </Alert>
              ) : null}
              <TextField
                label="Template Code"
                value={formValues.template_code}
                onChange={(event) => setFormValues((current) => ({ ...current, template_code: event.target.value }))}
                required
              />
              <TextField
                label="Version"
                type="number"
                value={formValues.version}
                onChange={(event) => setFormValues((current) => ({ ...current, version: Number(event.target.value) }))}
                required
              />
              <FormControl required>
                <InputLabel id="template-kind-label">Template Type</InputLabel>
                <Select
                  labelId="template-kind-label"
                  disabled={Boolean(selectedTemplate?.is_source_controlled)}
                  value={formValues.template_kind}
                  label="Template Type"
                  onChange={(event: SelectChangeEvent<string>) => {
                    const kind = event.target.value as 'equipment' | 'common';
                    setFormValues((current) => ({ ...current, template_kind: kind }));
                  }}
                >
                  <MenuItem value="equipment">Equipment-specific</MenuItem>
                  <MenuItem value="common">Section-wide common page</MenuItem>
                  {isAdmin && (!selectedTemplate || formValues.template_kind === 'minor') ? (
                    <MenuItem value="minor">Minor Inspection performa</MenuItem>
                  ) : null}
                </Select>
              </FormControl>
              {formValues.template_kind === 'minor' ? (
                <>
                  <FormControl required disabled={Boolean(selectedTemplate)}>
                    <InputLabel id="minor-slot-label">Minor Inspection equipment</InputLabel>
                    <Select
                      labelId="minor-slot-label"
                      value={String(formValues.minor_inspection_equipment_id ?? '')}
                      label="Minor Inspection equipment"
                      onChange={(event: SelectChangeEvent<string>) => {
                        const value = Number(event.target.value);
                        setFormValues((current) => ({ ...current, minor_inspection_equipment_id: Number.isNaN(value) ? '' : value }));
                      }}
                    >
                      <MenuItem value="">Select equipment</MenuItem>
                      {minorSlots.map((slot) => (
                        <MenuItem key={slot.id} value={slot.id}>
                          {slot.section_name} - {slot.display_label} ({slot.technology})
                        </MenuItem>
                      ))}
                    </Select>
                  </FormControl>
                  {!selectedTemplate ? (
                    <>
                      <TextField
                        label="Performa variant (optional)"
                        helperText="Only when this equipment has more than one alternative performa, e.g. a make."
                        value={formValues.minor_inspection_performa_variant ?? ''}
                        onChange={(event) => setFormValues((current) => ({ ...current, minor_inspection_performa_variant: event.target.value }))}
                      />
                      <ScheduleVariantCheckboxes
                        label="Applies to Minor schedules (Schedule Inspection)"
                        selected={minorVariants}
                        onChange={setMinorVariants}
                      />
                      <FormControlLabel
                        control={<Checkbox checked={!minorRequired} onChange={(event) => setMinorRequired(!event.target.checked)} />}
                        label="Optional on these schedules (default: required)"
                      />
                      <Alert severity="info">
                        A new Minor performa starts as a draft; the schedules ticked above are saved with it. Add its checkpoints
                        (each with its IA / IB / IC schedule), then validate and publish it. Publishing replaces the equipment's current performa
                        only if this is created as its next version; otherwise retire the current one first.
                      </Alert>
                    </>
                  ) : isAdmin && selectedTemplate?.id != null ? (
                    <Box sx={{ border: 1, borderColor: 'divider', borderRadius: 2, p: 1.5 }}>
                      <Stack direction="row" alignItems="center" justifyContent="space-between" spacing={1} flexWrap="wrap" useFlexGap>
                        <Box>
                          <Typography variant="subtitle2">Schedule applicability (Schedule Inspection)</Typography>
                          {editApplicability == null ? (
                            <Typography variant="body2" color="text.secondary">Loading…</Typography>
                          ) : editApplicability.variants.length === 0 ? (
                            <Typography variant="body2" color="text.secondary">Not applied to any Minor schedule yet.</Typography>
                          ) : (
                            <Stack direction="row" spacing={0.5} flexWrap="wrap" useFlexGap sx={{ mt: 0.5 }}>
                              {editApplicability.variants.map((v) => (
                                <Chip key={v} size="small" label={editApplicability.optional.includes(v) ? `${v} (optional)` : v} />
                              ))}
                              {editApplicability.inactive.map((v) => <Chip key={v} size="small" variant="outlined" label={`${v} (inactive)`} />)}
                            </Stack>
                          )}
                        </Box>
                        <Stack direction="row" spacing={1}>
                          {pendingSchedules ? (
                            <Button size="small" variant="contained" onClick={retryPendingSchedules} disabled={retryingSchedules}>
                              {retryingSchedules ? 'Saving…' : `Retry saving schedules (${pendingSchedules.variants.join(', ')})`}
                            </Button>
                          ) : null}
                          <Button size="small" variant="outlined" onClick={() => setApplicabilityEditorOpen(true)}>Change schedules</Button>
                        </Stack>
                      </Stack>
                    </Box>
                  ) : null}
                </>
              ) : formValues.template_kind === 'equipment' ? (
                <FormControl required>
                  <InputLabel id="equipment-select-label">Equipment</InputLabel>
                  <Select
                    labelId="equipment-select-label"
                    disabled={Boolean(selectedTemplate?.is_source_controlled)}
                    value={formValues.equipment_id.toString()}
                    label="Equipment"
                    onChange={(event: SelectChangeEvent<string>) => {
                      const value = Number(event.target.value);
                      setFormValues((current) => ({ ...current, equipment_id: Number.isNaN(value) ? '' : value }));
                    }}
                  >
                    <MenuItem value="">Select equipment</MenuItem>
                    {equipment.map((item) => (
                      <MenuItem key={item.id} value={item.id ?? ''}>
                        {item.equipment_name}
                      </MenuItem>
                    ))}
                  </Select>
                </FormControl>
              ) : (
                <FormControl required>
                  <InputLabel id="section-select-label">Section</InputLabel>
                  <Select
                    labelId="section-select-label"
                    disabled={Boolean(selectedTemplate?.is_source_controlled)}
                    value={formValues.section_id.toString()}
                    label="Section"
                    onChange={(event: SelectChangeEvent<string>) => {
                      const value = Number(event.target.value);
                      setFormValues((current) => ({ ...current, section_id: Number.isNaN(value) ? '' : value }));
                    }}
                  >
                    <MenuItem value="">Select section</MenuItem>
                    {sections.map((item) => (
                      <MenuItem key={item.id} value={item.id ?? ''}>
                        {item.name}
                      </MenuItem>
                    ))}
                  </Select>
                </FormControl>
              )}
              {/* A Minor performa takes its technology from its inspection slot, so this is hidden and
                  NOT required for it. */}
              <FormControl
                required={formValues.template_kind !== 'minor'}
                sx={{ display: formValues.template_kind === 'minor' ? 'none' : undefined }}
              >
                <InputLabel id="technology-select-label">Technology</InputLabel>
                <Select
                  labelId="technology-select-label"
                  disabled={Boolean(selectedTemplate?.is_source_controlled)}
                  value={formValues.technology}
                  label="Technology"
                  onChange={(event: SelectChangeEvent<string>) => setFormValues((current) => ({ ...current, technology: event.target.value }))}
                >
                  <MenuItem value="">Select technology</MenuItem>
                  {technologyOptions.map((technology) => (
                    <MenuItem key={technology} value={technology}>
                      {technology}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
              <TextField
                label="Template Name"
                value={formValues.template_name}
                onChange={(event) => setFormValues((current) => ({ ...current, template_name: event.target.value }))}
                required
              />
              <TextField
                label="Description"
                multiline
                minRows={3}
                value={formValues.description}
                onChange={(event) => setFormValues((current) => ({ ...current, description: event.target.value }))}
              />
              {isAdmin && !selectedTemplate && formValues.template_kind !== 'minor' ? (
                <FormControlLabel
                  control={
                    <Checkbox
                      checked={Boolean(formValues.as_draft)}
                      onChange={(event) => setFormValues((current) => ({ ...current, as_draft: event.target.checked }))}
                    />
                  }
                  label="Create as a draft (publish it when its fields are ready)"
                />
              ) : null}
              {formValues.template_kind !== 'minor' || selectedTemplate ? (
                selectedTemplate && ['DRAFT', 'ARCHIVED'].includes(templateStatus(selectedTemplate)) ? (
                  <Alert severity="info">
                    {templateStatus(selectedTemplate) === 'DRAFT'
                      ? 'This is a draft: it becomes live only through Validate and publish.'
                      : 'This template is archived: restore it before switching it on.'}
                  </Alert>
                ) : !(isAdmin && !selectedTemplate && formValues.as_draft) ? (
                  <FormControlLabel
                    control={
                      <Checkbox
                        checked={formValues.is_active}
                        onChange={(event) => setFormValues((current) => ({ ...current, is_active: event.target.checked }))}
                      />
                    }
                    label="Active"
                  />
                ) : null
              ) : null}
            </Stack>
          </Box>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 3 }}>
          <Button onClick={resetDialog} disabled={submitting}>Cancel</Button>
          <Button type="submit" form="template-form" variant="contained" disabled={submitting}>
            {selectedTemplate ? 'Save Changes' : 'Create Template'}
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog open={deleteDialogOpen} onClose={() => setDeleteDialogOpen(false)}>
        <DialogTitle>Delete template</DialogTitle>
        <DialogContent>
          <Typography>Are you sure you want to delete <strong>{selectedTemplate?.template_code || 'this template'}</strong>?</Typography>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 3 }}>
          <Button onClick={() => setDeleteDialogOpen(false)} disabled={submitting}>Cancel</Button>
          <Button color="error" variant="contained" onClick={handleDelete} disabled={submitting}>
            Delete
          </Button>
        </DialogActions>
      </Dialog>

      <Menu anchorEl={menuAnchor?.element ?? null} open={Boolean(menuAnchor)} onClose={() => setMenuAnchor(null)}>
        {menuAnchor ? lifecycleActions(menuAnchor.template, isAdmin)
          // A source-generated template keeps its provenance: it is archived, never hard-deleted.
          .filter((action) => !(action === 'delete' && menuAnchor.template.is_source_controlled))
          .map((action) => (
            <MenuItem
              key={action}
              onClick={() => {
                const template = menuAnchor.template;
                setMenuAnchor(null);
                if (action === 'edit') openEditDialog(template);
                else if (action === 'fields') navigate(`/template-fields?template=${template.id}`);
                else if (action === 'delete') { setSelectedTemplate(template); setDeleteDialogOpen(true); }
                else setLifecycle({ mode: action as LifecycleMode, template });
              }}
            >
              <ListItemText primary={ACTION_LABELS[action]} />
            </MenuItem>
          )) : null}
      </Menu>

      <TemplateLifecycleDialog
        mode={lifecycle?.mode ?? null}
        template={lifecycle?.template ?? null}
        onClose={() => setLifecycle(null)}
        onDone={(message) => {
          setLifecycle(null);
          setSnackbar({ open: true, message, severity: 'success' });
          void loadTemplates();
        }}
      />

      <ApplicabilityEditorDialog
        open={applicabilityEditorOpen}
        onClose={() => setApplicabilityEditorOpen(false)}
        onSaved={async () => {
          setApplicabilityEditorOpen(false);
          setPendingSchedules(null);
          setFormError(null);
          if (selectedTemplate?.id != null) await loadEditApplicability(selectedTemplate.id);
          setSnackbar({ open: true, message: 'Schedule applicability saved.', severity: 'success' });
        }}
        templates={items}
        templateLabel={(t, id) => (t ? `${t.template_name} (${t.template_code} v${t.version ?? 1})` : `Template #${id}`)}
        initialTemplateId={selectedTemplate?.id ?? undefined}
        initialStage="SCHEDULE_INSPECTION"
        lockTemplate
      />

      <Snackbar
        open={snackbar.open}
        autoHideDuration={4000}
        onClose={() => setSnackbar((current) => ({ ...current, open: false }))}
        message={snackbar.message}
      />
    </Box>
  );
}
