import { test } from 'node:test';
import assert from 'node:assert/strict';
import { checksheetTabs } from '../checksheetTabs.js';
test('section tabs enforce Shift, maintenance, PPIO and Admin matrix', () => {
  assert.deepEqual(checksheetTabs({role:'Supervisor',section_id:18,section_code:'SHIFT'}), ['tbta']);
  assert.deepEqual(checksheetTabs({role:'Supervisor',section_id:8,section_code:'M2-HR'}), ['minor','major']);
  assert.deepEqual(checksheetTabs({role:'Supervisor',section_id:1,capabilities:{is_planning_section:true}}), ['minor','major','tbta','all']);
  assert.deepEqual(checksheetTabs({role:'Admin'}), ['minor','major','tbta','all']);
  assert.deepEqual(checksheetTabs({role:'Supervisor'}), []);
});
