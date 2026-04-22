import type { Metadata } from 'next';

export const metadata: Metadata = {
  title: 'Daymark',
};

export default function HomePage() {
  return (
    <main className="flex min-h-screen items-center justify-center p-8">
      <h1 className="text-4xl font-semibold tracking-tight">Daymark</h1>
    </main>
  );
}
