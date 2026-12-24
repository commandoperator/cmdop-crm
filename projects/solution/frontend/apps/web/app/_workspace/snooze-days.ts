import type { WhenChoice } from '@reforms-crm/ui';

const iso = (day: Date) => `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, '0')}-${String(day.getDate()).padStart(2, '0')}`;

/**
 * The days Snooze offers. The server counts days in its own zone (UTC), so between midnight and morning it is still yesterday there, and its
 * "tomorrow" is the person's today. The words follow the person's calendar; where the server is already a day ahead, "Tomorrow" is not offered,
 * because the server takes only a day after its own.
 */
export function snoozeDays(serverToday: string, now: Date, parse: (words: string, today: string) => string | null): { today: string; choices: WhenChoice[] } {
  const local = iso(now);
  const today = local > serverToday ? local : serverToday;
  const choices = (local < serverToday ? ['Next week'] : ['Tomorrow', 'Next week'])
    .flatMap(label => { const day = parse(label.toLowerCase(), today); return day ? [{ label, day }] : []; });
  return { today, choices };
}
