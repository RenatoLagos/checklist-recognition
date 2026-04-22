import { NextResponse } from 'next/server';

// Ensure this route is always dynamic and never statically optimized.
// Healthchecks must reflect the live runtime, not a build-time snapshot.
export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

export function GET() {
  return NextResponse.json({ status: 'ok' }, { status: 200 });
}
