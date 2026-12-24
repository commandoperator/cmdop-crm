/** Development contract for a scoped inquiry. Each port read checks its own current grant. */
export type DeskEntry = Readonly<{
  tenantId: string;
  projectId: string;
  viewerId: string;
  accessRevision: string;
  viewId: string;
  sourceId: string;
  /** The exact revision to show. Empty on first open: the first ready read pins its revision for every return. */
  draftRevisionId: string;
}>;

type DeskCard = Readonly<{ id: string; name: string }>;
export type DeskThread =
  | { state: 'ready'; messages: string[] }
  | { state: 'incomplete' | 'stale' | 'unavailable' };

export type DeskPort = {
  readDraft(entry: DeskEntry): Promise<{ revisionId: string; text: string } | null>;
  readContact(entry: DeskEntry): Promise<DeskCard | null>;
  readThread(entry: DeskEntry): Promise<DeskThread>;
};

export type DeskSnapshot =
  | { state: 'idle' }
  | { state: 'loading' | 'unavailable'; entry: DeskEntry }
  | { state: 'draft'; entry: DeskEntry; text: string }
  | { state: 'contact'; entry: DeskEntry; card: DeskCard; thread: DeskThread };

export class DeskSession {
  private snapshot: DeskSnapshot = { state: 'idle' };
  private readonly listeners = new Set<() => void>();

  private readonly port: DeskPort;

  constructor(port: DeskPort) {
    this.port = port;
  }

  readonly getSnapshot = () => this.snapshot;
  readonly subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  private publish(next: DeskSnapshot) {
    this.snapshot = next;
    for (const listener of this.listeners) listener();
  }

  // Each read owns a distinct loading snapshot, even for an identical selection after re-entry.
  // clear() or any intervening navigation replaces it before a late response can publish.
  private begin(entry: DeskEntry) {
    const loading = { state: 'loading' as const, entry };
    this.publish(loading);
    return loading;
  }

  clear() {
    this.publish({ state: 'idle' });
  }

  async select(entry: DeskEntry) {
    await this.readPinnedDraft(Object.freeze({ ...entry }));
  }

  private async readPinnedDraft(entry: DeskEntry) {
    const loading = this.begin(entry);
    try {
      const draft = await this.port.readDraft(entry);
      if (this.snapshot !== loading) return;
      if (draft && draft.revisionId && (!entry.draftRevisionId || draft.revisionId === entry.draftRevisionId)) {
        const pinned = entry.draftRevisionId ? entry : Object.freeze({ ...entry, draftRevisionId: draft.revisionId });
        this.publish({ state: 'draft', entry: pinned, text: draft.text });
      } else {
        this.publish({ state: 'unavailable', entry });
      }
    } catch {
      if (this.snapshot === loading) this.publish({ state: 'unavailable', entry });
    }
  }

  async openContact() {
    const selected = this.getSnapshot();
    if (selected.state !== 'draft') return;
    const { entry } = selected;
    const loading = this.begin(entry);
    try {
      const card = await this.port.readContact(entry);
      if (this.snapshot !== loading) return;
      if (!card) {
        this.publish({ state: 'unavailable', entry });
        return;
      }
      let thread: DeskThread;
      try {
        thread = await this.port.readThread(entry);
      } catch {
        thread = { state: 'unavailable' };
      }
      if (this.snapshot !== loading) return;
      this.publish({
        state: 'contact',
        entry,
        card: { id: card.id, name: card.name },
        thread: thread.state === 'ready'
          ? { state: 'ready', messages: [...thread.messages] }
          : { state: thread.state },
      });
    } catch {
      if (this.snapshot === loading) this.publish({ state: 'unavailable', entry });
    }
  }

  async returnToDraft() {
    if (this.snapshot.state !== 'idle') await this.readPinnedDraft(this.snapshot.entry);
  }
}
