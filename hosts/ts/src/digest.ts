// Digest times by a zone's clock (32 §3). Pure, so `npm test` can run it without a Worker.

const HOUR = 3_600_000;

function zoneFormat(zone: string): Intl.DateTimeFormat | null {
  try {
    return new Intl.DateTimeFormat("en-US", {
      timeZone: zone, hourCycle: "h23", year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric", second: "numeric",
    });
  } catch {
    return null;
  }
}

export const zoneKnown = (zone: string) => zoneFormat(zone) !== null;

/** The wall clock of `zone` at `t`, as if it were UTC: [ms, year, month, day, hour]. */
function wall(fmt: Intl.DateTimeFormat, t: number): number[] {
  const p: Record<string, number> = {};
  for (const x of fmt.formatToParts(new Date(t))) if (x.type !== "literal") p[x.type] = Number(x.value);
  const hour = p.hour === 24 ? 0 : p.hour;
  return [Date.UTC(p.year, p.month - 1, p.day, hour, p.minute, p.second), p.year, p.month, p.day, hour];
}

/** 32 §3: the first digest time after `after` (ms), by the clock of `zone`. An hour that a change of
 *  clocks skips is skipped; one that comes twice counts once, the first time. */
export function nextDigest(times: string[], zone: string, after: number): number | null {
  const fmt = zoneFormat(zone || "UTC");
  if (!fmt || !times.length) return null;
  const [, y, mo, d] = wall(fmt, after);
  let best: number | null = null;
  for (let day = -1; day <= 2; day++) {
    for (const hhmm of times) {
      const hour = Number(hhmm.slice(0, 2));
      const asUtc = Date.UTC(y, mo - 1, d + day, hour);
      // the offsets either side of the hour; a time that comes twice fits both, and counts as the first
      let first: number | null = null;
      for (const probe of [asUtc - 12 * HOUR, asUtc + 12 * HOUR]) {
        const off = Math.round((wall(fmt, probe)[0] - Math.floor(probe / 1000) * 1000) / 60000) * 60000;
        const t = asUtc - off;
        if (wall(fmt, t)[0] !== asUtc) continue; // skipped by a change of clocks
        if (first === null || t < first) first = t;
      }
      if (first !== null && first > after && (best === null || first < best)) best = first;
    }
  }
  return best;
}
