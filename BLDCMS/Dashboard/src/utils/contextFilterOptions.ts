// Checksheets page: locomotive filter options follow the page context (tab + "In shed now").
// Pure decisions, kept out of JSX so they can be tested with node:test.

/** A selected locomotive that is not among the new context's options is cleared. */
export function retainLocoSelection(current: string, options: readonly string[] | null | undefined): string {
  return current !== '' && !(options ?? []).includes(current) ? '' : current;
}

export interface ChecksheetFilterState {
  view: string;
  loco: string;
  others: readonly unknown[];   // every other filter value; '' / undefined / null = not set
}

/** TA/TB filtered by a locomotive and nothing else: an in-shed locomotive can be a valid option before any
 *  Test Before / Test After checksheet exists, so the empty table explains that rather than "no match". */
export function isTbtaLocoOnly({ view, loco, others }: ChecksheetFilterState): boolean {
  return view === 'tbta' && loco !== '' && others.every((v) => v === '' || v === undefined || v === null);
}

/** Only the newest of several in-flight requests may write its response. */
export function latestOnly() {
  let seq = 0;
  return { begin: () => ++seq, isCurrent: (token: number) => token === seq };
}
