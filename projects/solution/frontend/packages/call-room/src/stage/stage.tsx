import { useMemo, type ReactNode } from 'react';
import { PersonTile } from '../ui/person-tile';
import type { RoomPerson } from '../room/types';
import { cameraKey, layoutFor, pagesOf, pageSize, shareKey, type StageChoice } from './model';

/**
 * The stage (ported layout rules: stage/model.ts). Alone: your own picture fills it. One other fills it; a share or a pin
 * takes it with the rest in a strip; three or more are a grid. `video` is the binding's: the tile of a key, or nothing.
 */
export function Stage({ self, others, speakers = [], pin = null, choice = 'auto', width = 1280, video }: Readonly<{
  self: RoomPerson; others: readonly RoomPerson[]; speakers?: readonly string[]; pin?: string | null;
  choice?: StageChoice; width?: number; video?: (key: string) => ReactNode;
}>) {
  const byKey = useMemo(() => {
    const map = new Map<string, { person: RoomPerson; share: boolean }>();
    for (const person of others) {
      map.set(cameraKey(person.identity), { person, share: false });
      if (person.sharing) map.set(shareKey(person.identity), { person, share: true });
    }
    return map;
  }, [others]);
  const layout = layoutFor({
    others: others.map((person) => person.identity),
    shares: others.filter((person) => person.sharing).map((person) => person.identity),
    pin, speaker: speakers[0] ?? null, choice,
  });
  const tile = (key: string, size: 'large' | 'small' = 'large') => {
    const found = byKey.get(key);
    if (!found) return null;
    const { person, share } = found;
    return (
      <PersonTile key={key} size={size} name={share ? `${person.name}’s screen` : person.name} micOn={share || person.micOn}
        speaking={!share && speakers[0] === person.identity} video={share || person.camOn ? video?.(key) : undefined} />
    );
  };
  if (layout.kind === 'alone') {
    return (
      <div className="cr-stage h-full p-2" data-layout="alone">
        <PersonTile name={self.name} label={`${self.name} (you)`} micOn={self.micOn} video={self.camOn ? video?.(cameraKey(self.identity)) : undefined} />
      </div>
    );
  }
  if (layout.kind === 'focus') {
    return (
      <div className="cr-stage grid h-full min-h-0 gap-2 p-2" data-layout="focus"
        style={{ gridTemplateRows: layout.strip.length ? 'minmax(0,1fr) 6.5rem' : 'minmax(0,1fr)' }}>
        {tile(layout.main)}
        {layout.strip.length ? (
          <div className="flex min-h-0 gap-2 overflow-x-auto" aria-label="Others">
            {layout.strip.map((key) => <div key={key} className="h-full w-40 shrink-0">{tile(key, 'small')}</div>)}
          </div>
        ) : null}
      </div>
    );
  }
  const page = pagesOf(layout.keys, pageSize(width))[0] ?? [];
  const columns = Math.ceil(Math.sqrt(page.length));
  return (
    <div className="cr-stage grid h-full min-h-0 gap-2 p-2" data-layout="grid"
      style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))`, gridAutoRows: 'minmax(0, 1fr)' }}>
      {page.map((key) => tile(key, page.length > 4 ? 'small' : 'large'))}
    </div>
  );
}
