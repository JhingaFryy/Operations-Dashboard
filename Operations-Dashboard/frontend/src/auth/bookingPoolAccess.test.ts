import { expect, it } from 'vitest'
import { canReadBookingPool, canRouteBookings } from './permissions'
import type { CurrentUser } from '../types'

it('server grants pool visibility without granting routing', () => {
  const user = { role: 'Supervisor', permissions: {}, capabilities: { can_read_booking_pool: true } } as unknown as CurrentUser
  expect(canReadBookingPool(user)).toBe(true)
  expect(canRouteBookings(user)).toBe(false)
  user.capabilities.can_read_booking_pool = false
  expect(canReadBookingPool(user)).toBe(false)
})
