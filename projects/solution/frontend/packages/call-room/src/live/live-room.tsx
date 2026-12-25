"use client";

import { RoomView } from '../room/room-view';
import { useLiveRoom, type LiveOptions, type LiveSeat } from './use-live-room';

/** A real call on the accepted room screen. */
export function LiveRoom({ seat, ...options }: LiveOptions & Readonly<{ seat: LiveSeat }>) {
  const { snapshot, actions, video } = useLiveRoom(seat, options);
  return <RoomView room={snapshot} actions={actions} video={video} />;
}
