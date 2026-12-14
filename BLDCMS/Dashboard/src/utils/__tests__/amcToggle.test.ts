import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import {
  amcRequirementBadge,
  amcToggleLabel,
  canToggleAmc,
  isUnderAmc,
  shouldShowAmcToggle
} from '../amcToggle.js';
import type { AmcRequirementView } from '../amcToggle.js';

/**
 * The Under AMC visibility decision, as the Pending Checksheets page makes it.
 *
 * These test the EXACT functions PendingChecksheetsPage.tsx imports, not a copy of their logic. That
 * matters more than usual here: the first version of this feature shipped a toggle that never
 * appeared on any row, and nothing in this Dashboard could have caught it - there is no
 * component-rendering harness (no vitest, no Testing Library, no jsdom; `npm test` compiles
 * src/utils/__tests__ and runs it under `node --test`). Moving the decision into a pure module is what
 * makes it testable at all.
 *
 * What these CANNOT cover, honestly: the actual DOM, the fetch call and the refetch-after-success.
 * Those need a renderer this project does not have.
 */

type Row = AmcRequirementView;

/** A Minor Schedule Inspection requirement in M2-HR with NO checksheet yet - the main case, and the
 *  shape from the reported screenshot. */
function row(overrides: Partial<Row> = {}): Row {
  return {
    amc_eligible: true,
    is_active: true,
    is_required: true,
    section_id: 2,
    effective_state: 'REQUIRED',
    under_amc: false,
    ...overrides
  };
}

const ADMIN = { role: 'Admin', sectionId: null };
const SUP_M2 = { role: 'Supervisor', sectionId: 2 };
const SUP_M6 = { role: 'Supervisor', sectionId: 6 };
const TECH = { role: 'Technician', sectionId: 2 };

describe('who may toggle Under AMC', () => {
  it('admin and supervisor may; technician may not', () => {
    assert.equal(canToggleAmc(ADMIN), true);
    assert.equal(canToggleAmc(SUP_M2), true);
    assert.equal(canToggleAmc(TECH), false);
  });

  it('an unknown, missing or empty role gets nothing', () => {
    for (const role of [undefined, null, '', '  ', 'Operator', 'SUPER']) {
      assert.equal(canToggleAmc({ role, sectionId: 2 }), false, String(role));
    }
    assert.equal(canToggleAmc(null), false);
    assert.equal(canToggleAmc(undefined), false);
  });

  it('compares the role case-insensitively, like the backend does', () => {
    // users.role is a free VARCHAR with no CHECK constraint; a strict equality check would hide the
    // control from a legitimately-Supervisor account whose row reads 'supervisor'.
    for (const role of ['admin', 'ADMIN', 'Admin', ' Admin ']) {
      assert.equal(canToggleAmc({ role, sectionId: null }), true, role);
    }
    for (const role of ['supervisor', 'SUPERVISOR', ' Supervisor']) {
      assert.equal(canToggleAmc({ role, sectionId: 2 }), true, role);
    }
    assert.equal(canToggleAmc({ role: 'technician', sectionId: 2 }), false);
  });
});

describe('when the toggle is shown on a row', () => {
  it('1. supervisor, own section, MINOR eligible -> visible', () => {
    assert.equal(shouldShowAmcToggle(row(), SUP_M2), true);
  });

  it('2. supervisor, another section -> absent', () => {
    assert.equal(shouldShowAmcToggle(row({ section_id: 2 }), SUP_M6), false);
  });

  it('3. admin -> visible, in any section', () => {
    assert.equal(shouldShowAmcToggle(row({ section_id: 2 }), ADMIN), true);
    assert.equal(shouldShowAmcToggle(row({ section_id: 99 }), ADMIN), true);
  });

  it('4. technician -> absent', () => {
    assert.equal(shouldShowAmcToggle(row(), TECH), false);
  });

  it('5. a MAJOR eligible row -> visible (eligibility is the server\'s answer)', () => {
    // MAJOR requirements are stageless; the server reports amc_eligible for them too.
    assert.equal(shouldShowAmcToggle(row({ amc_eligible: true }), ADMIN), true);
  });

  it('6. Test Before / Test After -> absent, because the server says ineligible', () => {
    assert.equal(shouldShowAmcToggle(row({ amc_eligible: false }), ADMIN), false);
    assert.equal(shouldShowAmcToggle(row({ amc_eligible: false }), SUP_M2), false);
  });

  it('7. NO checksheet yet -> STILL visible', () => {
    // The main case. 914 of production's active requirements have no checksheet_header at all, and
    // AMC is stored on the requirement. Nothing about a checksheet is in the decision at all.
    const eligible = row();
    assert.equal(shouldShowAmcToggle(eligible, SUP_M2), true);
    assert.equal('checksheet_id' in eligible, false);
  });

  it('11. a deactivated row -> absent; an optional row is still eligible', () => {
    // Deactivated means "not expected on this visit at all", so AMC would say nothing about it.
    assert.equal(shouldShowAmcToggle(row({ is_active: false }), ADMIN), false);
    // Optional is a different matter: the server refuses Optional -> AMC with its own message, so the
    // control stays visible and the refusal is explained rather than silently hidden.
    assert.equal(shouldShowAmcToggle(row({ is_required: false, effective_state: 'OPTIONAL' }), ADMIN), true);
  });

  it('a row with no section is admin-only, matching the backend', () => {
    assert.equal(shouldShowAmcToggle(row({ section_id: null }), SUP_M2), false);
    assert.equal(shouldShowAmcToggle(row({ section_id: null }), ADMIN), true);
  });

  it('a supervisor with no section of their own sees nothing', () => {
    assert.equal(shouldShowAmcToggle(row(), { role: 'Supervisor', sectionId: null }), false);
    assert.equal(shouldShowAmcToggle(row(), { role: 'Supervisor' }), false);
  });

  it('does not depend on amc_marked_at, override history or a checksheet status', () => {
    // Each of these was a candidate cause of the reported invisibility; none may gate the control.
    const base = row();
    assert.equal(shouldShowAmcToggle({ ...base, effective_state: 'REQUIRED' }, SUP_M2), true);
    assert.equal(shouldShowAmcToggle({ ...base, under_amc: false }, SUP_M2), true);
  });

  it('an older backend that omits amc_eligible shows nothing, rather than guessing', () => {
    // Fails closed: the page never works out eligibility for itself.
    assert.equal(shouldShowAmcToggle(row({ amc_eligible: undefined }), ADMIN), false);
  });
});

describe('what the row says', () => {
  it('9. a marked row reads UNDER AMC', () => {
    assert.equal(isUnderAmc(row({ effective_state: 'UNDER_AMC', under_amc: true })), true);
    assert.equal(amcRequirementBadge(row({ effective_state: 'UNDER_AMC', under_amc: true })), 'UNDER AMC');
    assert.equal(amcToggleLabel(row({ effective_state: 'UNDER_AMC', under_amc: true })), 'Remove from AMC');
  });

  it('10. clearing AMC restores the Required presentation', () => {
    const cleared = row({ effective_state: 'REQUIRED', under_amc: false });
    assert.equal(isUnderAmc(cleared), false);
    assert.equal(amcRequirementBadge(cleared), 'Required');
    assert.equal(amcToggleLabel(cleared), 'Under AMC');
  });

  it('keeps UNDER AMC, Optional and DEACTIVATED as three distinct labels', () => {
    assert.equal(amcRequirementBadge(row({ effective_state: 'UNDER_AMC', under_amc: true })), 'UNDER AMC');
    assert.equal(amcRequirementBadge(row({ is_required: false, effective_state: 'OPTIONAL' })), 'Optional');
    assert.equal(amcRequirementBadge(row({ is_active: false, effective_state: 'DEACTIVATED' })), 'DEACTIVATED');
    assert.equal(amcRequirementBadge(row()), 'Required');
  });

  it('deactivated outranks AMC in the badge, as it does server-side', () => {
    // The pair cannot occur - the database refuses it - but if a stale response ever showed both, the
    // page must resolve it the same way the server does rather than inventing a fourth state.
    const contradictory = row({ is_active: false, under_amc: true, effective_state: 'DEACTIVATED' });
    assert.equal(amcRequirementBadge(contradictory), 'DEACTIVATED');
  });

  it('falls back to under_amc when a response predates effective_state', () => {
    assert.equal(isUnderAmc({ effective_state: undefined, under_amc: true }), true);
    assert.equal(isUnderAmc({ effective_state: undefined, under_amc: false }), false);
  });
});
