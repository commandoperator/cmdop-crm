import { useId, useState } from 'react';
import { Button, DatePicker, Input, Label } from '@djangocfg/ui-core/components';

// One way to name a day, for a follow-up override and a snooze. The person picks a quick choice,
// types a phrase ("tomorrow", "in 2 weeks", "in March", "after the holidays") or picks a day in the calendar. The
// component reads no clock: the host passes today (and, when the deployment has one, the day the holidays end).

const MONTHS = ['january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october', 'november', 'december'];
const DAYS = ['sunday', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday'];
const NUMBERS: Record<string, number> = { a: 1, an: 1, one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10, eleven: 11, twelve: 12 };

const fromIso = (iso: string) => { const [y, m, d] = iso.split('-').map(Number); return new Date(Date.UTC(y!, m! - 1, d!)); };
const toIso = (day: Date) => day.toISOString().slice(0, 10);
const addDays = (day: Date, n: number) => new Date(day.getTime() + n * 86_400_000);
/** The same day n months on, clamped to the month's end (31 Jan + 1 month = 28 or 29 Feb). */
function addMonths(day: Date, n: number) {
  const first = new Date(Date.UTC(day.getUTCFullYear(), day.getUTCMonth() + n, 1));
  const last = new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth() + 1, 0)).getUTCDate();
  return new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth(), Math.min(day.getUTCDate(), last)));
}
const monthOf = (word: string) => MONTHS.findIndex((name) => word.length >= 3 && name.startsWith(word));

/** A day as the person reads it: "Fri 2 Jan", with the year only when it is not today's year. */
export function dayText(iso: string, today: string): string {
  const day = fromIso(iso);
  const name = DAYS[day.getUTCDay()]!.slice(0, 1).toUpperCase() + DAYS[day.getUTCDay()]!.slice(1, 3);
  const month = MONTHS[day.getUTCMonth()]!.slice(0, 1).toUpperCase() + MONTHS[day.getUTCMonth()]!.slice(1, 3);
  const year = day.getUTCFullYear() === fromIso(today).getUTCFullYear() ? '' : ` ${day.getUTCFullYear()}`;
  return `${name} ${day.getUTCDate()} ${month}${year}`;
}

/**
 * A typed phrase as a day after today, or null when it names none. `today` and `holidaysEnd` are ISO days. Knows:
 * today, tomorrow; in N days/weeks/months ("in a week", "in two weeks"); next week (Monday), next month (the 1st);
 * a weekday ("friday", "next friday": the next one after today); a month ("in March", "march": its 1st, next year
 * once this one's has passed); a day of a month ("2 March", "March 2", "2 Mar 2027"); an ISO day; "after the
 * holidays" when the deployment set the day they end. A day already past is no answer.
 */
export function parseWhen(text: string, today: string, holidaysEnd?: string): string | null {
  const phrase = text.trim().toLowerCase().replace(/\s+/g, ' ').replace(/^(on|by|until) /, '');
  const now = fromIso(today);
  const after = (day: Date | null) => (day && day.getTime() > now.getTime() ? toIso(day) : null);
  if (!phrase) return null;
  if (phrase === 'today') return today;
  if (phrase === 'tomorrow') return toIso(addDays(now, 1));
  if (/^after (the )?(holidays|new year)$/.test(phrase)) return holidaysEnd ? after(fromIso(holidaysEnd)) : null;
  if (phrase === 'next week') return toIso(addDays(now, ((8 - now.getUTCDay()) % 7) || 7));
  if (phrase === 'next month') return toIso(new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() + 1, 1)));
  const span = /^in (\d{1,3}|[a-z]+) (day|week|month)s?$/.exec(phrase);
  if (span) {
    const n = /^\d+$/.test(span[1]!) ? Number(span[1]) : NUMBERS[span[1]!];
    if (!n) return null;
    return after(span[2] === 'month' ? addMonths(now, n) : addDays(now, span[2] === 'week' ? n * 7 : n));
  }
  const weekday = /^(next )?([a-z]+)$/.exec(phrase);
  if (weekday && DAYS.some((d) => d.startsWith(weekday[2]!) && weekday[2]!.length >= 3)) {
    const target = DAYS.findIndex((d) => d.startsWith(weekday[2]!));
    return toIso(addDays(now, ((target - now.getUTCDay() + 7) % 7) || 7));
  }
  const month = /^(?:in |early )?([a-z]+)(?: (\d{4}))?$/.exec(phrase);
  if (month && monthOf(month[1]!) >= 0) {
    const m = monthOf(month[1]!);
    const year = month[2] ? Number(month[2]) : now.getUTCFullYear() + (m <= now.getUTCMonth() ? 1 : 0);
    return after(new Date(Date.UTC(year, m, 1)));
  }
  if (/^\d{4}-\d{2}-\d{2}$/.test(phrase)) {
    const day = fromIso(phrase);
    return toIso(day) === phrase ? after(day) : null;
  }
  const dated = /^(\d{1,2}) ([a-z]+)(?: (\d{4}))?$/.exec(phrase) ?? (() => {
    const swapped = /^([a-z]+) (\d{1,2})(?:,? (\d{4}))?$/.exec(phrase);
    return swapped ? [swapped[0], swapped[2], swapped[1], swapped[3]] as unknown as RegExpExecArray : null;
  })();
  if (dated && monthOf(dated[2]!) >= 0) {
    const m = monthOf(dated[2]!), d = Number(dated[1]);
    const make = (year: number) => { const day = new Date(Date.UTC(year, m, d)); return day.getUTCMonth() === m ? day : null; };
    if (dated[3]) return after(make(Number(dated[3])));
    const day = make(now.getUTCFullYear());
    if (!day) return null;
    return day.getTime() > now.getTime() ? toIso(day) : after(make(now.getUTCFullYear() + 1));
  }
  return null;
}

/** A quick choice the host offers: its words and its day. */
export type WhenChoice = Readonly<{ label: string; day: string }>;

export type WhenPickerProps = {
  /** The form's heading, e.g. "Follow up on" or "Snooze until". */
  title: string;
  /** The heading's level where the form sits (default 3, under a record's title). */
  level?: 2 | 3;
  /** Today as an ISO day, from the host's clock. */
  today: string;
  /** The day the deployment's holidays end, for "after the holidays". */
  holidaysEnd?: string;
  /** Quick choices in order, e.g. Tomorrow, Next week, After the holidays. */
  choices?: readonly WhenChoice[];
  /** The day already set, if any. */
  current?: string | null;
  /** The save button's words, e.g. "Set follow-up" or "Snooze". */
  action: string;
  busy?: boolean;
  onPick: (day: string) => void;
  /** Clear the day (e.g. "No follow-up"); absent when clearing is not offered. */
  clear?: Readonly<{ label: string; onClear: () => void }>;
  onCancel: () => void;
};

export function WhenPicker({ title, level = 3, today, holidaysEnd, choices = [], current = null, action, busy = false, onPick, clear, onCancel }: WhenPickerProps) {
  const ids = { title: useId(), phrase: useId(), echo: useId(), calendar: useId() };
  const [phrase, setPhrase] = useState('');
  const [picked, setPicked] = useState<string | null>(current);
  const typed = phrase.trim() ? parseWhen(phrase, today, holidaysEnd) : null;
  const day = phrase.trim() ? typed : picked;
  const choose = (iso: string) => { setPhrase(''); setPicked(iso); };
  return (
    <section className="v2-block v2-move" aria-labelledby={ids.title}>
      {level === 2 ? <h2 id={ids.title}>{title}</h2> : <h3 id={ids.title}>{title}</h3>}
      {choices.length > 0 ? (
        <div className="v2-move-actions" role="group" aria-label="Quick choices">
          {choices.map((choice) => (
            <Button key={choice.label} size="sm" variant={!phrase.trim() && picked === choice.day ? 'default' : 'outline'} disabled={busy}
              aria-pressed={!phrase.trim() && picked === choice.day} onClick={() => choose(choice.day)}>
              {choice.label}
            </Button>
          ))}
        </div>
      ) : null}
      <Label htmlFor={ids.phrase}>Or type when</Label>
      <Input id={ids.phrase} value={phrase} disabled={busy} aria-describedby={ids.echo} autoComplete="off"
        placeholder={holidaysEnd ? 'in 2 weeks, in March, after the holidays' : 'in 2 weeks, in March, next friday'}
        onChange={(event) => setPhrase(event.target.value)} />
      <p id={ids.echo} className="v2-quiet" aria-live="polite">
        {phrase.trim()
          ? typed ? `That is ${dayText(typed, today)}.` : 'Not a day I can read. Try "in 3 weeks" or "12 March", or pick one below.'
          : picked ? `${dayText(picked, today)}.` : 'No day picked yet.'}
      </p>
      <Label id={ids.calendar}>Or pick a day</Label>
      <div role="group" aria-labelledby={ids.calendar}>
        <DatePicker value={picked ? new Date(`${picked}T00:00:00`) : undefined} disabled={busy} placeholder="Pick a day"
          fromDate={new Date(`${today}T00:00:00`)}
          onChange={(date) => date && choose(`${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`)} />
      </div>
      <div className="v2-move-actions">
        <Button disabled={!day || busy} onClick={() => day && onPick(day)}>{busy ? 'Saving…' : day ? `${action}: ${dayText(day, today)}` : action}</Button>
        {clear ? <Button variant="ghost" disabled={busy} onClick={clear.onClear}>{clear.label}</Button> : null}
        <Button variant="ghost" disabled={busy} onClick={onCancel}>Cancel</Button>
      </div>
    </section>
  );
}
