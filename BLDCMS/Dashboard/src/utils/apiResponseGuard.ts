/**
 * Rejects an "API response" that is actually the SPA's own index.html.
 *
 * WHAT HAPPENED. nginx proxies backend calls by naming their path prefixes in one shared regex
 * location; anything not named there falls through to `try_files $uri $uri/ /index.html`.
 * `/minor-inspection/` was never added to that list, so GET /minor-inspection/review was answered
 * with index.html - 304, text/html, ~549 bytes.
 *
 * axios treated that as a SUCCESS. `response.data` became an HTML string, so
 * `response.data?.visits ?? []` read `undefined` and produced an empty list, and
 * `unavailable_reason` read `undefined` and produced null. No exception, no error state: the page
 * concluded, from a 549-byte HTML document, that the shed had no Minor Inspection work. It looked
 * exactly like missing data for days, through several rounds of database and service
 * investigation that all came back clean - because the backend WAS clean.
 *
 * A JSON API must never silently accept HTML. This turns that case into a loud, accurate failure.
 */

/** What a guard needs from an axios response. */
export interface ApiResponseShape {
  contentType?: string | null;
  data?: unknown;
  url?: string | null;
  status?: number | null;
}

export const SPA_FALLBACK_MESSAGE =
  'The server answered this API request with the web page instead of data, which means the ' +
  'request never reached the backend. This is a routing/deployment fault, not missing data.';

function headerContentType(headers: unknown): string | null {
  if (!headers || typeof headers !== 'object') return null;
  const direct = (headers as Record<string, unknown>)['content-type']
    ?? (headers as Record<string, unknown>)['Content-Type'];
  return typeof direct === 'string' ? direct : null;
}

/** True when the body is an HTML document rather than data. */
export function looksLikeHtmlDocument(data: unknown): boolean {
  if (typeof data !== 'string') return false;
  const head = data.slice(0, 400).trimStart().toLowerCase();
  return head.startsWith('<!doctype html') || head.startsWith('<html') || head.includes('<head');
}

/**
 * Whether this response is the SPA fallback masquerading as an API answer.
 *
 * Keyed on the CONTENT TYPE first, because that is unambiguous and arrives even on a 304 with an
 * empty body. The body sniff is a second chance for a server that sends HTML without saying so.
 *
 * Deliberately narrow: a genuine non-JSON API response (a PDF download, `responseType: 'blob'`)
 * is NOT html and is left alone. Only `text/html` is rejected, because no endpoint in this API
 * returns an HTML document on purpose.
 */
export function isSpaFallbackResponse(response: ApiResponseShape): boolean {
  const contentType = (response.contentType ?? '').toLowerCase();
  if (contentType.includes('text/html')) return true;
  if (contentType.includes('json')) return false;
  return looksLikeHtmlDocument(response.data);
}

/** Reads the content type off an axios response's headers, whatever shape they arrive in. */
export function contentTypeOf(response: { headers?: unknown }): string | null {
  return headerContentType(response.headers);
}

/**
 * The message to raise for such a response. Names the path, because the fix is per-path: the
 * missing nginx prefix is what has to be added.
 */
export function spaFallbackError(url?: string | null): Error {
  const where = url ? ` (${url})` : '';
  return new Error(`${SPA_FALLBACK_MESSAGE}${where}`);
}
