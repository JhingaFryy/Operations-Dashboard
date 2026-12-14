// Minimal ambient declarations for Node's built-in test runner. This deployment has no network
// access to install @types/node (or a browser test runner), and these suites only need `test` and
// `assert.equal/ok/deepEqual`.
declare module 'node:test' {
  export function test(name: string, fn: () => void | Promise<void>): void;
  export function describe(name: string, fn: () => void): void;
  export function it(name: string, fn: () => void | Promise<void>): void;
}
declare module 'node:assert/strict' {
  interface Assert {
    (value: unknown, message?: string): void;
    equal(actual: unknown, expected: unknown, message?: string): void;
    notEqual(actual: unknown, expected: unknown, message?: string): void;
    deepEqual(actual: unknown, expected: unknown, message?: string): void;
    ok(value: unknown, message?: string): void;
    match(value: string, regexp: RegExp, message?: string): void;
  }
  const assert: Assert;
  export default assert;
}

// Source-level assertions (e.g. "the button is wired into the page /dashboard renders") need to
// read files, so the same minimal-shim approach is extended to the two modules that requires.
declare module 'node:fs' {
  export function readFileSync(path: string, encoding: string): string;
}
declare module 'node:path' {
  export function join(...parts: string[]): string;
}

declare const process: {
  env: Record<string, string | undefined>;
  cwd(): string;
};
