/** What the room shows, as plain data: the LiveKit binding (../live) fills it; stories fill it by hand. */

export type Connection = 'connecting' | 'connected' | 'reconnecting';

export type RoomPerson = Readonly<{
  identity: string;
  name: string;
  micOn: boolean;
  camOn: boolean;
  /** Sharing a screen: the share takes the stage. */
  sharing?: boolean;
}>;

export type RoomSnapshot = Readonly<{
  title: string;
  connection: Connection;
  /** Host text: "04:07" (room/clock.ts formats it). */
  elapsed?: string;
  /** The staff seat. Only the host sees that the call records (no notice and no consent click for the guest). */
  host: boolean;
  recorded: boolean;
  self: RoomPerson;
  others: readonly RoomPerson[];
  /** Loudest first, other people only (identities). */
  speakers?: readonly string[];
  /** iPhone Safari plays no sound until a tap. */
  audioBlocked?: boolean;
  /** The microphone or camera failed to start. */
  deviceProblem?: 'mic' | 'camera' | null;
}>;

export type RoomActions = Readonly<{
  onMic?: () => void;
  onCamera?: () => void;
  onShare?: () => void;
  onLeave?: () => void;
  /** The host ends the call for everyone. */
  onEnd?: () => void;
  onUnlockAudio?: () => void;
  onCopyLink?: () => void;
  /** The invited person changed the device: the next one that opens the link takes the seat. */
  onFreeSeat?: () => void;
}>;
