/**
 * Loads a page's filter lookups (sections, equipment, locomotives, users ...) INDEPENDENTLY.
 *
 * They used to go through one Promise.all, so a single refusal - a maintenance Supervisor's 403
 * on the user directory - discarded every lookup that had succeeded, and the page silently showed
 * empty Section / Equipment / Locomotive pickers. Here each request settles on its own: what
 * loaded is kept, what failed is named, and a request the caller skips (undefined) is neither.
 */
export type LookupRequests<T> = { [K in keyof T]?: (() => Promise<T[K]>) | undefined };

export interface LookupOutcome<T> {
  /** Only the lookups that succeeded. */
  results: Partial<T>;
  /** The lookups that were requested and failed, in request order. */
  failed: (keyof T)[];
}

export async function settleLookups<T extends Record<string, unknown>>(
  requests: LookupRequests<T>
): Promise<LookupOutcome<T>> {
  const keys = (Object.keys(requests) as (keyof T)[]).filter((key) => typeof requests[key] === 'function');
  const settled = await Promise.allSettled(keys.map((key) => (requests[key] as () => Promise<T[keyof T]>)()));
  const results: Partial<T> = {};
  const failed: (keyof T)[] = [];
  settled.forEach((outcome, index) => {
    const key = keys[index];
    if (outcome.status === 'fulfilled') results[key] = outcome.value;
    else failed.push(key);
  });
  return { results, failed };
}

/** "Sections and Equipment" / "Sections, Equipment and Locomotives" for a notice. */
export function describeFailedLookups(labels: string[]): string {
  if (labels.length <= 1) return labels.join('');
  return `${labels.slice(0, -1).join(', ')} and ${labels[labels.length - 1]}`;
}
