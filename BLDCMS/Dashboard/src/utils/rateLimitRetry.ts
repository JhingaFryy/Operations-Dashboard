import { rateLimitScope, retryAfterSeconds } from './apiError.js';

/**
 * Repeats a call ONLY when this backend refused it locally before acting on it.
 *
 * The proof is the response itself: a 429 carrying `X-RateLimit-Scope: local` is produced by
 * BL-DCMS's own limiter BEFORE the request is forwarded anywhere (app/core/rate_limit.py), so the
 * refused attempt reached neither eMudhra nor any signing step - repeating it cannot duplicate work.
 * Everything else is handed straight back, never repeated:
 *  - a 429 from eMudhra itself (scope "upstream") - it reached the provider;
 *  - timeouts, network errors and 5xx - the outcome is unknown;
 *  - any prepare/complete call - callers must not route those through here at all.
 *
 * Bounded: at most `maxRetries` repeats, only for waits <= `maxWaitSeconds` (a longer wait is
 * returned to the caller instead of freezing the dialog), each wait = Retry-After plus a small
 * increasing backoff.
 */
// globalThis: this module is also compiled for Node's test runner, which has no DOM typings.
const defaultSleep = (ms: number) =>
  new Promise<void>((resolve) => (globalThis as unknown as { setTimeout: (cb: () => void, ms: number) => unknown }).setTimeout(resolve, ms));

export async function retryWhenRefusedLocally<T>(
  call: () => Promise<T>,
  options: { maxRetries?: number; maxWaitSeconds?: number; sleep?: (ms: number) => Promise<void> } = {}
): Promise<T> {
  const { maxRetries = 2, maxWaitSeconds = 15, sleep = defaultSleep } = options;
  for (let attempt = 0; ; attempt += 1) {
    try {
      return await call();
    } catch (error) {
      const wait = retryAfterSeconds(error);
      if (wait === null || rateLimitScope(error) !== 'local' || attempt >= maxRetries || wait > maxWaitSeconds) throw error;
      await sleep(wait * 1000 + 500 * (attempt + 1));
    }
  }
}
