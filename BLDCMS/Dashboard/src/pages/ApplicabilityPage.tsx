/**
 * Template Applicability (Admin, routed at /template-applicability): which Minor schedule variants and
 * workflow stages each checksheet template applies to.
 *
 * ONE configuration per (template, schedule family, workflow stage). The backend still stores one
 * checksheet_template_applicability row per schedule variant - resolvers, frozen work packages and
 * history depend on that - and this page groups those rows. Rows are only shown as one configuration
 * when their required/active state matches; a variant-specific difference stays visible as its own
 * line. Editing goes through ApplicabilityEditorDialog, which saves all selected variants together.
 *
 * The operational, visit-scoped Pending Checksheets panel (/checksheet-applicability) is a separate
 * page and never changes this global configuration.
 */
import {
  Alert,
  Box,
  Button,
  Chip,
  Collapse,
  FormControl,
  IconButton,
  InputLabel,
  MenuItem,
  Paper,
  Select,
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
  Typography
} from '@mui/material';
import { Add, Edit, KeyboardArrowDown, KeyboardArrowUp } from '@mui/icons-material';
import { Fragment, useEffect, useMemo, useState } from 'react';
import { ApplicabilityEditorDialog } from '../components/applicability/ApplicabilityEditorDialog';
import { apiService } from '../services/apiService';
import { APPLICABILITY_SCHEDULE_FAMILIES, APPLICABILITY_SCHEDULE_VARIANTS, APPLICABILITY_WORKFLOW_STAGES } from '../types';
import type { ApplicabilityBulkResult, ApplicabilityItem, EquipmentItem, SectionItem, TemplateItem } from '../types';
import { ApiShapeError, expectArray, getErrorMessage as sharedGetErrorMessage } from '../utils/apiError';
import { STAGE_LABELS, groupApplicability, summarizeChanges, type ApplicabilityGroup } from '../utils/applicabilityConfig';

const ALL = '__ALL__';

export default function ApplicabilityPage() {
  const [items, setItems] = useState<ApplicabilityItem[]>([]);
  const [templates, setTemplates] = useState<TemplateItem[]>([]);
  const [equipment, setEquipment] = useState<EquipmentItem[]>([]);
  const [sections, setSections] = useState<SectionItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [page, setPage] = useState(0);
  const [rowsPerPage, setRowsPerPage] = useState(10);

  const [templateFilter, setTemplateFilter] = useState<number | typeof ALL>(ALL);
  const [technologyFilter, setTechnologyFilter] = useState<string>(ALL);
  const [scheduleFamilyFilter, setScheduleFamilyFilter] = useState<string>(ALL);
  const [scheduleVariantFilter, setScheduleVariantFilter] = useState<string>(ALL);
  const [stageFilter, setStageFilter] = useState<string>(ALL);
  const [activeFilter, setActiveFilter] = useState<'all' | 'active' | 'inactive'>('all');

  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [editor, setEditor] = useState<{ open: boolean; templateId?: number; stage?: string; lock: boolean }>({ open: false, lock: false });
  const [snackbar, setSnackbar] = useState<{ open: boolean; message: string }>({ open: false, message: '' });

  const getErrorMessage = (err: unknown, fallback: string) =>
    err instanceof ApiShapeError ? err.message : sharedGetErrorMessage(err, fallback);

  const loadData = async () => {
    setLoading(true);
    setError(null);
    try {
      const [applicabilityRes, templatesRes, equipmentRes, sectionsRes] = await Promise.all([
        apiService.getApplicability(),
        apiService.getTemplates(),
        apiService.getEquipment(),
        apiService.getSections()
      ]);
      setItems(expectArray<ApplicabilityItem>(applicabilityRes.data, 'GET /admin/checksheet-applicability/'));
      setTemplates(expectArray<TemplateItem>(templatesRes.data, 'GET /templates/'));
      setEquipment(expectArray<EquipmentItem>(equipmentRes.data, 'GET /equipment/'));
      setSections(expectArray<SectionItem>(sectionsRes.data, 'GET /sections/'));
    } catch (err) {
      setItems([]);
      setTemplates([]);
      setEquipment([]);
      setSections([]);
      setError(getErrorMessage(err, 'Unable to load checksheet applicability data from the backend.'));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadData();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const templateMap = useMemo(() => Object.fromEntries(templates.map((t) => [t.id, t])), [templates]);
  const equipmentMap = useMemo(() => Object.fromEntries(equipment.map((e) => [e.id, e.equipment_name ?? ''])), [equipment]);
  const sectionMap = useMemo(() => Object.fromEntries(sections.map((s) => [s.id, s.name ?? ''])), [sections]);
  const technologies = useMemo(
    () => Array.from(new Set(templates.map((t) => t.technology).filter((v): v is string => Boolean(v)))).sort(),
    [templates]
  );

  const templateLabel = (template: TemplateItem | undefined, templateId: number | undefined) => {
    if (!template) return templateId != null ? `Template #${templateId}` : 'Unknown template';
    const scope =
      template.equipment_id != null
        ? equipmentMap[template.equipment_id] || 'Unknown equipment'
        : template.section_id != null
          ? `Section common: ${sectionMap[template.section_id] || 'Unknown section'}`
          : 'Unassigned';
    const parts = [template.template_name, `(${scope})`, template.technology, template.version ? `v${template.version}` : ''];
    if (template.maintenance_type) parts.push(template.maintenance_type);
    return parts.filter(Boolean).join(' — ');
  };

  const groups = useMemo(() => groupApplicability(items), [items]);

  const filteredGroups = useMemo(() => groups.filter((g: ApplicabilityGroup) => {
    if (templateFilter !== ALL && g.template_id !== templateFilter) return false;
    if (scheduleFamilyFilter !== ALL && g.schedule_family !== scheduleFamilyFilter) return false;
    if (stageFilter !== ALL && g.workflow_stage_type !== stageFilter) return false;
    if (scheduleVariantFilter !== ALL && !g.rows.some((r) => r.schedule_variant === scheduleVariantFilter)) return false;
    if (activeFilter === 'active' && !g.rows.some((r) => r.is_active)) return false;
    if (activeFilter === 'inactive' && !g.rows.some((r) => !r.is_active)) return false;
    if (technologyFilter !== ALL && templateMap[g.template_id]?.technology !== technologyFilter) return false;
    return true;
  }), [groups, templateFilter, technologyFilter, scheduleFamilyFilter, scheduleVariantFilter, stageFilter, activeFilter, templateMap]);

  const pagedGroups = useMemo(() => filteredGroups.slice(page * rowsPerPage, page * rowsPerPage + rowsPerPage), [filteredGroups, page, rowsPerPage]);

  const toggleExpanded = (key: string) =>
    setExpanded((cur) => {
      const next = new Set(cur);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  const onSaved = async (result: ApplicabilityBulkResult) => {
    const s = summarizeChanges(result.changes);
    const parts = [
      s.added.length ? `added ${s.added.join(', ')}` : '',
      s.reactivated.length ? `switched on ${s.reactivated.join(', ')}` : '',
      s.updated.length ? `updated ${s.updated.join(', ')}` : '',
      s.removed.length ? `switched off ${s.removed.join(', ')}` : '',
    ].filter(Boolean);
    setEditor({ open: false, lock: false });
    setSnackbar({ open: true, message: parts.length ? `Applicability saved: ${parts.join('; ')}.` : 'No changes.' });
    await loadData();
  };

  const filter = (id: string, label: string, value: string | number, onChange: (v: string) => void, options: [string | number, string][], minWidth = 160) => (
    <FormControl size="small" sx={{ minWidth }}>
      <InputLabel id={id}>{label}</InputLabel>
      <Select labelId={id} label={label} value={value} onChange={(e) => { onChange(String(e.target.value)); setPage(0); }}>
        {options.map(([v, l]) => <MenuItem key={String(v)} value={v}>{l}</MenuItem>)}
      </Select>
    </FormControl>
  );

  return (
    <Box>
      <Stack spacing={2.5}>
        <Paper sx={{ p: 3, borderRadius: 3 }}>
          <Typography variant="h4" fontWeight={700} mb={1}>Template Applicability</Typography>
          <Typography variant="body1" color="text.secondary">
            Which Minor schedules (IA, IA0, IB, IC, IC0) and workflow stage each checksheet template applies to - one
            configuration per template and stage. Changes apply to future work; visits whose work package is already
            frozen keep their requirements.
          </Typography>
        </Paper>

        <Paper sx={{ p: 3, borderRadius: 3 }}>
          <Stack spacing={2}>
            <Stack direction={{ xs: 'column', md: 'row' }} spacing={2} flexWrap="wrap" useFlexGap>
              {filter('filter-template-label', 'Template', templateFilter, (v) => setTemplateFilter(v === ALL ? ALL : Number(v)),
                [[ALL, 'All Templates'], ...templates.map((t) => [t.id as number, templateLabel(t, t.id)] as [number, string])], 220)}
              {filter('filter-technology-label', 'Technology', technologyFilter, setTechnologyFilter, [[ALL, 'All Technologies'], ...technologies.map((t) => [t, t] as [string, string])])}
              {filter('filter-schedule-family-label', 'Schedule Family', scheduleFamilyFilter, setScheduleFamilyFilter, [[ALL, 'All'], ...APPLICABILITY_SCHEDULE_FAMILIES.map((f) => [f, f] as [string, string])])}
              {filter('filter-schedule-variant-label', 'Includes Variant', scheduleVariantFilter, setScheduleVariantFilter, [[ALL, 'All'], ...APPLICABILITY_SCHEDULE_VARIANTS.map((v) => [v, v] as [string, string])])}
              {filter('filter-stage-label', 'Workflow Stage', stageFilter, setStageFilter, [[ALL, 'All Stages'], ...APPLICABILITY_WORKFLOW_STAGES.map((s) => [s, STAGE_LABELS[s]] as [string, string])], 200)}
              {filter('filter-active-label', 'Status', activeFilter, (v) => setActiveFilter(v as 'all' | 'active' | 'inactive'),
                [['all', 'All'], ['active', 'Has active variants'], ['inactive', 'Has inactive variants']], 200)}
            </Stack>
            <Stack direction="row" justifyContent="flex-end">
              <Button variant="contained" startIcon={<Add />} onClick={() => setEditor({ open: true, lock: false })} disabled={loading || templates.length === 0}>
                Configure applicability
              </Button>
            </Stack>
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
          ) : filteredGroups.length === 0 ? (
            <Box sx={{ p: 5, textAlign: 'center' }}>
              <Typography variant="h6" fontWeight={700} mb={1}>No applicability found</Typography>
              <Typography variant="body2" color="text.secondary">Try adjusting your filters or configure a template.</Typography>
            </Box>
          ) : (
            <>
              <TableContainer>
                <Table size="small" aria-label="Template applicability">
                  <TableHead>
                    <TableRow>
                      <TableCell padding="checkbox" />
                      <TableCell>Template</TableCell>
                      <TableCell>Technology</TableCell>
                      <TableCell>Section / Equipment</TableCell>
                      <TableCell>Stage</TableCell>
                      <TableCell>Schedule variants</TableCell>
                      <TableCell align="right">Actions</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {pagedGroups.map((g) => {
                      const template = templateMap[g.template_id];
                      const isOpen = expanded.has(g.key);
                      return (
                        <Fragment key={g.key}>
                          <TableRow hover>
                            <TableCell padding="checkbox">
                              <IconButton size="small" aria-label={`${isOpen ? 'Hide' : 'Show'} variant details`} aria-expanded={isOpen} onClick={() => toggleExpanded(g.key)}>
                                {isOpen ? <KeyboardArrowUp fontSize="small" /> : <KeyboardArrowDown fontSize="small" />}
                              </IconButton>
                            </TableCell>
                            <TableCell>
                              {template?.template_name || `Template #${g.template_id}`}
                              <Typography variant="caption" color="text.secondary" display="block">
                                {template?.template_code}{template?.version ? ` v${template.version}` : ''}
                                {template?.lifecycle_status && template.lifecycle_status !== 'PUBLISHED' ? ` · ${template.lifecycle_status}` : ''}
                                {template && template.lifecycle_status === 'PUBLISHED' && !template.is_active ? ' · INACTIVE' : ''}
                              </Typography>
                            </TableCell>
                            <TableCell>{template?.technology || '—'}</TableCell>
                            <TableCell>
                              {template?.equipment_id != null
                                ? equipmentMap[template.equipment_id] || `#${template.equipment_id}`
                                : template?.section_id != null ? sectionMap[template.section_id] || `#${template.section_id}` : '—'}
                            </TableCell>
                            <TableCell>{STAGE_LABELS[g.workflow_stage_type] ?? g.workflow_stage_type}</TableCell>
                            <TableCell>
                              <Stack spacing={0.5}>
                                {g.configurations.map((c) => (
                                  <Stack key={`${c.active}-${c.required}`} direction="row" spacing={0.5} alignItems="center" flexWrap="wrap" useFlexGap>
                                    {c.variants.map((v) => <Chip key={v} size="small" label={v} variant={c.active ? 'filled' : 'outlined'} />)}
                                    <Chip size="small" label={c.required ? 'Required' : 'Optional'} color={c.required ? 'primary' : 'default'} variant="outlined" />
                                    <Chip size="small" label={c.active ? 'Active' : 'Inactive'} color={c.active ? 'success' : 'default'} variant="outlined" />
                                  </Stack>
                                ))}
                              </Stack>
                            </TableCell>
                            <TableCell align="right">
                              <Button size="small" startIcon={<Edit fontSize="small" />} aria-label={`Edit applicability of ${template?.template_code ?? g.template_id} ${STAGE_LABELS[g.workflow_stage_type] ?? ''}`}
                                onClick={() => setEditor({ open: true, templateId: g.template_id, stage: g.workflow_stage_type, lock: true })}
                                disabled={template?.lifecycle_status === 'ARCHIVED'}>
                                Edit
                              </Button>
                            </TableCell>
                          </TableRow>
                          <TableRow>
                            <TableCell colSpan={7} sx={{ py: 0, borderBottom: isOpen ? undefined : 'none' }}>
                              <Collapse in={isOpen} timeout="auto" unmountOnExit>
                                <Table size="small" sx={{ my: 1 }} aria-label="Variant rows">
                                  <TableHead>
                                    <TableRow>
                                      <TableCell>Variant</TableCell><TableCell>Mapping id</TableCell><TableCell>Required</TableCell><TableCell>Status</TableCell><TableCell>Last changed</TableCell>
                                    </TableRow>
                                  </TableHead>
                                  <TableBody>
                                    {g.rows.map((r) => (
                                      <TableRow key={r.id}>
                                        <TableCell>{r.schedule_variant}</TableCell>
                                        <TableCell>{r.id}</TableCell>
                                        <TableCell>{r.is_required ? 'Required' : 'Optional'}</TableCell>
                                        <TableCell>{r.is_active ? 'Active' : 'Inactive'}</TableCell>
                                        <TableCell>{String((r as ApplicabilityItem).updated_at ?? (r as ApplicabilityItem).created_at ?? '—')}</TableCell>
                                      </TableRow>
                                    ))}
                                  </TableBody>
                                </Table>
                              </Collapse>
                            </TableCell>
                          </TableRow>
                        </Fragment>
                      );
                    })}
                  </TableBody>
                </Table>
              </TableContainer>
              <TablePagination
                component="div"
                count={filteredGroups.length}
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

      <ApplicabilityEditorDialog
        open={editor.open}
        onClose={() => setEditor({ open: false, lock: false })}
        onSaved={onSaved}
        templates={templates}
        templateLabel={templateLabel}
        initialTemplateId={editor.templateId}
        initialStage={editor.stage}
        lockTemplate={editor.lock}
      />

      <Snackbar
        open={snackbar.open}
        autoHideDuration={5000}
        onClose={() => setSnackbar((cur) => ({ ...cur, open: false }))}
        message={snackbar.message}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }}
      />
    </Box>
  );
}
