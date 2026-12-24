'use client';

/**
 * SOURCE/UI CANDIDATE. A real useSession identity composes ONLY the
 * already reviewed four Assistant GETs, scoped pre/post through the read fence and
 * Django's current workspace receipt + assistant_use authority.
 *
 * NO mounted page, public API route, MCP, AI prompt, CLI, Ask/Stop/Decide,
 * mail send, localStorage or prefilled developer credentials. The first real
 * signed JWT/PostgreSQL/browser integration comes with the host.
 */
import { useSession } from '@djangocfg/api/auth';
import { djangoFetch } from '@djangocfg/api';
import { useEffect, useMemo, useRef, useState } from 'react';

import type { AssistantAccess } from '../_lib/api/generated/models/assistantAccess.zod';
import type { AssistantThreadCard } from '../_lib/api/generated/models/assistantThreadCard.zod';
import type { AssistantThread } from '../_lib/api/generated/models/assistantThread.zod';
import type { AssistantEventPage } from '../_lib/api/generated/models/assistantEventPage.zod';
import { crmWorkspaceInboxAccess } from '../_lib/gateway/browser-reads';
import { sourceOnlyAssistantRead } from '../_lib/gateway/assistant-read-fence.mjs';
import {
  describeSourceOnlyAssistantRead, type AssistantReadCandidateRequest,
} from './assistant-read-candidate';

import { AssistantHistoryView, type AssistantHistoryViewState } from './assistant-history-view';

type HostScope = Readonly<{
  isAuthenticated: true;
  tenantId: string; projectId: string; principalId: string; sessionVersion: string;
}>;
type GuardResult<T> =
  | { state: 'ready'; value: T }
  | { state: 'held' | 'denied' | 'unavailable' };

type ReadOptions = Readonly<{ signal: AbortSignal; validation: 'strict';
  cache: 'no-store'; expectedStatus: 200 }>;

function currentDjangoAssistantRead(
  tenantId: string, projectId: string, request: AssistantReadCandidateRequest, options: ReadOptions,
) {
  const descriptor = describeSourceOnlyAssistantRead({ tenantId, projectId }, request);
  if (!descriptor) return Promise.reject(new Error('Unlisted assistant read.'));
  // A direct origin supplied by another caller is NEVER accepted. The current
  // strict Next handler still denies every Assistant GET unless all three
  // stage/host/reads flags are independently enabled.
  return djangoFetch<unknown>(descriptor.path, {
    ...descriptor.options, signal: options.signal, schema: descriptor.schema, origin: undefined,
  });
}

function AuthenticatedHistory({ scope, projectName }: { scope: HostScope; projectName: string }) {
  const latestScope = useRef(scope);
  latestScope.current = scope;
  const [attempt, setAttempt] = useState(0);
  const [view, setView] = useState<AssistantHistoryViewState>({ state: 'loading' });
  const selectionRequest = useRef<AbortController | null>(null);
  const eventRequest = useRef<AbortController | null>(null);

  const deps = useMemo(() => ({
    current: async () => ({ ...latestScope.current }),
    receipt: async (selected: HostScope, options: ReadOptions) =>
      crmWorkspaceInboxAccess(selected.tenantId, selected.projectId, options),
    assistant: (selected: HostScope, options: ReadOptions) =>
      currentDjangoAssistantRead(selected.tenantId, selected.projectId,
        { operation: 'access' }, options),
    read: (selected: HostScope, request: AssistantReadCandidateRequest, options: ReadOptions) =>
      currentDjangoAssistantRead(selected.tenantId, selected.projectId, request, options),
  }), []);

  async function guarded<T>(request: AssistantReadCandidateRequest, signal: AbortSignal):
    Promise<GuardResult<T>> {
    return sourceOnlyAssistantRead(scope, request, signal, deps) as Promise<GuardResult<T>>;
  }

  useEffect(() => {
    const active = new AbortController();
    selectionRequest.current?.abort();
    eventRequest.current?.abort();
    setView({ state: 'loading' });
    void (async () => {
      const access = await guarded<AssistantAccess>({ operation: 'access' }, active.signal);
      if (active.signal.aborted) return;
      if (access.state !== 'ready' || !access.value.use) {
        setView({ state: access.state === 'unavailable' ? 'unavailable' : 'denied' });
        return;
      }
      const page = await guarded<{ threads: AssistantThreadCard[] }>(
        { operation: 'threads' }, active.signal);
      if (active.signal.aborted) return;
      if (page.state !== 'ready') {
        setView({ state: page.state === 'unavailable' ? 'unavailable' : 'denied' });
        return;
      }
      setView({
        state: 'ready', access: access.value, threads: page.value.threads,
        selected: null, selectedState: 'none', checkingEvents: false, eventNotice: null,
      });
    })().catch(() => {
      if (!active.signal.aborted) setView({ state: 'unavailable' });
    });
    return () => { active.abort(); selectionRequest.current?.abort(); eventRequest.current?.abort(); };
    // Auth changes remount this component; current selection is checked inside
    // every guarded request, before and after each Django backend read.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [attempt]);

  function openThread(id: string) {
    if (view.state !== 'ready' || !view.threads.some(t => t.id === id)) return;
    selectionRequest.current?.abort();
    eventRequest.current?.abort();
    const active = new AbortController();
    selectionRequest.current = active;
    setView(now => now.state !== 'ready' ? now : {
      ...now, selected: null, selectedState: 'loading', eventNotice: null,
    });
    void guarded<AssistantThread>({ operation: 'thread', threadId: id }, active.signal).then(page => {
      if (active.signal.aborted) return;
      if (page.state === 'denied') { setView({ state: 'denied' }); return; }
      setView(now => now.state !== 'ready' ? now : {
        ...now, selected: page.state === 'ready' ? { ...page.value, runs: page.value.runs.map(run => {
          // read_thread can include fewer events than the server high-water.
          // Retain only the last observed contiguous seq, not the high-water.
          const received = run.events.at(-1)?.seq ?? 0;
          return { ...run, lastSeq: received,
            state: received === run.lastSeq ? run.state : 'running' };
        }) } : null,
        selectedState: page.state === 'ready' ? 'ready' : 'unavailable',
        eventNotice: null,
      });
    }, () => { if (!active.signal.aborted) setView({ state: 'unavailable' }); });
  }

  function checkEvents(runId: string, after: number) {
    if (view.state !== 'ready' || view.selectedState !== 'ready' ||
        !view.selected?.runs.some(r => r.id === runId && r.lastSeq === after)) return;
    eventRequest.current?.abort();
    const active = new AbortController();
    eventRequest.current = active;
    const original = view.selected;
    setView(now => now.state === 'ready' ? { ...now, checkingEvents: true, eventNotice: null } : now);
    void guarded<AssistantEventPage>({ operation: 'events', runId, after }, active.signal)
      .then(page => {
        if (active.signal.aborted) return;
        if (page.state === 'denied') { setView({ state: 'denied' }); return; }
        if (page.state !== 'ready') {
          setView(now => now.state === 'ready'
            ? { ...now, checkingEvents: false, eventNotice: 'Event history is unavailable.' } : now);
          return;
        }
        setView(now => {
          if (now.state !== 'ready' || now.selected !== original) return now;
          // The read fence checked seq continuity from "after".
          // Do not mark a run terminal before every event through high-water.
          const updated = now.selected.runs.map(run => {
            if (run.id !== runId || run.lastSeq !== after) return run;
            const events = [...run.events, ...page.value.events];
            const last = events.at(-1)?.seq ?? 0;
            const complete = last === page.value.lastSeq;
            return {
              ...run, events, lastSeq: last,
              state: complete ? page.value.state : 'running',
            };
          });
          return { ...now,
            selected: { ...now.selected, runs: updated },
            checkingEvents: false,
            eventNotice: page.value.events.length === 0
              ? 'No newer events recorded.' : 'Current event log refreshed.',
          };
        });
      }, () => { if (!active.signal.aborted) setView({ state: 'unavailable' }); });
  }

  return <AssistantHistoryView projectName={projectName} view={view}
    onOpenThread={openThread} onRefresh={() => setAttempt(n => n + 1)}
    onCheckEvents={checkEvents} />;
}

/**
 * The only production auth hook for this candidate, not a Storybook-supplied
 * "actorId". Any account/project/session switch remounts and aborts all old
 * reads. Real Django JWT (not this UI) remains the absolute authorization.
 */
export function SignedInAssistantHistoryCandidate({ tenantId, projectId, projectName }: {
  tenantId: string; projectId: string; projectName: string;
}) {
  const { isAuthenticated, principalId, sessionVersion } = useSession();
  const version = sessionVersion == null ? '' : String(sessionVersion);
  if (!isAuthenticated || !principalId || !version) {
    return <AssistantHistoryView projectName={projectName} view={{ state: 'denied' }} />;
  }
  const scope: HostScope = {
    isAuthenticated: true, tenantId, projectId, principalId, sessionVersion: version,
  };
  return <AuthenticatedHistory key={JSON.stringify([
    tenantId, projectId, principalId, version,
  ])} scope={scope} projectName={projectName} />;
}
