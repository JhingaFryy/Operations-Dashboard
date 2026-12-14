import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  formatIST,
  formatISTClockTime,
  formatISTWithSeconds,
  formatLogTimestamp,
  parseBackendTimestamp,
} from '../formatDate.js';
import { parseLogLine } from '../logLineParser.js';

// 1. UTC -> IST, the exact case from the Auth Log.
test('a UTC log timestamp renders as IST', () => {
  assert.equal(formatISTWithSeconds('2026-09-22T10:35:57.510919+00:00'), '22 Sep 2026, 16:05:57 IST');
  assert.equal(formatIST('2026-09-22T10:35:57.510919+00:00'), '22 Sep 2026, 16:05 IST');
  assert.equal(formatIST('2026-09-22T10:35:57.510919Z'), '22 Sep 2026, 16:05 IST');
});

// 2. Midnight / noon / afternoon on the 24-hour clock - no AM/PM, midnight is 00 never 24.
test('midnight, noon and afternoon on the 24-hour clock', () => {
  assert.equal(formatIST('2026-09-23T00:05:00+05:30'), '23 Sep 2026, 00:05 IST');
  assert.equal(formatIST('2026-09-23T12:05:00+05:30'), '23 Sep 2026, 12:05 IST');
  assert.equal(formatIST('2026-09-23T13:05:00+05:30'), '23 Sep 2026, 13:05 IST');
  assert.equal(formatIST('2026-09-23T23:59:00+05:30'), '23 Sep 2026, 23:59 IST');
});

// 3. An offset-bearing string is authoritative whatever the offset.
test('explicit offsets are honoured', () => {
  assert.equal(formatIST('2026-09-22T19:27:56+05:30'), '22 Sep 2026, 19:27 IST');
  // 18:57 in Dubai (+04:00) is 20:27 IST.
  assert.equal(formatIST('2026-09-22T18:57:00+04:00'), '22 Sep 2026, 20:27 IST');
});

// 4. Naive input policy: UTC (the backend's canonical storage), stated explicitly, never inferred
// from the browser. A caller that really has a local-wall-clock string must say so.
test('a naive timestamp is read as UTC, and the policy can be stated', () => {
  assert.equal(formatIST('2026-09-22T13:57:56'), '22 Sep 2026, 19:27 IST');
  assert.equal(formatIST('2026-09-22 13:57:56'), '22 Sep 2026, 19:27 IST');
  assert.equal(formatIST('2026-09-22T19:27:56', 'ist'), '22 Sep 2026, 19:27 IST');
  // Rows written while the database timezone was Asia/Kolkata hold IST wall clock and therefore
  // render 5h30m late under this policy - the storage defect, reproduced here deliberately so a
  // later data migration has something to flip.
  assert.equal(formatIST('2026-09-22T19:27:56'), '23 Sep 2026, 00:57 IST');
});

test('the rendered instant does not depend on the process timezone', () => {
  const previous = process.env.TZ;
  try {
    for (const tz of ['UTC', 'America/New_York', 'Asia/Kolkata']) {
      process.env.TZ = tz;
      assert.equal(formatIST('2026-09-22T10:35:57+00:00'), '22 Sep 2026, 16:05 IST', tz);
      assert.equal(formatIST('2026-09-22T13:57:56'), '22 Sep 2026, 19:27 IST', tz);
    }
  } finally {
    if (previous === undefined) delete process.env.TZ;
    else process.env.TZ = previous;
  }
});

// 5 + 6. Log lines: recognised timestamps convert, everything else stays readable.
test('log line timestamps convert to IST and keep their message', () => {
  const jsonLine = JSON.stringify({
    timestamp: '2026-09-22T10:35:57.510919+00:00',
    level: 'INFO',
    logger: 'app.auth',
    message: 'LOGIN_SUCCESS',
  });
  const parsed = parseLogLine(jsonLine);
  assert.equal(parsed.severity, 'INFO');
  assert.equal(parsed.message, 'LOGIN_SUCCESS');
  assert.equal(formatLogTimestamp(parsed.timestamp), '22 Sep 2026, 16:05:57 IST');
  assert.equal(parsed.raw, jsonLine, 'the raw line is never mutated');

  // Current pipe-format line: aware UTC ISO-8601, read from its own offset.
  const isoPipeLine = '2026-09-22T10:35:57.510+00:00 | WARNING  | app.api | GET /health -> 200';
  const isoParsed = parseLogLine(isoPipeLine);
  assert.equal(isoParsed.severity, 'WARNING');
  assert.equal(isoParsed.logger, 'app.api');
  assert.equal(isoParsed.message, 'GET /health -> 200');
  assert.equal(formatLogTimestamp(isoParsed.timestamp), '22 Sep 2026, 16:05:57 IST');
  assert.equal(isoParsed.raw, isoPipeLine, 'the raw line is never mutated');

  // Legacy pipe-format line: no offset, written in the server's local time (IST).
  const pipeLine = '2026-09-22 16:05:57 | WARNING  | app.api | GET /health -> 200';
  const pipeParsed = parseLogLine(pipeLine);
  assert.equal(pipeParsed.severity, 'WARNING');
  assert.equal(formatLogTimestamp(pipeParsed.timestamp), '22 Sep 2026, 16:05:57 IST');

  const bracketLine = '[2026-09-22 16:05:57 IST] INFO [Dashboard] connected';
  const bracketParsed = parseLogLine(bracketLine);
  assert.equal(formatLogTimestamp(bracketParsed.timestamp), '22 Sep 2026, 16:05:57 IST');
});

test('a malformed or timestamp-less log line stays readable', () => {
  const junk = 'Traceback (most recent call last):';
  const parsed = parseLogLine(junk);
  assert.equal(parsed.timestamp, null);
  assert.equal(parsed.severity, null);
  assert.equal(parsed.message, junk);
  assert.equal(formatLogTimestamp(parsed.timestamp), '');
  assert.equal(formatLogTimestamp('not-a-timestamp'), 'not-a-timestamp');
  assert.equal(formatIST('not-a-timestamp'), 'not-a-timestamp');
});

test('a client-side Date still renders in IST, not the browser timezone', () => {
  const previous = process.env.TZ;
  try {
    for (const tz of ['UTC', 'America/New_York', 'Asia/Kolkata']) {
      process.env.TZ = tz;
      assert.equal(formatISTClockTime(new Date('2026-09-22T10:35:57Z')), '16:05:57 IST', tz);
    }
  } finally {
    if (previous === undefined) delete process.env.TZ;
    else process.env.TZ = previous;
  }
  assert.equal(formatISTClockTime(null), '-');
});

// 7. Empty / missing values.
test('missing values render as a dash, never "Invalid Date"', () => {
  for (const value of [null, undefined, '']) {
    assert.equal(formatIST(value), '-');
    assert.equal(formatISTWithSeconds(value), '-');
  }
  assert.equal(parseBackendTimestamp(null), null);
  assert.equal(parseBackendTimestamp('nonsense'), null);
});

test('parseBackendTimestamp returns the real instant', () => {
  const utc = parseBackendTimestamp('2026-09-22T10:35:57+00:00');
  const naiveUtc = parseBackendTimestamp('2026-09-22T10:35:57');
  const naiveIst = parseBackendTimestamp('2026-09-22T16:05:57', 'ist');
  assert.ok(utc && naiveUtc && naiveIst);
  assert.equal(utc!.getTime(), naiveUtc!.getTime(), 'a naive backend timestamp is UTC');
  assert.equal(utc!.getTime(), naiveIst!.getTime(), '16:05:57 IST is 10:35:57 UTC');
});

// 24-hour clock edge cases, and a UTC evening that is already tomorrow in IST.
test('24-hour clock: exact midnight, noon, 14:05, 23:59, and the IST date crossing', () => {
  assert.equal(formatIST('2026-10-22T18:30:00Z'), '23 Oct 2026, 00:00 IST');
  assert.equal(formatIST('2026-10-23T06:30:00Z'), '23 Oct 2026, 12:00 IST');
  assert.equal(formatIST('2026-10-23T08:35:00Z'), '23 Oct 2026, 14:05 IST');
  assert.equal(formatIST('2026-10-23T18:29:00Z'), '23 Oct 2026, 23:59 IST');
  assert.equal(formatIST('2026-10-22T20:45:00Z'), '23 Oct 2026, 02:15 IST');
  assert.equal(formatISTWithSeconds('2026-10-22T18:30:00Z'), '23 Oct 2026, 00:00:00 IST');
  for (let minute = 0; minute < 24 * 60; minute += 7) {
    const text = formatIST(new Date(Date.UTC(2026, 9, 22, 18, 30 + minute)).toISOString());
    assert.match(text, /^23 Oct 2026, ([01]\d|2[0-3]):[0-5]\d IST$/, text);
  }
});

test('null and empty values keep their placeholders', () => {
  assert.equal(formatIST(null), '-');
  assert.equal(formatIST(''), '-');
  assert.equal(formatISTClockTime(null), '-');
});
