/**
 * Formats an error caught from an API call into a plain, human-readable string safe to render
 * directly in JSX. FastAPI's 422 responses put a Pydantic validation error under `detail` as an
 * ARRAY of objects (`[{type, loc, msg, input, ctx, url}, ...]`), not a string - passing that
 * array straight into a React child (as `getErrorMessage()` used to, in
 * DigitalSignatureDialogV2.tsx) throws "Objects are not valid as a React child" and crashes the
 * surrounding component. This function is the one place that inspects the shape of `detail` and
 * always returns a string.
 */

interface PydanticValidationErrorItem {
  type?: string;
  loc?: Array<string | number>;
  msg?: string;
  input?: unknown;
}

// Human-readable labels for fields a supervisor might otherwise see as a raw Python/Pydantic
// identifier (e.g. "certificate_valid_to"). Deliberately only covers fields actually used in
// request bodies this app sends - falls back to a lightly cleaned-up version of the raw name for
// anything not listed here, rather than trying to anticipate every possible field.
const FIELD_LABELS: Record<string, string> = {
  certificate_subject: 'Certificate subject',
  certificate_issuer: 'Certificate issuer',
  certificate_serial_number: 'Certificate serial number',
  certificate_valid_from: 'Certificate valid-from date',
  certificate_valid_to: 'Certificate valid-to date',
  certificate_thumbprint: 'Certificate thumbprint',
  prepared_pdf_base64: 'Prepared document',
  document_digest_base64: 'Document digest',
  signed_cms_base64: 'Signed CMS payload',
  reserved_region_start: 'Signature placeholder position',
  reserved_region_end: 'Signature placeholder position',
  token_label: 'Token label',
};

function fieldLabel(loc: Array<string | number> | undefined): string {
  const fieldName = loc?.filter((part) => typeof part === 'string' && part !== 'body').pop();
  if (typeof fieldName !== 'string') return 'A field';
  return FIELD_LABELS[fieldName] ?? fieldName.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase());
}

function describeValidationItem(item: PydanticValidationErrorItem): string {
  const label = fieldLabel(item.loc);
  switch (item.type) {
    case 'missing':
      return `${label} is missing.`;
    case 'string_type':
    case 'string_too_short':
    case 'string_too_long':
      return `${label} was not in the expected format.`;
    case 'datetime_from_date_parsing':
    case 'datetime_parsing':
      return `${label} could not be read as a valid date.`;
    case 'int_parsing':
    case 'int_type':
      return `${label} was not a valid number.`;
    default:
      // Fall back to the server's own message, but prefix with the field label so it's still
      // clear which field the problem is about, and it's always a plain string either way.
      return item.msg ? `${label}: ${item.msg}` : `${label} is invalid.`;
  }
}

function isPydanticValidationErrorArray(value: unknown): value is PydanticValidationErrorItem[] {
  return Array.isArray(value) && value.length > 0 && value.every((item) => typeof item === 'object' && item !== null);
}

function responseOf(error: unknown): { status?: number; headers?: Record<string, unknown> } | undefined {
  if (typeof error !== 'object' || error === null || !('response' in error)) return undefined;
  return (error as { response?: { status?: number; headers?: Record<string, unknown> } }).response;
}

/**
 * Seconds a 429 response asked the client to wait (its Retry-After header), or null when the
 * error is not a 429. Absent/unparseable header on a 429 -> 30 (a conservative default).
 */
export function retryAfterSeconds(error: unknown): number | null {
  const response = responseOf(error);
  if (response?.status !== 429) return null;
  const raw = response.headers?.['retry-after'] ?? response.headers?.['Retry-After'];
  const seconds = typeof raw === 'string' || typeof raw === 'number' ? Number(raw) : NaN;
  return Number.isFinite(seconds) && seconds > 0 ? Math.ceil(seconds) : 30;
}

/** Who throttled a 429: 'local' = this backend, before forwarding anything; 'upstream' = eMudhra. */
export function rateLimitScope(error: unknown): 'local' | 'upstream' | null {
  const response = responseOf(error);
  if (response?.status !== 429) return null;
  const raw = response.headers?.['x-ratelimit-scope'] ?? response.headers?.['X-RateLimit-Scope'];
  return raw === 'local' || raw === 'upstream' ? raw : null;
}

/** User-facing wording for a 429: who is busy and how long to wait. */
export function rateLimitMessage(seconds: number, scope: 'local' | 'upstream' | null = null): string {
  const wait = seconds >= 90 ? `about ${Math.ceil(seconds / 60)} minutes` : `about ${seconds} seconds`;
  if (scope === 'upstream') {
    return `eMudhra's signing service is busy. Please wait ${wait} and try again.`;
  }
  return `Too many requests in a short time, so this one was not processed. Please wait ${wait} and try again.`;
}

export function getErrorMessage(error: unknown, fallback: string): string {
  const waitSeconds = retryAfterSeconds(error);
  if (waitSeconds !== null) return rateLimitMessage(waitSeconds, rateLimitScope(error));
  if (typeof error === 'object' && error !== null && 'response' in error) {
    const response = (error as { response?: { data?: { detail?: unknown } } }).response;
    const detail = response?.data?.detail;
    if (isPydanticValidationErrorArray(detail)) {
      return detail.map(describeValidationItem).join(' ');
    }
    if (typeof detail === 'string' && detail) {
      return detail;
    }
    // A structured refusal from the backend ({ code, message, ... }), e.g. EMPTY_MINOR_REQUIREMENT,
    // FIELD_TYPE_CHANGE_BLOCKED or the section-delete SOURCE_CONTROLLED_MINOR_TEMPLATE. Its message
    // explains the refusal far better than the generic fallback, and pulling the string out keeps
    // the React-child guarantee below intact.
    if (detail !== null && typeof detail === 'object' && !Array.isArray(detail)) {
      const message = (detail as { message?: unknown }).message;
      if (typeof message === 'string' && message) return message;
    }
    // Any other non-string, non-array detail shape (a number, an object without a usable message)
    // - still must never be returned as-is, since callers render this value directly as a React
    // child.
    if (detail !== undefined && detail !== null && typeof detail !== 'string') {
      return fallback;
    }
  }
  if (error instanceof Error && error.message) return error.message;
  return fallback;
}

/**
 * Asserts that a list endpoint actually returned a JSON array.
 *
 * Every `/admin/checksheet-applicability/`, `/templates/`, `/equipment/` and `/sections/` GET is
 * declared `response_model=list[...]` on the backend, so the only way a non-array reaches here is
 * that the response never came from the backend at all - the classic case being a reverse proxy
 * whose API `location` regex misses the path, so the SPA's own index.html is served with HTTP 200
 * and `Content-Type: text/html`. Passing that string on gave a bare "e.filter is not a function"
 * white screen; throwing here routes it into the page's existing error state with a message that
 * actually names the failing endpoint.
 *
 * Deliberately NOT a `|| []` fallback: silently rendering "no rows" would make a routing outage
 * look like an empty configuration, which is far more dangerous on this page than an error banner.
 */
export class ApiShapeError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'ApiShapeError';
    // Required so `instanceof` survives TypeScript's ES5 class-extends-builtin downlevelling.
    Object.setPrototypeOf(this, ApiShapeError.prototype);
  }
}

export function expectArray<T>(data: unknown, endpoint: string): T[] {
  if (Array.isArray(data)) {
    return data as T[];
  }
  const received = data === null ? 'null' : typeof data;
  throw new ApiShapeError(
    `${endpoint} did not return a JSON list (received ${received}). ` +
      'The API request was most likely served by the web server instead of the backend - ' +
      'check the reverse-proxy configuration for this path.'
  );
}

/**
 * Asserts that a response body is a JSON object carrying an array under `key`, and returns that
 * array's parent object with the key guaranteed to be an array.
 *
 * The Pending Checksheets endpoint returns a WRAPPER ({generated_at, bldcms_available, groups})
 * rather than a bare list, so `expectArray` above does not apply - but the same failure mode very
 * much does. When a reverse proxy misses the path it answers with the SPA's own index.html at
 * HTTP 200; `payload.groups` is then `undefined`, and `.map` on it throws the bare
 * "x is not a function" white screen this pattern exists to prevent.
 *
 * Deliberately NOT a `?? []` fallback: rendering "no pending checksheets" during a routing outage
 * would tell the shed there is no work to do.
 */
export function expectObjectWithArray<T extends object, K extends keyof T>(
  data: unknown,
  key: K,
  endpoint: string
): T {
  if (data === null || typeof data !== 'object' || Array.isArray(data)) {
    const received = data === null ? 'null' : Array.isArray(data) ? 'an array' : typeof data;
    throw new ApiShapeError(
      `${endpoint} did not return a JSON object (received ${received}). ` +
        'The API request was most likely served by the web server instead of the backend - ' +
        'check the reverse-proxy configuration for this path.'
    );
  }
  const value = (data as Record<string, unknown>)[key as string];
  if (!Array.isArray(value)) {
    throw new ApiShapeError(
      `${endpoint} returned a JSON object without a "${String(key)}" list ` +
        `(received ${value === undefined ? 'nothing' : typeof value}). ` +
        'The response did not come from the backend in the expected shape.'
    );
  }
  return data as T;
}
