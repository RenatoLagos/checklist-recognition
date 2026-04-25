import '@testing-library/jest-dom/vitest';
import { afterAll, afterEach } from 'vitest';
import { setupServer } from 'msw/node';
import { handlers } from '@/lib/api/__tests__/handlers';

// Radix UI primitives (Select, DropdownMenu, …) call PointerEvent APIs that
// jsdom doesn't implement. Stubbing these on the Element prototype lets the
// Radix Select trigger open in tests. Without them, opening the dropdown
// throws "hasPointerCapture is not a function" before user-event can click
// any option. These polyfills are no-ops in real browsers (unaffected paths)
// because the prototype already has the methods.
if (typeof window !== 'undefined') {
  if (!Element.prototype.hasPointerCapture) {
    Element.prototype.hasPointerCapture = () => false;
  }
  if (!Element.prototype.releasePointerCapture) {
    Element.prototype.releasePointerCapture = () => {};
  }
  if (!Element.prototype.setPointerCapture) {
    Element.prototype.setPointerCapture = () => {};
  }
  if (!Element.prototype.scrollIntoView) {
    Element.prototype.scrollIntoView = () => {};
  }
}

// jsdom 25 + Node 20 gotcha: jsdom's `window.location.origin === 'http://localhost'`
// but Node's global `Request` (undici) does NOT resolve relative URLs against
// any window — it requires absolute URLs. openapi-fetch is configured with
// `baseUrl: '/'` (D6: same-origin via Next rewrites), so in tests the URL
// it builds (`/api/v1/templates`) reaches `new Request(...)` and throws
// "Failed to parse URL". Patch the global Request constructor to resolve
// relative URLs against jsdom's origin. The patched constructor still
// produces real Request instances (preserving prototype chain), so MSW's
// FetchInterceptor — which is installed by `server.listen()` below —
// continues to intercept normally.
const ORIGIN = 'http://localhost';
const OriginalRequest = globalThis.Request;
const PatchedRequest = new Proxy(OriginalRequest, {
  construct(target, args: unknown[]) {
    const input = args[0];
    if (typeof input === 'string' && input.startsWith('/')) {
      return new target(`${ORIGIN}${input}`, args[1] as RequestInit | undefined);
    }
    return new target(...(args as ConstructorParameters<typeof Request>));
  },
});
globalThis.Request = PatchedRequest;

export const server = setupServer(...handlers);

// CRITICAL: start the MSW server SYNCHRONOUSLY at module load — NOT inside
// `beforeAll`. openapi-fetch (used by the api client) captures
// `globalThis.fetch` once at client-creation time, which happens during the
// test file's import phase. Vitest evaluates this setup file before
// importing the test file, so calling `server.listen()` here ensures MSW's
// fetchProxy has replaced `globalThis.fetch` BEFORE openapi-fetch grabs the
// reference. If we wait for `beforeAll`, the api client already holds the
// pre-MSW fetch and every request bypasses MSW (ECONNREFUSED 127.0.0.1:80).
server.listen({ onUnhandledRequest: 'error' });

afterEach(() => server.resetHandlers());
afterAll(() => server.close());
