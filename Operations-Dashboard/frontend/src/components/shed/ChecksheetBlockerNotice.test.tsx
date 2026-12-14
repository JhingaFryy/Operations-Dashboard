import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ChecksheetBlockerNotice } from './ChecksheetBlockerNotice'
import type { ChecksheetsIncompleteDetail } from '../../api/shedVisits'

describe('ChecksheetBlockerNotice - gate B3 (BL-DCMS migration 091)', () => {
  it('explains an invalidated Test After instead of showing a raw code', () => {
    const detail = {
      code: 'CHECKSHEETS_INCOMPLETE',
      message: 'Not every required checksheet is satisfied.',
      work_package_generated: true,
      checksheets_readable: true,
      total_required: 3,
      satisfied: 2,
      outstanding: 1,
      optional: 0,
      deactivated: 0,
      outstanding_entries: [
        { requirement_id: 9, section: 'SHIFT', label: 'TB / TA', template_name: 'TB / TA', stage: 'TEST_AFTER',
          maintenance_type: null, status: 'EVIDENCE_INVALIDATED', reason: 'TEST_AFTER_EVIDENCE_INVALIDATED' },
      ],
      outstanding_entries_truncated: false,
    } as unknown as ChecksheetsIncompleteDetail
    render(<ChecksheetBlockerNotice detail={detail} />)
    expect(screen.getByRole('alert')).toHaveTextContent(/Test After/)
    expect(screen.getByRole('alert')).toHaveTextContent(/Maintenance changed after submission/)
    expect(screen.getByRole('alert')).not.toHaveTextContent(/TEST_AFTER_EVIDENCE_INVALIDATED/)
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })
})
