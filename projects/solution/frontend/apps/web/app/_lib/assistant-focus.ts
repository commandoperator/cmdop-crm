import { isCrmUuid } from './routes.ts';

type Focus = { kind: 'contact' | 'deal' | 'lead' | 'thread'; id: string };

/** The record the person has open: from the address, or, for the chosen lead, from the page. */
export function assistantFocus(pathname: string, search: URLSearchParams, chosen: { projectId: string; kind: 'lead'; id: string } | null = null): Focus | null {
  const [, desk, projectId, area, page, id, ...rest] = pathname.replace(/\/$/, '').split('/');
  if (desk !== 'desk' || !isCrmUuid(projectId) || rest.length) return null;
  const contact = search.get('contact'), threads = search.getAll('thread');
  if (area === undefined) return threads.length === 1 && isCrmUuid(threads[0]) ? { kind: 'thread', id: threads[0] } : null;
  if (area === 'people' && page === undefined && isCrmUuid(contact)) return { kind: 'contact', id: contact };
  if (area !== 'sales') return null;
  if (page === 'leads' && id === undefined && chosen?.projectId === projectId && isCrmUuid(chosen.id)) return { kind: 'lead', id: chosen.id };
  return page === 'deals' && isCrmUuid(id) ? { kind: 'deal', id } : null;
}
