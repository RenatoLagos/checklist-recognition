// Root route. v1 has no dashboard — /habits is the real home.
//
// We redirect server-side so the URL bar reflects the canonical path before
// the client renders anything. `next/navigation`'s `redirect()` throws a
// special Next internal error that the framework catches and converts to a
// 307 before any HTML is streamed.

import { redirect } from 'next/navigation';

export default function RootPage(): never {
  redirect('/habits');
}
