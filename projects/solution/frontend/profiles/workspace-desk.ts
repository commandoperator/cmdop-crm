import { DeskSession, type DeskEntry, type DeskPort } from './desk-session.ts';

type Location = Pick<DeskEntry, 'tenantId' | 'projectId' | 'viewId'>;
type Receipt = Location & Pick<DeskEntry, 'viewerId' | 'accessRevision'>;
type Gate = Receipt & { sessionVersion: number; abort: AbortController };

/** Non-secret fields of useSession() together with the selected workspace location. */
export type DeskContext = Location & {
  isAuthenticated: boolean;
  principalId: string | null;
  sessionVersion: number;
};

/** The host stamps the response with the requesting session version when it starts the read. */
export type DeskReceiptRead = { sessionVersion: number; data: Receipt };

type Card = NonNullable<Awaited<ReturnType<DeskPort['readContact']>>>;

// Only the projection the desk consumes. The injected Orval operation owns wire validation.
export type DeskSources = Pick<DeskPort, 'readDraft' | 'readThread'> & {
  readSelectedContact(
    tenantId: string, projectId: string, sourceId: string,
    request: { validation: 'strict'; expectedStatus: 200; cache: 'no-store'; signal: AbortSignal },
  ): Promise<{ sourceId: string; state: 'ready'; contact: Card } | { sourceId: string; state: 'unavailable' }>;
};

type DraftRequest = { validation: 'strict'; expectedStatus: 200; cache: 'no-store' };
/** The generated exact-draft operation, narrowed to what the desk consumes. */
export type SelectedDraftRead = (
  tenantId: string, projectId: string, sourceId: string, params: { revision_id: string } | undefined,
  request: DraftRequest,
) => Promise<
  | { sourceId: string; state: 'ready'; draft: { revisionId: string; number: number; sender: string; body: string } }
  | { sourceId: string; state: 'unavailable' }>;

/**
 * Build the desk's draft read on the generated operation. A pinned entry asks Django for that exact revision,
 * and any other revision, source or state reads as unavailable. An unpinned entry takes the current revision,
 * which the session then pins.
 */
export function draftFromSelectedRead(read: SelectedDraftRead): DeskPort['readDraft'] {
  return async entry => {
    const pinned = entry.draftRevisionId || undefined;
    const result = await read(entry.tenantId, entry.projectId, entry.sourceId,
      pinned ? { revision_id: pinned } : undefined, { validation: 'strict', expectedStatus: 200, cache: 'no-store' });
    if (result.sourceId !== entry.sourceId || result.state !== 'ready') return null;
    if (pinned && result.draft.revisionId !== pinned) return null;
    return { revisionId: result.draft.revisionId, text: result.draft.body };
  };
}

const uuidPath = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
const isUuidPath = (value: string) => value.length === 36 && uuidPath.test(value);

function sameLocation(left: Location, right: Location) {
  return left.tenantId === right.tenantId && left.projectId === right.projectId && left.viewId === right.viewId;
}

function sameReceipt(left: Receipt, right: Receipt) {
  return sameLocation(left, right) && left.viewerId === right.viewerId && left.accessRevision === right.accessRevision;
}

/** Use one instance per visible desk. No operation response is shared with a query cache. */
export function createWorkspaceDesk(sources: DeskSources) {
  let gate: Gate | null = null;
  function admitted(entry: DeskEntry) {
    return gate && sameReceipt(entry, gate) && isUuidPath(entry.sourceId) ? gate : null;
  }

  const session = new DeskSession({
    readDraft: async entry => admitted(entry) ? sources.readDraft(entry) : null,
    readThread: async entry => admitted(entry) ? sources.readThread(entry) : { state: 'unavailable' },
    readContact: async entry => {
      const requestGate = admitted(entry);
      if (!requestGate) return null;
      const result = await sources.readSelectedContact(entry.tenantId, entry.projectId, entry.sourceId, {
        expectedStatus: 200, validation: 'strict', cache: 'no-store', signal: requestGate.abort.signal,
      });
      if (requestGate !== gate || result.sourceId !== entry.sourceId || result.state !== 'ready') return null;
      return { id: result.contact.id, name: result.contact.name };
    },
  });

  // Supply null as soon as the access read starts refreshing, fails, or is withdrawn.
  // A result from an earlier sign-in, even as the same person, cannot open the desk.
  function setAccess(context: DeskContext | null, receipt: DeskReceiptRead | null) {
    const data = receipt?.data;
    const valid = context?.isAuthenticated && data && context.principalId && context.principalId === data.viewerId
      && Number.isSafeInteger(context.sessionVersion) && context.sessionVersion >= 0
      && context.sessionVersion === receipt.sessionVersion && sameLocation(context, data)
      && isUuidPath(data.tenantId) && isUuidPath(data.projectId) && data.viewId.length > 0 && data.accessRevision.length > 0;
    if (valid && gate && gate.sessionVersion === context.sessionVersion && sameReceipt(gate, data)) return;
    if (!valid && gate === null && session.getSnapshot().state === 'idle') return;
    const previous = gate;
    gate = valid ? { ...data, sessionVersion: context.sessionVersion, abort: new AbortController() } : null;
    session.clear();
    previous?.abort.abort();
  }

  return { session, setAccess };
}

type WorkspaceRead = (tenant: string, project: string, options: {
  validation: 'strict'; expectedStatus: 200; cache: 'no-store'; signal: AbortSignal;
}) => Promise<Receipt>;

/** Mounted hosts call select on sign-in, navigation, revalidation and sign-out.
 * Clear the visible desk before waiting. Only the latest request may reopen it.
 */
export function createWorkspaceSelection(
  setAccess: ReturnType<typeof createWorkspaceDesk>['setAccess'],
  readWorkspace: WorkspaceRead,
) {
  let pending: AbortController | null = null;
  return async function select(context: DeskContext | null): Promise<DeskReceiptRead | null> {
    pending?.abort();
    pending = null;
    setAccess(context, null);
    if (!context?.isAuthenticated || !context.principalId || context.viewId !== 'inbox'
        || !isUuidPath(context.tenantId) || !isUuidPath(context.projectId)
        || !Number.isSafeInteger(context.sessionVersion) || context.sessionVersion < 0) return null;
    const request = new AbortController();
    pending = request;
    try {
      const data = await readWorkspace(context.tenantId, context.projectId, {
        validation: 'strict', expectedStatus: 200, cache: 'no-store', signal: request.signal,
      });
      if (pending !== request || data.viewerId !== context.principalId || !sameLocation(context, data)) return null;
      const receipt = { sessionVersion: context.sessionVersion, data };
      setAccess(context, receipt);
      return receipt;
    } catch (error) {
      if (pending !== request) return null;
      throw error;
    } finally {
      if (pending === request) pending = null;
    }
  };
}
