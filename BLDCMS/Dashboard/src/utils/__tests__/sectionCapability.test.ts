import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  PLANNING_NAV_PATHS,
  canPerformChecksheetWork,
  isPlanningUser,
  visibleNavItems
} from '../sectionCapability.js';

// The real sidebar definition, in the real order (AppLayout.tsx navItems).
const NAV = [
  { label: 'Dashboard', path: '/dashboard', adminOnly: false },
  { label: 'Users', path: '/users', adminOnly: true },
  { label: 'Sections', path: '/sections', adminOnly: true },
  { label: 'Locomotives', path: '/locomotives', adminOnly: false },
  { label: 'Equipment', path: '/equipment', adminOnly: false },
  { label: 'Templates', path: '/templates', adminOnly: false },
  { label: 'Minor Inspection Equipment', path: '/minor-inspection-equipment', adminOnly: true },
  { label: 'Template Fields', path: '/template-fields', adminOnly: true },
  { label: 'Template Applicability', path: '/template-applicability', adminOnly: true },
  { label: 'Section–Equipment Mapping', path: '/section-equipment-map', adminOnly: true },
  { label: 'Pending Checksheets', path: '/checksheet-applicability', adminOnly: false },
  { label: 'Checksheets', path: '/checksheets', adminOnly: false },
  { label: 'Shed Visits', path: '/shed-visit-history', adminOnly: false },
  { label: 'Reports', path: '/reports', adminOnly: false },
  { label: 'Settings', path: '/settings', adminOnly: false },
  { label: 'System Health', path: '/system-health', adminOnly: true },
  { label: 'Activity Timeline', path: '/activity-timeline', adminOnly: true }
];

const planner = {
  role: 'Supervisor',
  capabilities: { can_perform_checksheet_work: false, is_planning_section: true }
};
const supervisor = {
  role: 'Supervisor',
  capabilities: { can_perform_checksheet_work: true, is_planning_section: false }
};
const admin = {
  role: 'Admin',
  capabilities: { can_perform_checksheet_work: true, is_planning_section: false }
};

// ===============================================================================================
// The PPIO sidebar, exactly as specified.
// ===============================================================================================

test('a planning account sees the planning pages and read-only Checksheets', () => {
  assert.deepEqual(visibleNavItems(NAV, planner).map((i) => i.label), [
    'Dashboard',
    'Pending Checksheets',
    'Checksheets',
    'Shed Visits',
    'Reports',
    'Settings'
  ]);
});

test('a planning account sees NONE of the maintenance pages', () => {
  const shown = new Set(visibleNavItems(NAV, planner).map((i) => i.path));
  for (const hidden of [
    '/equipment',
    '/templates',
    '/locomotives',
    '/template-fields',
    '/template-applicability',
    '/section-equipment-map',
    '/minor-inspection-equipment',
    '/sections',
    '/system-health',
    '/activity-timeline'
  ]) {
    assert.equal(shown.has(hidden), false, `${hidden} was visible to a planner`);
  }
});

test('the Admin-only Users page is offered to Admin only - never to a planner or a maintenance Supervisor', () => {
  const usersItem = NAV.find((i) => i.path === '/users')!;
  assert.equal(usersItem.adminOnly, true);
  assert.equal(visibleNavItems(NAV, planner).some((i) => i.path === '/users'), false);
  assert.equal(visibleNavItems(NAV, { role: 'Admin' }).some((i) => i.path === '/users'), true);
  assert.equal(visibleNavItems(NAV, supervisor).some((i) => i.path === '/users'), false);
});

test('the planning allow-list is an ALLOW-list, so a new page is hidden by default', () => {
  const withNewPage = [...NAV, { label: 'Brand New Thing', path: '/brand-new', adminOnly: false }];
  assert.equal(
    visibleNavItems(withNewPage, planner).some((i) => i.path === '/brand-new'),
    false,
    'a page added later appeared for planners without anyone deciding it should'
  );
  // And it does appear for a maintenance Supervisor, as an un-restricted page always has.
  assert.equal(visibleNavItems(withNewPage, supervisor).some((i) => i.path === '/brand-new'), true);
});

test('the allow-list covers every planning path and nothing else', () => {
  assert.deepEqual([...PLANNING_NAV_PATHS].sort(), [
    '/checksheet-applicability',
    '/checksheets',
    '/dashboard',
    '/reports',
    '/schedule-planning',
    '/settings',
    '/shed-visit-history'
  ]);
});

// ===============================================================================================
// Existing accounts keep exactly what they had.
// ===============================================================================================

test('a maintenance Supervisor sees precisely what it saw before', () => {
  assert.deepEqual(
    visibleNavItems(NAV, supervisor).map((i) => i.label),
    NAV.filter((i) => !i.adminOnly).map((i) => i.label)
  );
});

test('an Admin still sees everything', () => {
  assert.equal(visibleNavItems(NAV, admin).length, NAV.length);
});

test('a user with no capabilities payload keeps the old behaviour', () => {
  // Version skew: an older backend sends no capabilities. Defaulting to "planner" would empty
  // the sidebar for the whole shed; defaulting to "maintenance" preserves today exactly.
  const legacy = { role: 'Supervisor' };
  assert.deepEqual(
    visibleNavItems(NAV, legacy).map((i) => i.label),
    NAV.filter((i) => !i.adminOnly).map((i) => i.label)
  );
  assert.equal(canPerformChecksheetWork(legacy), true);
  assert.equal(isPlanningUser(legacy), false);
});

test('a null user sees nothing and is not treated as a planner', () => {
  assert.deepEqual(visibleNavItems(NAV, null).map((i) => i.label),
    NAV.filter((i) => !i.adminOnly).map((i) => i.label));
  assert.equal(isPlanningUser(null), false);
});

// ===============================================================================================
// The capability readers.
// ===============================================================================================

test('the capability is read from the server, never from a section name', () => {
  // A user whose section is literally called PPIO but whom the server says may work is believed.
  // One rule, server-side; the browser does not get a vote.
  const odd = {
    role: 'Supervisor',
    section_name: 'PPIO',
    capabilities: { can_perform_checksheet_work: true }
  } as never;
  assert.equal(canPerformChecksheetWork(odd), true);
  assert.equal(isPlanningUser(odd), false);
});

test('is_planning_section is derived from the work flag when not sent explicitly', () => {
  assert.equal(isPlanningUser({ role: 'Supervisor', capabilities: { can_perform_checksheet_work: false } }), true);
  assert.equal(isPlanningUser({ role: 'Supervisor', capabilities: { can_perform_checksheet_work: true } }), false);
});

test('an explicit false work flag is respected even for an Admin role string', () => {
  // Defence in depth: the server decides, and a role string in the browser cannot override it.
  assert.equal(
    canPerformChecksheetWork({ role: 'Admin', capabilities: { can_perform_checksheet_work: false } }),
    false
  );
});
