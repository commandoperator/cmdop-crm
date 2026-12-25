import type { CallDetail as DetailView, CallRow as RowView, CallState } from '@reforms-crm/ui';
import type { CallDetail } from '../_lib/api/generated/models/callDetail.zod';
import type { CallRow } from '../_lib/api/generated/models/callRow.zod';

/** Django's answers as the Calls screen shows them. The words of time are the reader's own; `now` and the zone are passed in. */
type Clock = Readonly<{ now: Date; locale?: string; timeZone?: string }>;

const dayKey = (at: Date, clock: Clock) => new Intl.DateTimeFormat('en-CA', { timeZone: clock.timeZone, year: 'numeric', month: '2-digit', day: '2-digit' }).format(at);
const time = (at: Date, clock: Clock) => new Intl.DateTimeFormat(clock.locale, { timeZone: clock.timeZone, hour: '2-digit', minute: '2-digit', hour12: false }).format(at);
const day = (at: Date, clock: Clock) => new Intl.DateTimeFormat(clock.locale, { timeZone: clock.timeZone, weekday: 'short', day: 'numeric', month: 'short' }).format(at);

/** An open room is live. A closed one without anybody but its host was never opened; without a recording there is no summary to be ready. */
export function stateOf(call: Pick<CallRow, 'state' | 'recorded'>, guests: boolean): CallState {
  return call.state === 'open' ? 'live' : !guests ? 'unopened' : call.recorded ? 'ready' : 'ended';
}
const titleOf = (title: string, createdAt: string, clock: Clock) => title.trim() || `Call at ${time(new Date(createdAt), clock)}`;

export function rowView(call: CallRow, clock: Clock): RowView {
  const at = new Date(call.createdAt), today = dayKey(at, clock) === dayKey(clock.now, clock);
  return {
    id: call.roomId, title: titleOf(call.title, call.createdAt, clock), people: call.people.join(', ') || 'Nobody yet',
    time: today ? time(at, clock) : day(at, clock), state: stateOf(call, call.seats > 1), unlinkedGuests: call.unlinkedGuests || undefined,
    group: call.state === 'open' ? 'Now' : today ? 'Today' : 'Earlier',
  };
}

export function detailView(call: CallDetail, clock: Clock): DetailView {
  const at = new Date(call.createdAt);
  return {
    title: titleOf(call.title, call.createdAt, clock), when: `${day(at, clock)}, ${time(at, clock)}`, recorded: call.recorded,
    state: stateOf(call, call.seats.some((seat) => seat.role === 'guest' && seat.joinedAt !== null)),
    seats: call.seats.map((seat) => ({
      id: seat.seatId, name: seat.name || (seat.role === 'host' ? 'Host' : 'Guest'), kind: seat.kind as DetailView['seats'][number]['kind'],
      email: seat.email || undefined, contactId: seat.contactId ?? undefined,
      canFree: (call.state === 'open' && seat.kind === 'client' && seat.joinedAt !== null) || undefined,
    })),
  };
}
