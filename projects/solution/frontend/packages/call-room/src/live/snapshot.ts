/**
 * The LiveKit room as plain data for `RoomView`. Pure, so it is tested with plain values: it takes the few fields it
 * reads of LiveKit's objects, never the library itself.
 */
import type { Connection, RoomPerson, RoomSnapshot } from '../room/types';
import type { EndKind } from '../join/screens';

/** What is read of a LiveKit participant. */
export type LivePerson = Readonly<{
  identity: string; name?: string; joinedAt?: Date;
  isMicrophoneEnabled: boolean; isCameraEnabled: boolean; isScreenShareEnabled: boolean;
}>;

export type LiveFacts = Readonly<{
  title: string; host: boolean; recorded: boolean; connection: Connection;
  self: LivePerson; others: readonly LivePerson[]; speakers: readonly string[];
  elapsed?: string; audioBlocked: boolean; deviceProblem: 'mic' | 'camera' | null;
}>;

export function personOf(person: LivePerson): RoomPerson {
  return {
    identity: person.identity, name: person.name?.trim() || 'Guest',
    micOn: person.isMicrophoneEnabled, camOn: person.isCameraEnabled, sharing: person.isScreenShareEnabled,
  };
}

/** The stage keeps the order people came in, so a picture does not jump when somebody else joins or speaks. */
export function byArrival(people: readonly LivePerson[]): LivePerson[] {
  const at = (person: LivePerson) => person.joinedAt?.getTime() ?? Number.MAX_SAFE_INTEGER;
  return [...people].sort((a, b) => at(a) - at(b) || a.identity.localeCompare(b.identity));
}

export function snapshotOf(facts: LiveFacts): RoomSnapshot {
  const others = byArrival(facts.others).map(personOf);
  const here = new Set(others.map((person) => person.identity));
  return {
    title: facts.title, host: facts.host, recorded: facts.recorded, connection: facts.connection, elapsed: facts.elapsed,
    self: personOf(facts.self), others, speakers: facts.speakers.filter((identity) => here.has(identity)),
    audioBlocked: facts.audioBlocked, deviceProblem: facts.deviceProblem,
  };
}

/** LiveKit's `DisconnectReason` numbers that mean something to a person; every other one is a lost connection. */
const CLIENT_INITIATED = 1;
const DUPLICATE_IDENTITY = 2;
const PARTICIPANT_REMOVED = 4;
const ROOM_DELETED = 5;
const ROOM_CLOSED = 10;

/** The screen after the room: left by choice (or moved to another tab), ended by the host, or cut off. */
export function endOf(reason: number | undefined): Extract<EndKind, 'left' | 'ended' | 'offline'> {
  if (reason === CLIENT_INITIATED || reason === DUPLICATE_IDENTITY) return 'left';
  if (reason === ROOM_DELETED || reason === PARTICIPANT_REMOVED || reason === ROOM_CLOSED) return 'ended';
  return 'offline';
}
