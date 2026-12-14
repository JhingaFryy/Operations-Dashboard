import { useState } from 'react';
import { Stack, TextField, Typography } from '@mui/material';

/**
 * Date + 24-hour time entry, labelled IST, for checksheet "datetime" fields.
 *
 * `type="datetime-local"` is not used: its clock follows the BROWSER's locale (an en-US machine shows
 * "02:05 PM"). The date half stays a native date picker (no clock involved); the time half is a text
 * field that accepts only 00:00-23:59. The stored value keeps its existing shape - the wall clock
 * "YYYY-MM-DDTHH:mm" with no zone, read as IST - so existing answers round-trip unchanged. While
 * either half is missing or invalid the field reports '' (no partial value is ever saved).
 */
const TIME = /^([01]\d|2[0-3]):([0-5]\d)$/;

export function normalizeTime(text: string): string {
  const match = /^(\d{1,2}):?(\d{2})$/.exec(text.trim());
  return match ? `${match[1].padStart(2, '0')}:${match[2]}` : text.trim();
}

export default function IstDateTimeField({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  const [date, setDate] = useState(() => value.slice(0, 10));
  const [time, setTime] = useState(() => value.slice(11, 16));
  const [seenValue, setSeenValue] = useState(value);

  // A new complete value from outside (e.g. another checksheet loaded) replaces what is shown.
  if (value !== seenValue) {
    setSeenValue(value);
    if (value && value !== `${date}T${time}`) {
      setDate(value.slice(0, 10));
      setTime(value.slice(11, 16));
    }
  }

  const emit = (nextDate: string, nextTime: string) =>
    onChange(/^\d{4}-\d{2}-\d{2}$/.test(nextDate) && TIME.test(nextTime) ? `${nextDate}T${nextTime}` : '');

  const timeInvalid = time !== '' && !TIME.test(time);

  return (
    <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1} alignItems={{ sm: 'flex-start' }}>
      <TextField
        type="date"
        label="Date"
        value={date}
        InputLabelProps={{ shrink: true }}
        onChange={(e) => {
          setDate(e.target.value);
          emit(e.target.value, time);
        }}
        sx={{ flex: 1 }}
      />
      <TextField
        label="Time (24-hour)"
        placeholder="HH:mm"
        value={time}
        error={timeInvalid}
        helperText={timeInvalid ? 'Use HH:mm, 00:00 to 23:59' : '00:00 to 23:59'}
        InputLabelProps={{ shrink: true }}
        inputProps={{ inputMode: 'numeric', maxLength: 5, 'aria-label': 'Time, 24-hour clock, IST' }}
        onChange={(e) => {
          setTime(e.target.value);
          emit(date, e.target.value);
        }}
        onBlur={() => {
          const normalized = normalizeTime(time);
          if (normalized !== time) {
            setTime(normalized);
            emit(date, normalized);
          }
        }}
        sx={{ width: { xs: '100%', sm: 150 } }}
      />
      <Typography variant="body2" sx={{ pt: { sm: 2 }, fontWeight: 700 }} color="text.secondary">
        IST
      </Typography>
    </Stack>
  );
}
