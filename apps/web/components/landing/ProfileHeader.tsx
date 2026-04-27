// ProfileHeader — the top band of the landing page (M10).
//
// What it surfaces:
//   - Avatar (img if `avatar_url`; otherwise a circle with the user's
//     initials extracted from `display_name`)
//   - display_name (rendered as the page H1)
//   - bio (free-form short description; rendered muted under the name)
//   - Four global-stat chips: total challenges, completed, in progress,
//     best streak ever
//
// Pure presentational — receives the parsed `Profile` + `GlobalStats`
// blocks from the landing payload. No data fetching here; the page wires
// the hook and passes the slices in.
//
// Avatar rendering: `next/image` is the project default for actual <img>
// tags (the Next ESLint plugin enforces it). Avatar URLs may be absolute
// (uploaded image hosts) or relative (local placeholder paths); we render
// the avatar with `next/image` and the `unoptimized` flag so the URL is
// not run through Next's image optimizer, which would require allow-listing
// each external host in `next.config.mjs`. This is fine for an avatar that
// is, at most, 64×64 px.

import Image from 'next/image';

import { Card, CardContent } from '@/components/ui/card';
import type { GlobalStats, Profile } from '@/lib/schemas/landing';

type Props = {
  profile: Profile;
  stats: GlobalStats;
};

/**
 * Build "RL"-style initials from a display name. Picks the first letter of
 * the first word and the first letter of the last word; falls back to "U"
 * (User) when the name is empty after trimming. Capped at 2 chars so the
 * avatar circle stays readable.
 */
function getInitials(displayName: string): string {
  const trimmed = displayName.trim();
  if (trimmed.length === 0) return 'U';

  const words = trimmed.split(/\s+/).filter(Boolean);
  if (words.length === 1) {
    const word = words[0];
    return word.slice(0, 2).toUpperCase();
  }

  const first = words[0]?.charAt(0) ?? '';
  const last = words[words.length - 1]?.charAt(0) ?? '';
  return `${first}${last}`.toUpperCase();
}

function StatChip({ label, value }: { label: string; value: number }) {
  return (
    <div className="flex flex-col items-start gap-0.5 rounded-lg bg-muted/50 px-3 py-2 ring-1 ring-foreground/5">
      <span className="text-xs uppercase tracking-wide text-muted-foreground">
        {label}
      </span>
      <span className="font-heading text-2xl font-semibold leading-none tabular-nums">
        {value}
      </span>
    </div>
  );
}

export function ProfileHeader({ profile, stats }: Props) {
  const initials = getInitials(profile.display_name);

  return (
    <Card>
      <CardContent className="flex flex-col gap-6 py-6 sm:flex-row sm:items-center">
        <div className="flex items-center gap-4">
          {profile.avatar_url ? (
            <Image
              src={profile.avatar_url}
              alt={`${profile.display_name} avatar`}
              width={64}
              height={64}
              unoptimized
              className="size-16 rounded-full object-cover ring-1 ring-foreground/10"
            />
          ) : (
            <div
              aria-hidden
              className="flex size-16 items-center justify-center rounded-full bg-muted font-heading text-lg font-medium text-muted-foreground ring-1 ring-foreground/10"
            >
              {initials}
            </div>
          )}
          <div className="min-w-0">
            <h1 className="truncate font-heading text-2xl font-semibold tracking-tight">
              {profile.display_name}
            </h1>
            {profile.bio ? (
              <p className="truncate text-sm text-muted-foreground">
                {profile.bio}
              </p>
            ) : (
              <p className="text-sm italic text-muted-foreground/70">
                No bio yet
              </p>
            )}
          </div>
        </div>

        <div className="grid flex-1 grid-cols-2 gap-2 sm:grid-cols-4">
          <StatChip label="Challenges" value={stats.total_challenges} />
          <StatChip label="Completed" value={stats.completed_count} />
          <StatChip label="In progress" value={stats.in_progress_count} />
          <StatChip label="Best streak" value={stats.best_streak_ever} />
        </div>
      </CardContent>
    </Card>
  );
}
