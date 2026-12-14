/**
 * PPIO Phase 2D - optimistic scope token. Protected maintenance writes carry the scope version (active
 * work-package version) the page rendered; the server refuses a write against a since-revised scope
 * (409 SCOPE_CHANGED / "Schedule mismatch: ...") and saves nothing.
 */
export const SCOPE_HEADER = 'X-Expected-Scope-Version';

export function scopeHeaders(scopeVersion?: number | null): Record<string, string> | undefined {
  return scopeVersion ? { [SCOPE_HEADER]: String(scopeVersion) } : undefined;
}

/** Whether an API error means the visit's maintenance scope changed under the page (reload needed). */
export function isScopeConflict(err: unknown): boolean {
  const res = (err as { response?: { status?: number; data?: { detail?: unknown } } })?.response;
  if (!res || res.status !== 409) return false;
  const detail = res.data?.detail;
  if (detail && typeof detail === 'object' && (detail as { code?: string }).code === 'SCOPE_CHANGED') return true;
  const text = typeof detail === 'string' ? detail : (detail as { message?: string } | undefined)?.message;
  return typeof text === 'string' && text.startsWith('Schedule mismatch:');
}

export const SCOPE_CONFLICT_MESSAGE =
  "This locomotive's maintenance scope was revised by PPIO while this page was open. Nothing was saved - the page has been refreshed; review the current scope and try again.";
