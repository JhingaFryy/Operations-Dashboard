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
  MenuItem,
  Paper,
  Select,
  SelectChangeEvent,
  Skeleton,
  Snackbar,
  Stack,
  Switch,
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
import { Add, ArrowDownward, ArrowUpward, Close, ContentCopy, Delete, Edit, History, PlaylistAdd, RemoveCircleOutline, Restore, Search, VerticalAlignBottom, VerticalAlignTop } from '@mui/icons-material';
import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  FIELD_TYPE_LABELS,
  boundsProblem,
  boundsSummary,
  canonicalLocoModels,
  describeChanges,
  apiErrorDetail,
  installedClientProblem,
  isRevisionRequired,
  meaningChanges,
} from '../utils/adminCustomization';
import {
  EMPTY_TEMPLATE_FILTERS,
  filtersForLinkedTemplate,
  filterTemplates,
  hiddenByStatus,
  lifecycleSuffix,
  STATUS_FILTER_OPTIONS,
  hasActiveTemplateFilters,
  templateFilterOptions,
  type TemplateFilters,
} from '../utils/templateFilters';
import { apiService } from '../services/apiService';
import { getErrorMessage as sharedGetErrorMessage } from '../utils/apiError';
import type {
  TemplateFieldCreatePayload,
  TemplateFieldItem,
  TemplateFieldFormValues,
  TemplateFieldUpdatePayload,
  TemplateItem
} from '../types';

const fieldTypes = [
  'text',
  'textarea',
  'number',
  'numeric_range',
  'group',
  'boolean',
  'select',
  'radio',
  'checkbox',
  'date',
  'datetime'
] as const;

// Option-bearing types; every other type saves with no options (the backend clears stale ones).
const OPTION_TYPES = ['select', 'radio'];
// Values are stored as text, so once a field has saved values its type may only move within these.
const TEXT_FAMILY = ['text', 'textarea', 'select', 'radio'];
// Minor Inspection runtime schedules, materialized by the backend's schedule resolver
// (IA0 and IC0 follow IC).
const SCHEDULE_PRESETS = [
  { label: 'IA/IB/IC', variants: 'IA, IA0, IB, IC, IC0' },
  { label: 'IC', variants: 'IA0, IC, IC0' },
  { label: 'IA/IC', variants: 'IA, IA0, IC, IC0' },
  { label: 'IB/IC', variants: 'IA0, IB, IC, IC0' },
  { label: 'IA/IB', variants: 'IA, IB' },
  { label: 'IA', variants: 'IA' },
  { label: 'IB', variants: 'IB' }
];

const emptyFormValues: TemplateFieldFormValues = {
  template_id: '',
  display_order: 1,
  field_label: '',
  field_key: '',
  field_type: 'text',
  required: true,
  unit: '',
  default_value: '',
  options: '',
  help_text: '',
  is_active: true,
  min_value: '',
  max_value: '',
  decimal_precision: '',
  standard_value: '',
  authority_reference: '',
  parent_field_id: '',
  page_number: 1,
  schedule_label: '',
  min_inclusive: true,
  max_inclusive: true,
  validation_message: '',
  loco_models: ''
};

// Bounds are evaluated on any field that has them (validation_service), so they are offered for the
// numeric types where they are normal, and kept as-is on every other type.
const BOUND_TYPES = ['number', 'numeric_range'];

const splitOptions = (raw: string | null | undefined) =>
  (raw ?? '').split(',').map((option) => option.trim()).filter(Boolean);

export default function TemplateFieldsPage() {
  const [items, setItems] = useState<TemplateFieldItem[]>([]);
  const [templates, setTemplates] = useState<TemplateItem[]>([]);
  const [selectedTemplateId, setSelectedTemplateId] = useState<number | ''>('');
  const [loading, setLoading] = useState(true);
  const [page, setPage] = useState(0);
  const [rowsPerPage, setRowsPerPage] = useState(10);
  const [search, setSearch] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [selectedField, setSelectedField] = useState<TemplateFieldItem | null>(null);
  const [formValues, setFormValues] = useState<TemplateFieldFormValues>(emptyFormValues);
  const [formError, setFormError] = useState<string | null>(null);
  // Dropdown options are edited as a list and saved in the existing comma-separated representation.
  const [optionItems, setOptionItems] = useState<string[]>([]);
  const [togglingId, setTogglingId] = useState<number | null>(null);
  const [movingId, setMovingId] = useState<number | null>(null);
  const [insertAnchor, setInsertAnchor] = useState<{ field: TemplateFieldItem; placement: 'before' | 'after' } | null>(null);
  const [submitting, setSubmitting] = useState(false);
  // An answered field whose format/meaning changes is saved as a revision, after confirmation.
  const [revision, setRevision] = useState<{ changed: string[]; payload: TemplateFieldUpdatePayload; openCount?: number } | null>(null);
  const [cloneSource, setCloneSource] = useState<TemplateFieldItem | null>(null);
  const [cloneKey, setCloneKey] = useState('');
  const [history, setHistory] = useState<{ field: TemplateFieldItem; rows: Array<TemplateFieldItem & { answer_count: number }> } | null>(null);
  const initialForm = useRef<string>('');
  const [searchParams] = useSearchParams();
  const deepLinkTemplate = useRef<number | null>(Number(searchParams.get('template')) || null);
  const [snackbar, setSnackbar] = useState<{ open: boolean; message: string; severity: 'success' | 'error' }>({
    open: false,
    message: '',
    severity: 'success'
  });

  const loadTemplates = async () => {
    setLoading(true);
    try {
      const response = await apiService.getTemplates();
      const payload = response.data || [];
      setTemplates(payload);
      // /template-fields?template=<id> (from the Templates page) opens that template directly.
      const linked = deepLinkTemplate.current;
      const linkedTemplate = linked ? payload.find((template) => template.id === linked) : undefined;
      if (linked && linkedTemplate) {
        // Keep the linked template visible whatever its status, or the page would fall back to
        // another template (the default filter shows active templates only).
        setTemplateFilters(filtersForLinkedTemplate(linkedTemplate));
        setSelectedTemplateId(linked);
        deepLinkTemplate.current = null;
      } else if (payload.length > 0) {
        // Functional update: a reload (or a repeated effect) never overrides a selection already made.
        setSelectedTemplateId((current) => (current === '' ? payload[0].id ?? '' : current));
      }
      setError(null);
    } catch (err) {
      setError(getErrorMessage(err, 'Unable to load templates from the backend.'));
      setTemplates([]);
    } finally {
      setLoading(false);
    }
  };

  // "Source-generated": the template came from an approved Minor Inspection source definition. That
  // is provenance, not a lock - every CRUD control stays available. Minor templates additionally
  // carry a runtime schedule per checkpoint, edited below.
  const selectedTemplate = templates.find((template) => template.id === selectedTemplateId);
  const isSourceGenerated = Boolean(
    selectedTemplate?.is_source_controlled || items.some((item) => item.is_source_controlled)
  );
  const formTemplate = templates.find((template) => template.id === formValues.template_id);
  const formIsMinor = Boolean(formTemplate?.is_source_controlled);

  const loadFields = async (templateId: number) => {
    setLoading(true);
    try {
      const response = await apiService.getTemplateFields(templateId);
      setItems(response.data || []);
      setError(null);
    } catch (err) {
      setError(getErrorMessage(err, 'Unable to load template fields from the backend.'));
      setItems([]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    let mounted = true;
    const fetchTemplates = async () => {
      if (!mounted) return;
      await loadTemplates();
    };
    fetchTemplates();
    return () => { mounted = false; };
  }, []);

  useEffect(() => {
    if (selectedTemplateId === '') {
      setItems([]);
      return;
    }
    loadFields(selectedTemplateId);
  }, [selectedTemplateId]);

  // Narrowing ~400 templates to the one being edited. Every rule lives in
  // utils/templateFilters.ts and reads structured metadata the server supplies - section,
  // equipment, technology and applicability - never the shape of a template's name, because
  // production codes include "1", "7" and "M35-AUX-COMMON".
  const [templateFilters, setTemplateFilters] = useState<TemplateFilters>(EMPTY_TEMPLATE_FILTERS);

  const filterOptions = useMemo(() => templateFilterOptions(templates), [templates]);

  const visibleTemplates = useMemo(
    () => filterTemplates(templates, templateFilters),
    [templates, templateFilters]
  );

  const templateOptions = useMemo(
    () => visibleTemplates.map((template) => ({
      id: template.id,
      label: template.display_name || template.template_name || template.template_code || `Template ${template.id}`,
      // Lifecycle first, so a Draft is never mistaken for the live template of the same name.
      hint: [lifecycleSuffix(template), template.template_code, template.section_name, template.equipment_name].filter(Boolean).join(' · ')
    })),
    [visibleTemplates]
  );
  // Matches the Status filter is hiding - said out loud instead of silently showing fewer templates.
  const hiddenCount = useMemo(() => hiddenByStatus(templates, templateFilters), [templates, templateFilters]);

  // The selected template must always be one the filters actually show, or the field editor
  // below would be editing something the list no longer offers.
  useEffect(() => {
    if (selectedTemplateId === '') return;
    if (!visibleTemplates.some((template) => template.id === selectedTemplateId)) {
      setSelectedTemplateId(visibleTemplates[0]?.id ?? '');
      setPage(0);
    }
  }, [visibleTemplates, selectedTemplateId]);

  const updateTemplateFilter = <K extends keyof TemplateFilters>(key: K, value: TemplateFilters[K]) => {
    setTemplateFilters((current) => ({ ...current, [key]: value }));
    setPage(0);
  };

  const filteredItems = useMemo(() => {
    const term = search.trim().toLowerCase();
    if (!term) return items;

    return items.filter((item) => {
      const haystack = [
        item.display_order?.toString(),
        item.field_label,
        item.field_key,
        item.field_type,
        item.unit,
        item.default_value,
        item.options,
        item.help_text,
        item.required ? 'required' : 'optional',
        item.is_active ? 'active' : 'inactive',
        item.standard_value,
        item.authority_reference,
        item.page_number != null ? `page ${item.page_number}` : undefined
      ]
        .filter(Boolean)
        .join(' ')
        .toLowerCase();

      return haystack.includes(term);
    });
  }, [items, search]);

  const pagedItems = useMemo(() => {
    const startIndex = page * rowsPerPage;
    return filteredItems.slice(startIndex, startIndex + rowsPerPage);
  }, [filteredItems, page, rowsPerPage]);

  const stats = useMemo(
    () => ({
      total: items.length,
      required: items.filter((item) => item.required).length,
      optional: items.filter((item) => !item.required).length
    }),
    [items]
  );

  const closeDialog = () => {
    // Unsaved changes are not silently discarded.
    if (dialogOpen && JSON.stringify({ formValues, optionItems }) !== initialForm.current
        && !window.confirm('Discard the unsaved changes to this field?')) {
      return;
    }
    resetDialog();
  };

  const resetDialog = () => {
    setDialogOpen(false);
    setRevision(null);
    setSelectedField(null);
    setFormValues((current) => ({
      ...emptyFormValues,
      template_id: selectedTemplateId || ''
    }));
    setFormError(null);
  };

  /**
   * Open the create form, optionally anchored to a neighbouring checkpoint.
   *
   * With an anchor the Admin never types a position: the backend inserts the new checkpoint there
   * and renumbers the rest of the template itself, so "add before checkpoint 7" in a 300-row
   * template moves 7..300 down without a single manual edit.
   */
  const openCreateDialog = (anchor?: { field: TemplateFieldItem; placement: 'before' | 'after' }) => {
    setSelectedField(null);
    setInsertAnchor(anchor ?? null);
    setFormValues({
      ...emptyFormValues,
      template_id: selectedTemplateId || '',
      // Only meaningful without an anchor; shown read-only in the form when an anchor is set.
      display_order: anchor ? (anchor.field.display_order ?? 1) : emptyFormValues.display_order
    });
    setOptionItems(['', '']);
    initialForm.current = JSON.stringify({
      formValues: { ...emptyFormValues, template_id: selectedTemplateId || '',
        display_order: anchor ? (anchor.field.display_order ?? 1) : emptyFormValues.display_order },
      optionItems: ['', ''],
    });
    setFormError(null);
    setDialogOpen(true);
  };

  const openCreateAtEdge = (placement: 'top' | 'bottom') => {
    const target = placement === 'top' ? orderedItems[0] : orderedItems[orderedItems.length - 1];
    if (!target) {
      openCreateDialog();
      return;
    }
    openCreateDialog({ field: target, placement: placement === 'top' ? 'before' : 'after' });
  };

  const openEditDialog = (field: TemplateFieldItem) => {
    setSelectedField(field);
    const nextValues: TemplateFieldFormValues = {
      template_id: (field.template_id ?? selectedTemplateId) || '',
      display_order: field.display_order ?? 1,
      field_label: field.field_label ?? '',
      field_key: field.field_key ?? '',
      field_type: field.field_type ?? 'text',
      required: field.required ?? true,
      unit: field.unit ?? '',
      default_value: field.default_value ?? '',
      options: field.options ?? '',
      help_text: field.help_text ?? '',
      is_active: field.is_active ?? true,
      min_value: field.min_value != null ? String(field.min_value) : '',
      max_value: field.max_value != null ? String(field.max_value) : '',
      decimal_precision: field.decimal_precision != null ? String(field.decimal_precision) : '',
      standard_value: field.standard_value ?? '',
      authority_reference: field.authority_reference ?? '',
      parent_field_id: field.parent_field_id ?? '',
      page_number: field.page_number ?? 1,
      schedule_label: field.runtime_schedule_label ?? '',
      min_inclusive: field.min_inclusive !== false,
      max_inclusive: field.max_inclusive !== false,
      validation_message: field.validation_message ?? '',
      loco_models: (field.loco_models ?? []).join(', ')
    };
    setFormValues(nextValues);
    const existing = splitOptions(field.options);
    setOptionItems(existing.length ? existing : ['', '']);
    initialForm.current = JSON.stringify({ formValues: nextValues, optionItems: existing.length ? existing : ['', ''] });
    setFormError(null);
    setDialogOpen(true);
  };

  // Structured refusals ({ code, message }) such as EMPTY_MINOR_REQUIREMENT or
  // FIELD_TYPE_CHANGE_BLOCKED are shown by their message; the shared extractor always returns a string.
  const getErrorMessage = (error: unknown, fallback: string) => sharedGetErrorMessage(error, fallback);

  const updateOption = (index: number, value: string) =>
    setOptionItems((current) => current.map((option, i) => (i === index ? value : option)));
  const removeOption = (index: number) => setOptionItems((current) => current.filter((_, i) => i !== index));
  const moveOption = (index: number, delta: number) =>
    setOptionItems((current) => {
      const target = index + delta;
      if (target < 0 || target >= current.length) return current;
      const next = [...current];
      [next[index], next[target]] = [next[target], next[index]];
      return next;
    });

  /**
   * Move a checkpoint by INTENT, never by editing numbers.
   *
   * The backend owns display_order: it renumbers the whole template in one transaction and returns
   * the final order, so inserting or moving a row in a 300-row template never means renumbering the
   * rows after it by hand. `items` is refreshed from the response, so the position shown is always
   * the position stored.
   */
  const handleMove = async (
    field: TemplateFieldItem,
    position: { before_field_id?: number; after_field_id?: number; to_top?: boolean; to_bottom?: boolean },
    label: string,
  ) => {
    if (!field.id) return;
    setMovingId(field.id);
    try {
      await apiService.moveTemplateField(field.id, position);
      setSnackbar({ open: true, message: `Moved "${field.field_label}" ${label}.`, severity: 'success' });
      if (selectedTemplateId !== '') await loadFields(selectedTemplateId);
    } catch (error) {
      setSnackbar({ open: true, message: getErrorMessage(error, 'Unable to move this checkpoint.'), severity: 'error' });
    } finally {
      setMovingId(null);
    }
  };

  const orderedItems = [...items].sort((a, b) => (a.display_order ?? 0) - (b.display_order ?? 0));
  const neighbourOf = (field: TemplateFieldItem, offset: number) => {
    const index = orderedItems.findIndex((candidate) => candidate.id === field.id);
    return index < 0 ? undefined : orderedItems[index + offset];
  };

  const handleToggleActive = async (field: TemplateFieldItem) => {
    if (!field.id) return;
    setTogglingId(field.id);
    try {
      await apiService.updateTemplateField(field.id, { is_active: !field.is_active });
      setSnackbar({
        open: true,
        message: field.is_active ? 'Field deactivated - it no longer renders on new checksheets.' : 'Field reactivated.',
        severity: 'success'
      });
      if (selectedTemplateId !== '') await loadFields(selectedTemplateId);
    } catch (error) {
      setSnackbar({ open: true, message: getErrorMessage(error, 'Unable to change the field status.'), severity: 'error' });
    } finally {
      setTogglingId(null);
    }
  };

  const validateDisplayOrder = async (templateId: number, displayOrder: number, ignoreId?: number) => {
    const fields = templateId === selectedTemplateId ? items : (await apiService.getTemplateFields(templateId)).data || [];
    return fields.some((field) => field.display_order === displayOrder && field.id !== ignoreId);
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();

    const templateId = Number(formValues.template_id);
    if (!templateId) {
      setFormError('Template selection is required.');
      return;
    }
    // Only when the Admin is actually choosing a number: with an anchor the backend owns the order.
    if (!(insertAnchor && !selectedField) && !(formValues.display_order > 0)) {
      setFormError('Display order must be a positive number.');
      return;
    }
    if (!formValues.field_label.trim()) {
      setFormError('Field label is required.');
      return;
    }
    if (!formValues.field_key.trim()) {
      setFormError('Field key is required.');
      return;
    }
    if (!formValues.field_type.trim()) {
      setFormError('Field type is required.');
      return;
    }
    const isOptionType = OPTION_TYPES.includes(formValues.field_type);
    const cleanedOptions = optionItems.map((option) => option.trim()).filter(Boolean);
    if (isOptionType) {
      if (cleanedOptions.length < 2) {
        setFormError('A select or radio field needs at least two options.');
        return;
      }
      if (new Set(cleanedOptions).size !== cleanedOptions.length) {
        setFormError('Options must be distinct.');
        return;
      }
      if (cleanedOptions.some((option) => option.includes(','))) {
        setFormError('An option cannot contain a comma.');
        return;
      }
    }
    const clientProblem = installedClientProblem({
      required: formValues.required,
      loco_models: formValues.loco_models.trim() ? canonicalLocoModels(formValues.loco_models) : null,
    });
    const scopeUnchanged = Boolean(selectedField)
      && Boolean(selectedField?.required) === formValues.required
      && (selectedField?.loco_models ?? []).join(',') === canonicalLocoModels(formValues.loco_models).join(',');
    if (clientProblem && !scopeUnchanged) {
      setFormError(clientProblem);
      return;
    }
    if (formIsMinor && !selectedField && !formValues.schedule_label) {
      setFormError('Choose the Minor schedule this checkpoint applies to.');
      return;
    }
    const bounds = boundsProblem({
      field_type: formValues.field_type,
      min_value: formValues.min_value.trim() ? Number(formValues.min_value) : null,
      max_value: formValues.max_value.trim() ? Number(formValues.max_value) : null,
      min_inclusive: formValues.min_inclusive,
      max_inclusive: formValues.max_inclusive,
      decimal_precision: formValues.decimal_precision.trim() ? Number(formValues.decimal_precision) : null,
    });
    if (bounds && BOUND_TYPES.includes(formValues.field_type)) {
      setFormError(bounds);
      return;
    }
    if (formValues.field_type === 'numeric_range') {
      const min = formValues.min_value.trim() ? Number(formValues.min_value) : null;
      const max = formValues.max_value.trim() ? Number(formValues.max_value) : null;
      if (formValues.min_value.trim() && Number.isNaN(min)) {
        setFormError('Minimum value must be a valid number.');
        return;
      }
      if (formValues.max_value.trim() && Number.isNaN(max)) {
        setFormError('Maximum value must be a valid number.');
        return;
      }
      if (min != null && max != null && min > max) {
        setFormError('Minimum value cannot be greater than maximum value.');
        return;
      }
    }

    setSubmitting(true);
    setFormError(null);

    try {
      // Skipped when the position comes from an anchor: the backend assigns every display_order
      // itself in that case, so there is no number for the Admin to collide with.
      const hasDuplicate = insertAnchor && !selectedField
        ? false
        : await validateDisplayOrder(templateId, formValues.display_order, selectedField?.id);
      if (hasDuplicate) {
        setFormError('Display order already exists for this template.');
        setSubmitting(false);
        return;
      }

      const payload: TemplateFieldCreatePayload | TemplateFieldUpdatePayload = {
        template_id: templateId,
        // With an anchor the position is the anchor, not a number: the backend inserts there and
        // renumbers the template itself, so display_order is not sent at all.
        display_order: insertAnchor && !selectedField ? undefined : Number(formValues.display_order),
        insert_before_field_id: insertAnchor?.placement === 'before' && !selectedField
          ? insertAnchor.field.id : undefined,
        insert_after_field_id: insertAnchor?.placement === 'after' && !selectedField
          ? insertAnchor.field.id : undefined,
        field_label: formValues.field_label.trim(),
        field_key: formValues.field_key.trim(),
        field_type: formValues.field_type,
        required: formValues.required,
        // On edit an empty string clears the value; on create it is simply omitted.
        unit: formValues.unit.trim() || (selectedField ? '' : undefined),
        default_value: formValues.default_value.trim() || (selectedField ? '' : undefined),
        options: isOptionType ? cleanedOptions.join(', ') : undefined,
        help_text: formValues.help_text.trim() || (selectedField ? '' : undefined),
        min_value: formValues.min_value.trim() ? Number(formValues.min_value) : undefined,
        max_value: formValues.max_value.trim() ? Number(formValues.max_value) : undefined,
        decimal_precision: formValues.decimal_precision.trim() ? Number(formValues.decimal_precision) : undefined,
        standard_value: formValues.standard_value.trim() || (selectedField ? '' : undefined),
        authority_reference: formValues.authority_reference.trim() || (selectedField ? '' : undefined),
        parent_field_id: formValues.parent_field_id ? Number(formValues.parent_field_id) : undefined,
        page_number: Number(formValues.page_number) || 1,
        // Minor only: required on create; on edit sent only when the runtime schedule changed.
        schedule_label: formIsMinor && formValues.schedule_label
          && formValues.schedule_label !== (selectedField?.runtime_schedule_label ?? '')
          ? formValues.schedule_label
          : undefined,
        validation_message: formValues.validation_message.trim() || (selectedField ? '' : undefined),
        loco_models: formValues.loco_models.trim()
          ? canonicalLocoModels(formValues.loco_models)
          : (selectedField?.loco_models?.length ? null : undefined)
      };

      let targetTemplateId = templateId;
      if (selectedField) {
        const updatePayload: TemplateFieldUpdatePayload = { ...payload, is_active: formValues.is_active };
        // An answered field keeps its meaning: a format/meaning change is saved as a revision, and
        // the Admin confirms that first (the backend would refuse it in place anyway).
        const changed = meaningChanges(selectedField, updatePayload);
        if (changed.length) {
          setRevision({ changed, payload: updatePayload });
          setSubmitting(false);
          return;
        }
        try {
          await apiService.updateTemplateField(selectedField.id as number, updatePayload);
        } catch (error) {
          if (isRevisionRequired(error)) {
            const detail = apiErrorDetail(error);
            setRevision({ changed: (detail?.changed as string[] | undefined) ?? [], payload: updatePayload });
            setSubmitting(false);
            return;
          }
          throw error;
        }
        setSnackbar({ open: true, message: 'Field updated successfully.', severity: 'success' });
      } else {
        const response = await apiService.createTemplateField(payload as TemplateFieldCreatePayload);
        if (!formValues.is_active) {
          await apiService.updateTemplateField(response.data.id as number, { is_active: false });
        }
        setSnackbar({ open: true, message: 'Field created successfully.', severity: 'success' });
      }

      resetDialog();
      setSelectedTemplateId(targetTemplateId);
      await loadFields(targetTemplateId);
    } catch (error) {
      setFormError(getErrorMessage(error, 'Unable to save field.'));
    } finally {
      setSubmitting(false);
    }
  };

  const confirmRevision = async () => {
    if (!selectedField?.id || !revision) return;
    setSubmitting(true);
    try {
      const { template_id: _template, display_order: _order, field_key: _key, insert_before_field_id: _before,
        insert_after_field_id: _after, ...changes } = revision.payload as TemplateFieldUpdatePayload & {
          insert_before_field_id?: number; insert_after_field_id?: number };
      const created = await apiService.reviseTemplateField(selectedField.id, {
        ...changes,
        ...(revision.openCount ? { acknowledge_open_checksheets: true } : {})
      });
      setSnackbar({
        open: true,
        message: `Saved as a new revision. The previous definition is archived with its ${selectedField.has_checksheet_values ? 'saved answers' : 'history'}.`,
        severity: 'success'
      });
      setRevision(null);
      resetDialog();
      await loadFields(created.data.template_id ?? (selectedTemplateId as number));
    } catch (error) {
      const detail = apiErrorDetail(error);
      if (detail?.code === 'OPEN_CHECKSHEETS_AFFECTED') {
        // Second confirmation: open work would see the revised checkpoint immediately.
        setRevision({ ...revision, openCount: Number(detail.open_checksheet_count) || 1 });
        return;
      }
      setFormError(getErrorMessage(error, 'Unable to save the revision.'));
      setRevision(null);
    } finally {
      setSubmitting(false);
    }
  };

  const changeOption = async (option: string, restore: boolean) => {
    if (!selectedField?.id) return;
    try {
      const response = restore
        ? await apiService.restoreFieldOption(selectedField.id, option)
        : await apiService.retireFieldOption(selectedField.id, option);
      setSelectedField(response.data);
      const active = splitOptions(response.data.options);
      setOptionItems(active);
      setFormValues((current) => ({ ...current, options: response.data.options ?? '' }));
      initialForm.current = JSON.stringify({ formValues: { ...formValues, options: response.data.options ?? '' }, optionItems: active });
      setSnackbar({ open: true, message: restore ? `"${option}" is offered again.` : `"${option}" is no longer offered. Saved answers keep it.`, severity: 'success' });
      if (selectedTemplateId !== '') await loadFields(selectedTemplateId);
    } catch (error) {
      setFormError(getErrorMessage(error, 'Unable to change the option.'));
    }
  };

  const confirmClone = async () => {
    if (!cloneSource?.id || !cloneKey.trim()) return;
    try {
      await apiService.cloneTemplateField(cloneSource.id, { field_key: cloneKey.trim() });
      setSnackbar({ open: true, message: 'Checkpoint cloned below the original.', severity: 'success' });
      setCloneSource(null);
      if (selectedTemplateId !== '') await loadFields(selectedTemplateId);
    } catch (error) {
      setSnackbar({ open: true, message: getErrorMessage(error, 'Unable to clone this checkpoint.'), severity: 'error' });
    }
  };

  const openHistory = async (field: TemplateFieldItem) => {
    if (!field.id) return;
    try {
      const response = await apiService.getTemplateFieldHistory(field.id);
      setHistory({ field, rows: response.data });
    } catch (error) {
      setSnackbar({ open: true, message: getErrorMessage(error, 'Unable to load this field\'s history.'), severity: 'error' });
    }
  };

  // A field with saved values, or a source-generated row with printed provenance, is archived (kept
  // for history, hidden from new checksheets); only an unused ordinary or manually added field is removed.
  const deleteArchives = Boolean(
    selectedField && (selectedField.has_checksheet_values
      || (selectedField.is_source_controlled && !selectedField.is_manually_added))
  );

  const handleDelete = async () => {
    if (!selectedField?.id) return;

    try {
      // The backend archives (rather than hard-deletes) a field still referenced by historical
      // checksheet_value rows, and returns a user-friendly message explaining that outcome instead
      // of a raw ForeignKeyViolation - surface it as-is rather than assuming "deleted" every time.
      const response = await apiService.deleteTemplateField(selectedField.id);
      setSnackbar({
        open: true,
        message: response.data?.message ?? 'Field deleted successfully.',
        severity: 'success'
      });
      setDeleteDialogOpen(false);
      setSelectedField(null);
      if (selectedTemplateId !== '') {
        await loadFields(selectedTemplateId);
      }
    } catch (error) {
      setSnackbar({ open: true, message: getErrorMessage(error, 'Unable to delete field.'), severity: 'error' });
    }
  };

  return (
    <Box>
      <Stack spacing={2.5}>
        <Paper sx={{ p: 3, borderRadius: 3 }}>
          <Typography variant="h4" fontWeight={700} mb={1}>Template Fields</Typography>
          <Typography variant="body1" color="text.secondary">Manage template field definitions with backend CRUD, filtering, and field-level metadata.</Typography>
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
              { label: 'Total Fields', value: stats.total, color: 'primary' as const },
              { label: 'Required Fields', value: stats.required, color: 'success' as const },
              { label: 'Optional Fields', value: stats.optional, color: 'warning' as const }
            ].map((card) => (
              <Paper key={card.label} sx={{ flex: 1, p: 2.5, borderRadius: 3 }}>
                <Typography variant="overline" color="text.secondary">{card.label}</Typography>
                <Typography variant="h4" fontWeight={700}>{card.value}</Typography>
              </Paper>
            ))
          )}
        </Stack>

        {/* Find the template first. Without this an Admin had to pick one checksheet out of
            every template in the system from a single dropdown before any field editing could
            begin. Every control reads server-supplied metadata; none infers from a name. */}
        <Paper sx={{ p: 3, borderRadius: 3 }}>
          <Stack spacing={2}>
            <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2} flexWrap="wrap" useFlexGap>
              <FormControl sx={{ minWidth: 190 }} size="small">
                <InputLabel id="family-filter-label">Schedule</InputLabel>
                <Select
                  labelId="family-filter-label"
                  value={templateFilters.family}
                  label="Schedule"
                  onChange={(event: SelectChangeEvent<string>) =>
                    updateTemplateFilter('family', event.target.value as TemplateFilters['family'])}
                >
                  <MenuItem value="ALL">All schedules</MenuItem>
                  <MenuItem value="MINOR">Minor Schedule</MenuItem>
                  <MenuItem value="MAJOR">Major Schedule</MenuItem>
                  <MenuItem value="TEST_BEFORE_AFTER">Test Before / Test After</MenuItem>
                </Select>
              </FormControl>

              <FormControl sx={{ minWidth: 190 }} size="small">
                <InputLabel id="section-filter-label">Section</InputLabel>
                <Select
                  labelId="section-filter-label"
                  value={templateFilters.sectionId}
                  label="Section"
                  onChange={(event: SelectChangeEvent<string>) =>
                    updateTemplateFilter('sectionId', event.target.value)}
                >
                  <MenuItem value="">All sections</MenuItem>
                  {filterOptions.sections.map((option) => (
                    <MenuItem key={option.value} value={option.value}>{option.label}</MenuItem>
                  ))}
                </Select>
              </FormControl>

              <FormControl sx={{ minWidth: 220 }} size="small">
                <InputLabel id="equipment-filter-label">Equipment</InputLabel>
                <Select
                  labelId="equipment-filter-label"
                  value={templateFilters.equipmentId}
                  label="Equipment"
                  onChange={(event: SelectChangeEvent<string>) =>
                    updateTemplateFilter('equipmentId', event.target.value)}
                >
                  <MenuItem value="">All equipment</MenuItem>
                  {filterOptions.equipment.map((option) => (
                    <MenuItem key={option.value} value={option.value}>{option.label}</MenuItem>
                  ))}
                </Select>
              </FormControl>

              {filterOptions.technologies.length > 1 && (
                <FormControl sx={{ minWidth: 160 }} size="small">
                  <InputLabel id="technology-filter-label">Technology</InputLabel>
                  <Select
                    labelId="technology-filter-label"
                    value={templateFilters.technology}
                    label="Technology"
                    onChange={(event: SelectChangeEvent<string>) =>
                      updateTemplateFilter('technology', event.target.value)}
                  >
                    <MenuItem value="">All technologies</MenuItem>
                    {filterOptions.technologies.map((option) => (
                      <MenuItem key={option.value} value={option.value}>{option.label}</MenuItem>
                    ))}
                  </Select>
                </FormControl>
              )}

              <FormControl sx={{ minWidth: 150 }} size="small">
                <InputLabel id="status-filter-label">Status</InputLabel>
                <Select
                  labelId="status-filter-label"
                  value={templateFilters.status}
                  label="Status"
                  onChange={(event: SelectChangeEvent<string>) =>
                    updateTemplateFilter('status', event.target.value as TemplateFilters['status'])}
                >
                  {STATUS_FILTER_OPTIONS.map((option) => (
                    <MenuItem key={option.value} value={option.value}>{option.label}</MenuItem>
                  ))}
                </Select>
              </FormControl>

              <TextField
                size="small"
                value={templateFilters.search}
                onChange={(event) => updateTemplateFilter('search', event.target.value)}
                placeholder="Search templates by name, code or equipment"
                InputProps={{ startAdornment: <Search sx={{ mr: 1, color: 'text.secondary' }} /> }}
                sx={{ minWidth: 300, flexGrow: 1 }}
              />

              {hasActiveTemplateFilters(templateFilters) && (
                <Button onClick={() => { setTemplateFilters(EMPTY_TEMPLATE_FILTERS); setPage(0); }}>
                  Clear filters
                </Button>
              )}
            </Stack>

            <Typography variant="caption" color="text.secondary">
              {visibleTemplates.length} of {templates.length} templates
              {hiddenCount > 0 ? ` · ${hiddenCount} more match with Status "All"` : ''}
            </Typography>
          </Stack>
        </Paper>

        <Paper sx={{ p: 3, borderRadius: 3 }}>
          <Stack direction={{ xs: 'column', md: 'row' }} spacing={2} alignItems={{ xs: 'stretch', md: 'center' }} justifyContent="space-between">
            <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2} sx={{ width: '100%' }}>
              <FormControl sx={{ minWidth: 260 }}>
                <InputLabel id="template-filter-label">Template</InputLabel>
                <Select
                  labelId="template-filter-label"
                  value={selectedTemplateId.toString()}
                  label="Template"
                  onChange={(event: SelectChangeEvent<string>) => {
                    const value = Number(event.target.value);
                    setSelectedTemplateId(Number.isNaN(value) ? '' : value);
                    setPage(0);
                  }}
                >
                  {templateOptions.length === 0 && (
                    <MenuItem value="" disabled>
                      {hiddenCount > 0
                        ? `No template matches - ${hiddenCount} hidden by the Status filter (choose "All")`
                        : 'No template matches these filters'}
                    </MenuItem>
                  )}
                  {templateOptions.map((template) => (
                    <MenuItem key={template.id} value={template.id}>
                      {template.label}
                      {template.hint && (
                        <Typography component="span" variant="caption" color="text.secondary" sx={{ ml: 1 }}>
                          {template.hint}
                        </Typography>
                      )}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
              <TextField
                value={search}
                onChange={(event) => { setSearch(event.target.value); setPage(0); }}
                placeholder="Search fields"
                InputProps={{ startAdornment: <Search sx={{ mr: 1, color: 'text.secondary' }} /> }}
                sx={{ width: '100%' }}
              />
            </Stack>
            <Button variant="outlined" startIcon={<VerticalAlignTop />} disabled={orderedItems.length === 0}
              onClick={() => openCreateAtEdge('top')}>
              Add to Top
            </Button>
            <Button variant="outlined" startIcon={<VerticalAlignBottom />} disabled={orderedItems.length === 0}
              onClick={() => openCreateAtEdge('bottom')}>
              Add to Bottom
            </Button>
            <Button variant="contained" startIcon={<Add />} onClick={() => openCreateDialog()} disabled={templates.length === 0}>
              {isSourceGenerated ? 'Add Checkpoint' : 'Add Field'}
            </Button>
          </Stack>
        </Paper>

        {isSourceGenerated ? (
          <Alert severity="info">
            This template was generated from an approved source definition. Changes made here affect the
            live template only and do not update the source file or historical migration.
          </Alert>
        ) : null}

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
              <Typography variant="h6" fontWeight={700} mb={1}>No fields found</Typography>
              <Typography variant="body2" color="text.secondary" mb={2}>Select a template or adjust your search to view fields.</Typography>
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
                      <TableCell>Page</TableCell>
                      <TableCell>Display Order</TableCell>
                      <TableCell>Field Label</TableCell>
                      <TableCell>Field Key</TableCell>
                      <TableCell>Field Type</TableCell>
                      {isSourceGenerated ? <TableCell>Schedule</TableCell> : null}
                      <TableCell>Required</TableCell>
                      <TableCell>Unit</TableCell>
                      <TableCell>Default Value</TableCell>
                      <TableCell>Active</TableCell>
                      <TableCell align="right">Actions</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {pagedItems.map((item) => (
                      <TableRow key={item.id ?? item.field_key} hover>
                        <TableCell>{item.page_number ?? 1}</TableCell>
                        <TableCell>
                          {/* Buttons as well as the number, deliberately: the raw order stays
                              visible for diagnostics but is never the editing mechanism, and
                              keyboard users get the same moves a drag would give. */}
                          <Stack direction="row" spacing={0} alignItems="center">
                            <Tooltip title="Move up">
                              <span>
                                <IconButton size="small" disabled={movingId === item.id || !neighbourOf(item, -1)}
                                  onClick={() => {
                                    const previous = neighbourOf(item, -1);
                                    if (previous?.id) handleMove(item, { before_field_id: previous.id }, 'up');
                                  }}>
                                  <ArrowUpward fontSize="inherit" />
                                </IconButton>
                              </span>
                            </Tooltip>
                            <Tooltip title="Move down">
                              <span>
                                <IconButton size="small" disabled={movingId === item.id || !neighbourOf(item, 1)}
                                  onClick={() => {
                                    const next = neighbourOf(item, 1);
                                    if (next?.id) handleMove(item, { after_field_id: next.id }, 'down');
                                  }}>
                                  <ArrowDownward fontSize="inherit" />
                                </IconButton>
                              </span>
                            </Tooltip>
                            <Tooltip title="Move to top">
                              <span>
                                <IconButton size="small" disabled={movingId === item.id || !neighbourOf(item, -1)}
                                  onClick={() => handleMove(item, { to_top: true }, 'to the top')}>
                                  <VerticalAlignTop fontSize="inherit" />
                                </IconButton>
                              </span>
                            </Tooltip>
                            <Tooltip title="Move to bottom">
                              <span>
                                <IconButton size="small" disabled={movingId === item.id || !neighbourOf(item, 1)}
                                  onClick={() => handleMove(item, { to_bottom: true }, 'to the bottom')}>
                                  <VerticalAlignBottom fontSize="inherit" />
                                </IconButton>
                              </span>
                            </Tooltip>
                            <Box component="span" sx={{ ml: 0.5, color: 'text.secondary', fontVariantNumeric: 'tabular-nums' }}>
                              {item.display_order}
                            </Box>
                          </Stack>
                        </TableCell>
                        <TableCell>
                          {item.field_label}
                          {/* Per-field locomotive-model scope (backend migration 060). Shown on
                              every template, not only source-generated ones: an admin looking at
                              the list would otherwise have no way to tell why a printed row does
                              not appear on some locomotives. No scope = applies to all. */}
                          {/* Per-field model rule (backend migration 064): the row is shown to every
                              model, but these ones must answer it properly instead of "N/A". */}
                          {Array.isArray(item.required_for_loco_models) && item.required_for_loco_models.length > 0 ? (
                            <Stack direction="row" spacing={0.5} mt={0.5} flexWrap="wrap" useFlexGap>
                              <Tooltip title="This row is shown to every eligible model. For these models it genuinely applies, so 'N/A' is refused at submit.">
                                <Chip size="small" variant="outlined" color="warning"
                                  label={`N/A not allowed: ${item.required_for_loco_models.join(', ')}`} />
                              </Tooltip>
                            </Stack>
                          ) : null}
                          {Array.isArray(item.loco_models) && item.loco_models.length > 0 ? (
                            <Stack direction="row" spacing={0.5} mt={0.5} flexWrap="wrap" useFlexGap>
                              <Tooltip title="This row is printed only for these locomotive models and is not shown, required or accepted for any other model.">
                                <Chip size="small" variant="outlined" color="secondary"
                                  label={`Models: ${item.loco_models.join(', ')}`} />
                              </Tooltip>
                            </Stack>
                          ) : null}
                          {isSourceGenerated ? (
                            <Stack direction="row" spacing={0.5} mt={0.5} flexWrap="wrap" useFlexGap>
                              {item.is_manually_added ? (
                                <Chip size="small" color="warning" variant="outlined" label="Manually added" />
                              ) : item.source_serial_no || item.source_schedule_label ? (
                                <Chip size="small" variant="outlined" color="info"
                                  label={`Source: Sr. ${item.source_serial_no ?? '—'} · Sch. ${item.source_schedule_label ?? '—'}`} />
                              ) : item.is_source_controlled ? (
                                <Chip size="small" variant="outlined" color="info" label="Source-generated" />
                              ) : null}
                            </Stack>
                          ) : null}
                        </TableCell>
                        <TableCell>{item.field_key}</TableCell>
                        <TableCell>{item.field_type}</TableCell>
                        {isSourceGenerated ? (
                          <TableCell>
                            {item.field_type === 'group' ? 'Heading · ' : ''}
                            {item.runtime_schedule_label ?? (item.instance_metadata ? 'All (metadata)' : '—')}
                          </TableCell>
                        ) : null}
                        <TableCell>{item.required ? 'Yes' : 'No'}</TableCell>
                        <TableCell>{item.unit || '—'}</TableCell>
                        <TableCell>{item.default_value || '—'}</TableCell>
                        <TableCell>
                          <Tooltip title={item.is_active ? 'Deactivate (stops rendering on new checksheets; history kept)' : 'Reactivate'}>
                            <FormControlLabel
                              control={
                                <Switch
                                  size="small"
                                  checked={Boolean(item.is_active)}
                                  disabled={togglingId === item.id}
                                  onChange={() => handleToggleActive(item)}
                                />
                              }
                              label={item.is_active ? 'Active' : 'Inactive'}
                            />
                          </Tooltip>
                        </TableCell>
                        <TableCell align="right">
                          <Stack direction="row" spacing={1} justifyContent="flex-end">
                            {/* Anchored insert: the Admin picks a neighbour, never a number. The
                                backend inserts there and renumbers the rest of the template. */}
                            <Tooltip title="Add a new checkpoint immediately BEFORE this one">
                              <IconButton size="small" aria-label="Add checkpoint before this one"
                                onClick={() => openCreateDialog({ field: item, placement: 'before' })}>
                                <PlaylistAdd fontSize="small" sx={{ transform: 'scaleY(-1)' }} />
                              </IconButton>
                            </Tooltip>
                            <Tooltip title="Add a new checkpoint immediately AFTER this one">
                              <IconButton size="small" aria-label="Add checkpoint after this one"
                                onClick={() => openCreateDialog({ field: item, placement: 'after' })}>
                                <PlaylistAdd fontSize="small" />
                              </IconButton>
                            </Tooltip>
                            <IconButton size="small" onClick={() => openEditDialog(item)} aria-label="Edit field">
                              <Edit fontSize="small" />
                            </IconButton>
                            <Tooltip title="Clone this checkpoint (definition only, never answers)">
                              <IconButton size="small" aria-label="Clone field"
                                onClick={() => { setCloneSource(item); setCloneKey(`${item.field_key ?? 'field'}_copy`); }}>
                                <ContentCopy fontSize="small" />
                              </IconButton>
                            </Tooltip>
                            {item.revision_of_field_id || item.has_checksheet_values ? (
                              <Tooltip title="Revisions and saved-answer counts">
                                <IconButton size="small" aria-label="Field history" onClick={() => void openHistory(item)}>
                                  <History fontSize="small" />
                                </IconButton>
                              </Tooltip>
                            ) : null}
                            <IconButton size="small" color="error" onClick={() => { setSelectedField(item); setDeleteDialogOpen(true); }} aria-label="Delete or archive field">
                              <Delete fontSize="small" />
                            </IconButton>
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

      <Dialog open={dialogOpen} onClose={closeDialog} maxWidth="sm" fullWidth>
        <DialogTitle>
          {selectedField ? 'Edit Field' : 'Add Field'}
          {insertAnchor && !selectedField ? (
            <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
              Inserting {insertAnchor.placement} &ldquo;{insertAnchor.field.field_label}&rdquo; (position{' '}
              {insertAnchor.field.display_order}). The position is set for you - the other checkpoints
              move down automatically.
            </Typography>
          ) : null}
        </DialogTitle>
        <DialogContent>
          <Box component="form" id="template-field-form" onSubmit={handleSubmit} sx={{ mt: 1 }}>
            <Stack spacing={2.2}>
              {formError ? <Alert severity="error">{formError}</Alert> : null}
              {selectedField && selectedField.is_source_controlled ? (
                <Alert severity="info">
                  {selectedField.is_manually_added
                    ? 'Manually added checkpoint - it has no printed source row.'
                    : `Source reference (unchanged by edits): Sr. ${selectedField.source_serial_no ?? '—'} · printed Sch. ${selectedField.source_schedule_label ?? '—'}${selectedField.source_page ? ` · page ${selectedField.source_page}` : ''}.`}
                  {' '}Changes affect the live template only and do not update the source file or historical migration.
                </Alert>
              ) : null}
              <FormControl fullWidth required>
                <InputLabel id="field-template-label">Template</InputLabel>
                <Select
                  labelId="field-template-label"
                  disabled={Boolean(selectedField)}
                  value={formValues.template_id.toString()}
                  label="Template"
                  onChange={(event: SelectChangeEvent<string>) => {
                    const value = Number(event.target.value);
                    setFormValues((current) => ({ ...current, template_id: Number.isNaN(value) ? '' : value }));
                  }}
                >
                  {templateOptions.map((template) => (
                    <MenuItem key={template.id} value={template.id}>{template.label}</MenuItem>
                  ))}
                </Select>
              </FormControl>
              <TextField
                label="Display Order"
                type="number"
                value={formValues.display_order}
                onChange={(event) => setFormValues((current) => ({ ...current, display_order: Number(event.target.value) }))}
                required={!(insertAnchor && !selectedField)}
                disabled={Boolean(insertAnchor) && !selectedField}
                helperText={insertAnchor && !selectedField
                  ? 'Set by the position you chose; the backend renumbers the template.'
                  : undefined}
                fullWidth
              />
              <TextField
                label="Page Number"
                type="number"
                value={formValues.page_number}
                onChange={(event) => setFormValues((current) => ({ ...current, page_number: Number(event.target.value) }))}
                helperText="Which page of the template this field appears on."
                required
                fullWidth
              />
              <TextField
                label="Field Label"
                value={formValues.field_label}
                onChange={(event) => setFormValues((current) => ({ ...current, field_label: event.target.value }))}
                required
                fullWidth
              />
              <TextField
                label="Field Key"
                value={formValues.field_key}
                onChange={(event) => setFormValues((current) => ({ ...current, field_key: event.target.value }))}
                required
                fullWidth
              />
              <FormControl fullWidth required>
                <InputLabel id="field-type-label">Field Type</InputLabel>
                <Select
                  labelId="field-type-label"
                  value={formValues.field_type}
                  label="Field Type"
                  onChange={(event: SelectChangeEvent<string>) => setFormValues((current) => ({ ...current, field_type: event.target.value }))}
                >
                  {fieldTypes.map((type) => (
                    <MenuItem key={type} value={type}>
                      {FIELD_TYPE_LABELS[type] ?? type}
                      {selectedField?.has_checksheet_values && type !== selectedField.field_type
                        && !(TEXT_FAMILY.includes(type) && TEXT_FAMILY.includes(selectedField.field_type ?? ''))
                        ? ' - saves as a new revision' : ''}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
              {selectedField?.has_checksheet_values ? (
                <Alert severity="info" variant="outlined">
                  This field already has saved answers. Changing its input type (outside text / long text / dropdown /
                  single choice), label, unit, standard, limits or removing an option saves a NEW revision: the current
                  definition is archived together with its answers, so history is never re-read under the new one.
                </Alert>
              ) : null}
              {formIsMinor ? (
                <FormControl fullWidth required={!selectedField}>
                  <InputLabel id="field-schedule-label">Minor schedule</InputLabel>
                  <Select
                    labelId="field-schedule-label"
                    value={formValues.schedule_label}
                    label="Minor schedule"
                    disabled={Boolean(selectedField?.instance_metadata)}
                    onChange={(event: SelectChangeEvent<string>) => setFormValues((current) => ({ ...current, schedule_label: event.target.value }))}
                  >
                    {!selectedField ? <MenuItem value="" disabled>Choose where this checkpoint renders</MenuItem> : null}
                    {SCHEDULE_PRESETS.map((preset) => (
                      <MenuItem key={preset.label} value={preset.label}>
                        {preset.label} — renders on {preset.variants}
                      </MenuItem>
                    ))}
                  </Select>
                  <Typography variant="caption" color="text.secondary" sx={{ mt: 0.5 }}>
                    {selectedField?.instance_metadata
                      ? 'Instance metadata is shown on every variant and has no schedule.'
                      : 'Which visit variants this checkpoint renders on (IA0 and IC0 follow IC). The printed source schedule is never changed.'}
                  </Typography>
                </FormControl>
              ) : null}
              <FormControlLabel
                control={
                  <Checkbox
                    checked={formValues.required}
                    onChange={(event) => setFormValues((current) => ({ ...current, required: event.target.checked }))}
                  />
                }
                label="Required"
              />
              <TextField
                label="Unit"
                value={formValues.unit}
                onChange={(event) => setFormValues((current) => ({ ...current, unit: event.target.value }))}
                fullWidth
              />
              <TextField
                label="Default Value"
                value={formValues.default_value}
                onChange={(event) => setFormValues((current) => ({ ...current, default_value: event.target.value }))}
                fullWidth
              />
              {OPTION_TYPES.includes(formValues.field_type) ? (
                <Paper variant="outlined" sx={{ p: 1.5 }}>
                  <Typography variant="subtitle2" mb={1}>Options</Typography>
                  <Stack spacing={1}>
                    {optionItems.map((option, index) => (
                      <Stack key={index} direction="row" spacing={0.5} alignItems="center">
                        <TextField
                          size="small"
                          value={option}
                          placeholder={`Option ${index + 1}`}
                          onChange={(event) => updateOption(index, event.target.value)}
                          fullWidth
                        />
                        <IconButton size="small" onClick={() => moveOption(index, -1)} disabled={index === 0} aria-label="Move option up">
                          <ArrowUpward fontSize="small" />
                        </IconButton>
                        <IconButton size="small" onClick={() => moveOption(index, 1)} disabled={index === optionItems.length - 1} aria-label="Move option down">
                          <ArrowDownward fontSize="small" />
                        </IconButton>
                        {selectedField?.has_checksheet_values && splitOptions(selectedField.options).includes(option) ? (
                          <Tooltip title="Stop offering this option (answers that chose it keep it)">
                            <IconButton size="small" onClick={() => void changeOption(option, false)} aria-label={`Retire option ${option}`}>
                              <RemoveCircleOutline fontSize="small" />
                            </IconButton>
                          </Tooltip>
                        ) : (
                          <IconButton size="small" onClick={() => removeOption(index)} aria-label="Remove option">
                            <Close fontSize="small" />
                          </IconButton>
                        )}
                      </Stack>
                    ))}
                    <Box>
                      <Button size="small" startIcon={<Add />} onClick={() => setOptionItems((current) => [...current, ''])}>
                        Add option
                      </Button>
                    </Box>
                    <Typography variant="caption" color="text.secondary">
                      At least two distinct options; commas are not allowed inside an option. Adding or reordering options
                      never changes saved answers.
                    </Typography>
                    {splitOptions(selectedField?.retired_options).length ? (
                      <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap alignItems="center">
                        <Typography variant="caption">Retired:</Typography>
                        {splitOptions(selectedField?.retired_options).map((option) => (
                          <Chip key={option} size="small" label={option} onDelete={() => void changeOption(option, true)}
                            deleteIcon={<Tooltip title="Offer again"><Restore /></Tooltip>} />
                        ))}
                      </Stack>
                    ) : null}
                  </Stack>
                </Paper>
              ) : null}
              {BOUND_TYPES.includes(formValues.field_type) ? (
                <Stack spacing={1}>
                <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
                  <TextField
                    label="Minimum Value"
                    type="number"
                    value={formValues.min_value}
                    onChange={(event) => setFormValues((current) => ({ ...current, min_value: event.target.value }))}
                    fullWidth
                  />
                  <TextField
                    label="Maximum Value"
                    type="number"
                    value={formValues.max_value}
                    onChange={(event) => setFormValues((current) => ({ ...current, max_value: event.target.value }))}
                    fullWidth
                  />
                  <TextField
                    label="Decimal Precision"
                    type="number"
                    value={formValues.decimal_precision}
                    onChange={(event) => setFormValues((current) => ({ ...current, decimal_precision: event.target.value }))}
                    fullWidth
                  />
                </Stack>
                {/* Limits stay inclusive: the Android app on technicians' devices shows and checks them that way. */}
                <Typography variant="caption" color="text.secondary">
                  {boundsSummary({
                    min_value: formValues.min_value.trim() ? Number(formValues.min_value) : null,
                    max_value: formValues.max_value.trim() ? Number(formValues.max_value) : null,
                    min_inclusive: formValues.min_inclusive,
                    max_inclusive: formValues.max_inclusive,
                    unit: formValues.unit,
                  })}
                </Typography>
                <TextField
                  label="Message when out of limits (optional)"
                  value={formValues.validation_message}
                  onChange={(event) => setFormValues((current) => ({ ...current, validation_message: event.target.value }))}
                  inputProps={{ maxLength: 300 }}
                  fullWidth
                />
                </Stack>
              ) : null}
              <TextField
                label="Standard"
                value={formValues.standard_value}
                onChange={(event) => setFormValues((current) => ({ ...current, standard_value: event.target.value }))}
                fullWidth
                helperText="The prescribed/expected value shown as a read-only reference column, e.g. 'Normal', '1 - 1000 MOhm'."
              />
              <TextField
                label="Authority"
                value={formValues.authority_reference}
                onChange={(event) => setFormValues((current) => ({ ...current, authority_reference: event.target.value }))}
                fullWidth
                helperText="The manual/standard clause this check is drawn from."
              />
              <FormControl fullWidth>
                <InputLabel id="parent-field-label">Parent Group</InputLabel>
                <Select
                  labelId="parent-field-label"
                  value={formValues.parent_field_id.toString()}
                  label="Parent Group"
                  onChange={(event: SelectChangeEvent<string>) => {
                    const value = Number(event.target.value);
                    setFormValues((current) => ({ ...current, parent_field_id: Number.isNaN(value) ? '' : value }));
                  }}
                >
                  <MenuItem value="">No parent (top-level field)</MenuItem>
                  {items
                    .filter((candidate) => candidate.field_type === 'group' && candidate.id !== selectedField?.id)
                    .map((candidate) => (
                      <MenuItem key={candidate.id} value={candidate.id ?? ''}>
                        {candidate.field_label}
                      </MenuItem>
                    ))}
                </Select>
              </FormControl>
              <TextField
                label="Locomotive models (optional)"
                value={formValues.loco_models}
                onChange={(event) => setFormValues((current) => ({ ...current, loco_models: event.target.value }))}
                helperText="Only for rows that exist on some models, e.g. 'WAP-7, WAG-9'; such a row must be optional (devices running the current app still show it to every model). Leave empty for every model."
                fullWidth
              />
              <TextField
                label="Help Text"
                value={formValues.help_text}
                onChange={(event) => setFormValues((current) => ({ ...current, help_text: event.target.value }))}
                fullWidth
                multiline
                minRows={2}
              />
              <FormControlLabel
                control={
                  <Checkbox
                    checked={formValues.is_active}
                    onChange={(event) => setFormValues((current) => ({ ...current, is_active: event.target.checked }))}
                  />
                }
                label="Active"
              />
            </Stack>
          </Box>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 3 }}>
          <Button onClick={closeDialog} disabled={submitting}>Cancel</Button>
          <Button type="submit" form="template-field-form" variant="contained" disabled={submitting}>
            {selectedField ? 'Save Changes' : 'Create Field'}
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog open={deleteDialogOpen} onClose={() => setDeleteDialogOpen(false)}>
        <DialogTitle>{deleteArchives ? 'Archive field' : 'Delete field'}</DialogTitle>
        <DialogContent>
          {deleteArchives ? (
            <Typography>
              <strong>{selectedField?.field_label || 'This field'}</strong> will be archived: it stops rendering on new
              checksheets, while its saved values and source provenance are kept. To pause it temporarily instead,
              use the Active switch.
            </Typography>
          ) : (
            <Typography>Are you sure you want to delete <strong>{selectedField?.field_label || 'this field'}</strong>?</Typography>
          )}
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 3 }}>
          <Button onClick={() => setDeleteDialogOpen(false)} disabled={submitting}>Cancel</Button>
          <Button color="error" variant="contained" onClick={handleDelete} disabled={submitting}>
            {deleteArchives ? 'Archive' : 'Delete'}
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog open={Boolean(revision)} onClose={() => setRevision(null)} maxWidth="sm" fullWidth>
        <DialogTitle>Save as a new revision?</DialogTitle>
        <DialogContent>
          <Stack spacing={2}>
            <Typography>
              <strong>{selectedField?.field_label}</strong> already has saved answers. Changing its{' '}
              {describeChanges(revision?.changed ?? []) || 'definition'} would change how those answers are read.
            </Typography>
            {revision?.openCount ? (
              <Alert severity="warning">
                {revision.openCount} open checksheet(s) use this template. They will see the revised checkpoint
                immediately, and an open draft must answer it if it is required. To leave open work untouched,
                go Back and create a new template version from the Templates page instead.
              </Alert>
            ) : null}
            <Alert severity="info">
              The current definition is archived exactly as it is, together with every saved answer and approval.
              A new definition with the same key takes its place for future checksheets. An open draft that already
              answered this checkpoint keeps that answer and, if the new one is required, must answer it.
            </Alert>
          </Stack>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 3 }}>
          <Button onClick={() => setRevision(null)} disabled={submitting}>Back</Button>
          <Button variant="contained" color={revision?.openCount ? 'warning' : 'primary'} onClick={() => void confirmRevision()} disabled={submitting}>
            {revision?.openCount ? 'Revise anyway' : 'Save as revision'}
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog open={Boolean(cloneSource)} onClose={() => setCloneSource(null)} maxWidth="xs" fullWidth>
        <DialogTitle>Clone checkpoint</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ mt: 1 }}>
            <Typography variant="body2">
              A copy of &ldquo;{cloneSource?.field_label}&rdquo; is added right below it, in the same group. Answers are never copied.
            </Typography>
            <TextField label="Key for the copy" value={cloneKey} onChange={(event) => setCloneKey(event.target.value)} required autoFocus />
          </Stack>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 3 }}>
          <Button onClick={() => setCloneSource(null)}>Cancel</Button>
          <Button variant="contained" onClick={() => void confirmClone()} disabled={!cloneKey.trim()}>Clone</Button>
        </DialogActions>
      </Dialog>

      <Dialog open={Boolean(history)} onClose={() => setHistory(null)} maxWidth="sm" fullWidth>
        <DialogTitle>History - {history?.field.field_label}</DialogTitle>
        <DialogContent>
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell>Definition</TableCell>
                <TableCell>Type</TableCell>
                <TableCell>Limits / options</TableCell>
                <TableCell align="right">Saved answers</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {history?.rows.map((row, index) => (
                <TableRow key={row.id}>
                  <TableCell>
                    {row.field_label}
                    <Typography variant="caption" display="block" color="text.secondary">
                      {index === 0 ? 'Current' : 'Archived revision'} · #{row.id}
                    </Typography>
                  </TableCell>
                  <TableCell>{FIELD_TYPE_LABELS[row.field_type ?? ''] ?? row.field_type}</TableCell>
                  <TableCell>{row.options || (row.min_value != null || row.max_value != null ? boundsSummary(row) : '—')}</TableCell>
                  <TableCell align="right">{row.answer_count}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 3 }}>
          <Button onClick={() => setHistory(null)}>Close</Button>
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
