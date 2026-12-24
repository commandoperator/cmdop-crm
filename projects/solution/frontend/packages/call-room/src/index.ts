// @reforms-crm/call-room: the call room for staff and guests. Presentation and pure models only; the
// LiveKit binding that fills `RoomSnapshot` and runs `RoomActions` comes with the media stack , where a real
// call can prove it.
export { RoomView } from './room/room-view';
export type { Connection, RoomActions, RoomPerson, RoomSnapshot } from './room/types';
export { Stage } from './stage/stage';
export { ControlBar } from './stage/control-bar';
export { GuestFormStep, InviteStep, ReadyStep } from './join/pre-join';
export type { GuestForm, MicChoice } from './join/pre-join';
export { EndScreen, WaitingScreen } from './join/screens';
export type { EndKind } from './join/screens';
export { doorFor, guestFormProblem, nameFromToken, readJoinAnswer } from './door';
export type { DoorEvent, DoorScreen, JoinAnswer, LinkKind } from './door';
export { layoutFor, holdSpeaker, NO_SPEAKER, SPEAKER_HOLD_MS } from './stage/model';
export type { StageChoice, StageLayout, SpeakerState } from './stage/model';
export { formatElapsed } from './room/clock';
export { rankMics, autoPick } from './mic/rank';
export type { MicInfo } from './mic/rank';
export { useWakeLock } from './room/use-wake-lock';
