// App-level client providers. Mounted once in app/layout.tsx.
//
// Responsibilities:
//   - Create a singleton `QueryClient` on the client side.
//   - Mount `QueryClientProvider` so every descendant can use React Query.
//   - Mount `<Toaster />` from sonner (D8) — one per app, at the root.
//
// IMPORTANT: The QueryClient is constructed inside useState so it is NOT
// shared across server renders of different users (Next.js app router can
// reuse module-level singletons across concurrent requests on the server).
// On the client, the lazy initializer runs exactly once per tab.

'use client';

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useState, type ReactNode } from 'react';
import { Toaster } from 'sonner';

function makeQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        // M3 has no real-time concerns. 30s staleTime avoids refetch storms
        // on tab focus for what is essentially a single-user CRUD app.
        staleTime: 30_000,
        // Default React Query behavior is fine; we keep refetchOnWindowFocus
        // ON so returning to a tab shows fresh data.
        retry: 1,
      },
      mutations: {
        retry: 0,
      },
    },
  });
}

export function Providers({ children }: { children: ReactNode }) {
  // Lazy init: one QueryClient per browser tab, never shared across SSR
  // requests. See https://tanstack.com/query/latest/docs/framework/react/guides/advanced-ssr
  const [queryClient] = useState(() => makeQueryClient());

  return (
    <QueryClientProvider client={queryClient}>
      {children}
      <Toaster richColors closeButton position="top-right" />
    </QueryClientProvider>
  );
}
