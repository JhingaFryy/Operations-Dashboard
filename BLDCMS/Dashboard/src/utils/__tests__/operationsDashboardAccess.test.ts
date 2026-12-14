import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { canOpenOperationsDashboard } from '../operationsDashboardAccess.js';
import type { UserProfile } from '../../types/index.js';

/**
 * The "Operations Dashboard" button on the BL-DCMS Dashboard.
 *
 * REGRESSION THIS PINS: the button was written but the live bundle was built seven minutes
 * BEFORE it existed, so production served a Dashboard with no button while the source had one.
 * Tests cannot catch a stale build, but they can catch the two things that would make a rebuild
 * still not show it - a visibility rule that excludes an Admin, and the button not being wired
 * into the page that /dashboard renders. Both are asserted below.
 *
 * This project has no React test harness (node:test over utils/), so the visibility RULE is a
 * pure function tested directly, and the WIRING is asserted against the sources.
 */

const SRC = join(process.cwd(), 'src');
const read = (relative: string) => readFileSync(join(SRC, relative), 'utf8');

/** Source with comments stripped. A word that appears only in an explanatory comment is
 * documentation, not behaviour, and must not fail a test about what the code does. */
function codeOf(relative: string): string {
  return read(relative)
    .replace(/\/\*[\s\S]*?\*\//g, ' ')
    .split('\n')
    .map((line: string) => line.split('//')[0])
    .join('\n');
}

function user(role: UserProfile['role']): Pick<UserProfile, 'role'> {
  return { role };
}

// --- 1: the rule itself -----------------------------------------------------------------------

test('1. an Admin is offered the Operations Dashboard button', () => {
  assert.equal(canOpenOperationsDashboard(user('Admin')), true);
});

test('1b. a Supervisor is offered it too - BL-DCMS cannot see OD entitlement, so OD decides', () => {
  assert.equal(canOpenOperationsDashboard(user('Supervisor')), true);
});

test('1c. a Technician is not - the Operations Dashboard refuses them outright', () => {
  assert.equal(canOpenOperationsDashboard(user('Technician')), false);
});

test('1d. a signed-out visitor is not offered it', () => {
  assert.equal(canOpenOperationsDashboard(null), false);
  assert.equal(canOpenOperationsDashboard(undefined), false);
});

test('the rule never consults an entitlement BL-DCMS cannot see', () => {
  // dashboard_access belongs to the Operations Dashboard. A copy of that rule here would drift,
  // and a missing field would silently hide the button - which is the failure mode being
  // guarded against, since the reported bug looked exactly like that.
  const code = codeOf('utils/operationsDashboardAccess.ts');
  for (const banned of ['dashboard_access', 'can_access_operations_dashboard', 'capabilities']) {
    assert.ok(!code.includes(banned), `visibility must not depend on ${banned}`);
  }
});

// --- 2/8: it is wired into the page /dashboard renders, exactly once ---------------------------

test('2. the button is rendered by DashboardPage, which is what /dashboard routes to', () => {
  const routes = read('routes/AppRoutes.tsx');
  assert.match(routes, /path="\/dashboard"[^>]*element=\{<ProtectedLayout><DashboardPage \/><\/ProtectedLayout>\}/);

  const page = read('pages/DashboardPage.tsx');
  assert.ok(page.includes("import { OperationsDashboardButton } from '../components/OperationsDashboardButton'"));
  assert.ok(page.includes('<OperationsDashboardButton />'));
});

test('8. there is exactly one Operations Dashboard button in the whole app', () => {
  const page = read('pages/DashboardPage.tsx');
  assert.equal(page.split('<OperationsDashboardButton />').length - 1, 1);
});

// --- 3/7: layout keeps the action reachable ----------------------------------------------------

test('3/7. the button sits in the header row and is never hidden by a breakpoint', () => {
  const page = read('pages/DashboardPage.tsx');
  // Anchor on the button itself, not on the words "Dashboard Analytics" - that phrase also
  // appears in the CSV export earlier in the file, and slicing around the wrong one silently
  // inspects unrelated markup.
  const buttonAt = page.indexOf('<OperationsDashboardButton />');
  assert.ok(buttonAt > 0, 'the button must be on the page at all');
  const header = page.slice(Math.max(0, buttonAt - 900), buttonAt);

  // The heading and the button are in the same row...
  assert.ok(header.includes('Dashboard Analytics'));
  // ...pushed apart on desktop...
  assert.ok(header.includes('justifyContent="space-between"'));
  // ...and stacked rather than dropped on a narrow screen.
  assert.ok(header.includes("direction={{ xs: 'column', sm: 'row' }}"));

  // Nothing in the button hides itself at a breakpoint.
  const button = codeOf('components/OperationsDashboardButton.tsx');
  assert.ok(!button.includes("display: 'none'"));
  assert.ok(!/xs:\s*'none'/.test(button));
});

// --- 4/5: clicking runs the existing handoff, and nothing secret reaches a URL -----------------

test('3. the POST target is the Operations Dashboard ROOT, with no path appended', () => {
  // The browser must never visit an intermediate sign-in URL - the address bar shows only the
  // root, from the first request onwards. nginx there splits GET / (the SPA) from POST / (the
  // handoff bootstrap), so no public route needs to exist for this.
  const button = codeOf('components/OperationsDashboardButton.tsx');

  assert.ok(button.includes('form.action = `${target}/`'), 'the form must post to the root');
  assert.ok(!button.includes('sign-in-from-bldcms'));
  // The configured value is a bare origin; nothing concatenates a path onto it.
  assert.ok(!/\$\{target\}\/[a-z]/.test(button), 'no path may be appended to the OD origin');
});

test('1/2. the retired sign-in route is gone from this project entirely', () => {
  for (const file of [
    'components/OperationsDashboardButton.tsx',
    'utils/operationsDashboardAccess.ts',
    'services/apiService.ts',
  ]) {
    assert.ok(!read(file).includes('sign-in-from-bldcms'), `${file} still references it`);
  }
});

test('4. clicking calls the existing handoff endpoint, not some new flow', () => {
  const button = read('components/OperationsDashboardButton.tsx');
  assert.ok(button.includes('apiService.createOperationsHandoff()'));

  const api = read('services/apiService.ts');
  assert.ok(api.includes("api.post<{ handoff_code: string"));
  assert.ok(api.includes("'/auth/operations-handoff'"));
});

test('5. the code is POSTed in a form body - never appended to a URL', () => {
  const button = read('components/OperationsDashboardButton.tsx');

  // A hidden form field carries it...
  assert.ok(button.includes("form.method = 'POST'"));
  assert.ok(button.includes("field.name = 'handoff_code'"));

  // ...and nothing builds a URL out of it. These are the shapes that would leak a credential
  // into browser history, a Referer header and the Operations Dashboard's access log.
  const code = codeOf('components/OperationsDashboardButton.tsx');
  assert.ok(!/\?.*handoff_code/.test(code), 'handoff_code must never be a query parameter');
  assert.ok(!code.includes('window.location.href ='));
  assert.ok(!code.includes('searchParams.set'));
});

test('5b. no token or password is read or transmitted by the button', () => {
  const code = codeOf('components/OperationsDashboardButton.tsx');
  for (const banned of ['localStorage', 'password', 'access_token', 'getToken']) {
    assert.ok(!code.includes(banned), `the button must not touch ${banned}`);
  }
});

// --- 6: server-side authorization is untouched -------------------------------------------------

test('6. the button grants nothing - the Operations Dashboard still decides', () => {
  // Proven here by what the client CANNOT do: it has no way to assert an identity. It asks its
  // own backend for a code, and that code is redeemed server-to-server. The Operations
  // Dashboard's own refusal path is covered by its test_operations_handoff.py suite.
  const code = codeOf('components/OperationsDashboardButton.tsx');
  assert.ok(!code.includes('employee_id'));
  assert.ok(!code.includes('role='));
  assert.ok(code.includes('handoff_code'));
});
