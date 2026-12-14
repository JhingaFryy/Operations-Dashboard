import { Box, Button, Checkbox, FormControl, FormControlLabel, FormGroup, FormHelperText, FormLabel, Stack } from '@mui/material';
import { MINOR_VARIANTS, sortVariants, toggleVariant } from '../../utils/applicabilityConfig';

export interface VariantState {
  active: boolean;
  required: boolean;
}

/** IA / IA0 / IB / IC / IC0 as checkboxes, with Select all / Clear all. `current` shows each variant's
 * existing saved state next to it, so a variant-specific difference is visible while editing. */
export function ScheduleVariantCheckboxes({
  selected,
  onChange,
  current,
  disabled = false,
  error,
  label = 'Minor schedule variants',
}: {
  selected: string[];
  onChange: (next: string[]) => void;
  current?: Record<string, VariantState>;
  disabled?: boolean;
  error?: string | null;
  label?: string;
}) {
  const describe = (variant: string) => {
    const state = current?.[variant];
    if (!state) return current ? 'not configured' : null;
    if (!state.active) return 'currently inactive';
    return state.required ? 'currently required' : 'currently optional';
  };
  return (
    <FormControl component="fieldset" error={Boolean(error)} disabled={disabled} fullWidth>
      <Stack direction="row" alignItems="center" justifyContent="space-between" flexWrap="wrap" useFlexGap spacing={1}>
        <FormLabel component="legend">{label}</FormLabel>
        <Box>
          <Button size="small" onClick={() => onChange(sortVariants(MINOR_VARIANTS))} disabled={disabled}
            aria-label="Select all schedule variants">Select all</Button>
          <Button size="small" onClick={() => onChange([])} disabled={disabled}
            aria-label="Clear all schedule variants">Clear all</Button>
        </Box>
      </Stack>
      <FormGroup row>
        {MINOR_VARIANTS.map((variant) => {
          const note = describe(variant);
          return (
            <FormControlLabel
              key={variant}
              control={
                <Checkbox
                  checked={selected.includes(variant)}
                  onChange={() => onChange(toggleVariant(selected, variant))}
                  inputProps={{ 'aria-label': `Schedule variant ${variant}` }}
                />
              }
              label={
                <Box component="span" sx={{ display: 'inline-flex', flexDirection: 'column', lineHeight: 1.2 }}>
                  <span>{variant}</span>
                  {note ? <Box component="span" sx={{ fontSize: 11, color: 'text.secondary' }}>{note}</Box> : null}
                </Box>
              }
              sx={{ mr: 3 }}
            />
          );
        })}
      </FormGroup>
      {error ? <FormHelperText>{error}</FormHelperText> : null}
    </FormControl>
  );
}
