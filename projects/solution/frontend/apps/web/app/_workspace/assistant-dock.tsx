'use client';

// The assistant beside any page of a project. It exists only where the deployment's switch is on;
// Django decides who may use it. It tells the server which record is open, never what the record says.
import { useSession } from '@djangocfg/api/auth';
import { useNavigate } from '@djangocfg/ui-core/hooks';
import { AssistantSession, type AssistantClient, type AssistantFocus } from '@reforms-crm/ui/assistant';
import { usePathname } from 'next/navigation';
import { useCallback, useEffect, useMemo, useRef, type MouseEvent } from 'react';

import { assistantFocus } from '../_lib/assistant-focus.ts';
import { crmPaths } from '../_lib/routes.ts';
import { useOpenRecord } from '../_lib/open-record.ts';
import { assistantClient } from '../_lib/gateway/assistant-client';
import { useWorkspacePlace, useWorkspaceSearch } from './workspace-nav';

export function WorkspaceAssistant({ tenantId, projectId, brand, open, onOpen }: {
  tenantId: string; projectId: string; brand: string; open: boolean; onOpen: (open: boolean) => void;
}) {
  const { isAuthenticated, principalId, sessionVersion } = useSession();
  const pathname = usePathname() ?? '';
  const search = useWorkspaceSearch();
  const place = useWorkspacePlace();
  const chosen = useOpenRecord();
  const dock = useRef<HTMLDivElement>(null);
  const client = useMemo<AssistantClient>(() => assistantClient(tenantId, projectId), [tenantId, projectId]);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === 'j') {
        event.preventDefault();
        onOpen(!open);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onOpen]);
  // Closing hides the panel and keeps the conversation; opening it again starts at its title.
  const back = useRef<Element | null>(null);
  useEffect(() => {
    if (open) {
      back.current = document.activeElement;
      dock.current?.querySelector<HTMLElement>('h2')?.focus();
    } else if (back.current instanceof HTMLElement) {
      back.current.focus();
      back.current = null;
    }
  }, [open]);
  const { navigate } = useNavigate();
  // A record opens in the page beside the conversation, which a full page load would lose. On a phone the panel makes way.
  const openRecord = (event: MouseEvent<HTMLDivElement>) => {
    const href = event.target instanceof Element ? event.target.closest('a')?.getAttribute('href') : null;
    if (!href?.startsWith(`${crmPaths.projects()}/`) || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    navigate(href);
    if (window.matchMedia('(max-width: 768px)').matches) onOpen(false);
  };
  const recordHref = useCallback(({ kind, id }: AssistantFocus) => kind === 'contact' ? crmPaths.person(projectId, id)
    : kind === 'deal' ? crmPaths.salesDeal(projectId, id) : kind === 'thread' ? crmPaths.mailThread(projectId, id, 'all')
      : crmPaths.salesLeads(projectId), [projectId]);
  if (!isAuthenticated || !principalId) return null;
  const focus: AssistantFocus | null = assistantFocus(pathname, search, chosen);
  return (
    <div ref={dock} className="crm-assistant-dock" hidden={!open} onClick={openRecord}>
      <AssistantSession client={client} project={brand} focus={focus} recordHref={recordHref}
        scopeKey={JSON.stringify([tenantId, projectId, principalId, sessionVersion])}
        sees={[['Page', place ? `${place.area[0]?.toUpperCase()}${place.area.slice(1)}` : brand],
          ['Shared', focus ? `The open ${focus.kind === 'thread' ? 'conversation' : focus.kind}, and nothing from other projects` : 'No record is open; nothing from other projects']]}
        onClose={() => { if (open) onOpen(false); }} />
    </div>
  );
}
