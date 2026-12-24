/**
 * The record a page has open when its address does not say so: the chosen lead. The assistant sends its id with a question.
 * One value for the page in front; the page that set it clears it.
 */
import { useEffect, useSyncExternalStore } from 'react';

type OpenRecord = Readonly<{ projectId: string; kind: 'lead'; id: string }>;
let current: OpenRecord | null = null;
const listeners = new Set<() => void>();
function set(value: OpenRecord | null) {
  current = value;
  for (const listener of listeners) listener();
}
const subscribe = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; };

export function usePublishOpenRecord(projectId: string, kind: 'lead', id: string | null | undefined) {
  useEffect(() => {
    if (!id) return undefined;
    const mine: OpenRecord = { projectId, kind, id };
    set(mine);
    return () => { if (current === mine) set(null); };
  }, [projectId, kind, id]);
}

export const useOpenRecord = () => useSyncExternalStore(subscribe, () => current, () => null);
