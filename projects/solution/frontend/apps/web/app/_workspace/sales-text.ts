/** Project-neutral, exact and non-relative Sales timestamps. */
import type { SalesText } from '@reforms-crm/ui';

/**
 * No wall-clock assumptions, inferred timezone or guessed business calendar:
 * the Django source supplies dates; we show the exact UTC instant/date.
 */
export const salesReadText: SalesText = {
  when(iso) {
    const instant = new Date(iso);
    return Number.isFinite(instant.valueOf())
      ? `${instant.toISOString().replace('T', ' ').slice(0, 16)} UTC`
      : 'Time unavailable';
  },
  day(day) { return day ?? 'Not set'; },
};
