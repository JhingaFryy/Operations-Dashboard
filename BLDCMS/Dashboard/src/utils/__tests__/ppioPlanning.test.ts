import assert from 'node:assert/strict';
import { test } from 'node:test';

import { canOpenOperationsDashboard } from '../operationsDashboardAccess.js';
import {
  PLANNING_NAV_PATHS,
  canPlanSchedules,
  canUseWebDashboard,
  isPlanningUser,
  presentationRole,
  visibleNavItems
} from '../sectionCapability.js';

// What GET /auth/me returns for the two PPIO roles - identical capabilities (decision D1).
const PPIO_CAPS = {
  can_perform_checksheet_work: false, is_planning_section: true, is_ppio_member: true,
  can_use_web_dashboard: true, can_plan_schedules: true, can_open_operations_dashboard: true
};
const ppioTech = { role: 'Technician', capabilities: PPIO_CAPS };
const ppioSup = { role: 'Supervisor', capabilities: PPIO_CAPS };
const shiftTech = {
  role: 'Technician',
  capabilities: { can_perform_checksheet_work: true, is_planning_section: false, is_ppio_member: false,
                  can_use_web_dashboard: false, can_plan_schedules: false, can_open_operations_dashboard: false }
};

test('a server-admitted PPIO Technician is presented exactly like a PPIO Supervisor', () => {
  assert.equal(presentationRole('Technician', ppioTech), 'Supervisor');
  assert.equal(presentationRole('Supervisor', ppioSup), 'Supervisor');
  assert.equal(canUseWebDashboard('Technician', ppioTech), true);
  assert.equal(isPlanningUser(ppioTech), isPlanningUser(ppioSup));
  assert.equal(canPlanSchedules(ppioTech), true);
  // The button reads the PRESENTED role, which is Supervisor for an admitted PPIO Technician.
  assert.equal(canOpenOperationsDashboard({ role: presentationRole('Technician', ppioTech) } as never), true);
});

test('every other Technician is unchanged: refused the web Dashboard and the Operations Dashboard', () => {
  assert.equal(presentationRole('Technician', shiftTech), 'Technician');
  assert.equal(canUseWebDashboard('Technician', shiftTech), false);
  assert.equal(canUseWebDashboard('Technician', { role: 'Technician' }), false); // older backend: no caps
  assert.equal(canOpenOperationsDashboard({ role: presentationRole('Technician', shiftTech) } as never), false);
  assert.equal(canPlanSchedules(shiftTech), false);
});

test('presentation needs BOTH server flags; a partial payload never promotes', () => {
  assert.equal(presentationRole('Technician', { capabilities: { is_ppio_member: true } }), 'Technician');
  assert.equal(presentationRole('Technician', { capabilities: { can_use_web_dashboard: true } }), 'Technician');
});

test('non-Technician roles keep their behaviour', () => {
  assert.equal(presentationRole('Admin', {}), 'Admin');
  assert.equal(canUseWebDashboard('Supervisor', {}), true);
  assert.equal(canOpenOperationsDashboard({ role: 'Supervisor' } as never), true);
});

test('Schedule Planning: in the planner allow-list, hidden from maintenance Supervisors', () => {
  assert.ok(PLANNING_NAV_PATHS.includes('/schedule-planning'));
  const nav = [
    { label: 'Dashboard', path: '/dashboard', adminOnly: false },
    { label: 'Schedule Planning', path: '/schedule-planning', adminOnly: true }
  ];
  assert.deepEqual(visibleNavItems(nav, ppioTech).map((i) => i.path), ['/dashboard', '/schedule-planning']);
  const m2 = { role: 'Supervisor', capabilities: { can_perform_checksheet_work: true, is_planning_section: false } };
  assert.deepEqual(visibleNavItems(nav, m2).map((i) => i.path), ['/dashboard']);
  assert.deepEqual(visibleNavItems(nav, { role: 'Admin' }).map((i) => i.path), ['/dashboard', '/schedule-planning']);
});
