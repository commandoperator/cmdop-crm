import { useEffect, useState } from 'react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { DESK_GC_MS, DESK_LIST_REFRESH_MS, DESK_LIST_STALE_MS, MORE_MAIL_PAGES, deskMoreMailKey } from '../_lib/gateway/desk-query-cache.mjs';
import { readMailPages } from './mail-summaries';

type Scope = { tenantId: string; projectId: string; principalId: string; sessionVersion: number };
export const plainSearch = (text: string) => text.normalize().trim().split(/\s+/).filter(Boolean).slice(0, 8).join(' ').slice(0, 200).trim();

/**
 * All mail beyond the newest page: older pages on demand, and a search over every stored conversation, not only the
 * loaded ones. It reads the stored summaries, as the list does; nothing is asked of the mailbox.
 */
export function useMailArchive(scope: Scope, open: boolean) {
  const [text, setText] = useState('');
  const [term, setTerm] = useState('');
  const [pages, setPages] = useState(1);
  useEffect(() => { if (!open) { setText(''); setTerm(''); setPages(1); } }, [open]);
  useEffect(() => {
    const timer = setTimeout(() => {
      const next = plainSearch(text);
      setTerm(current => { if (current !== next) setPages(1); return next; });
    }, 300);
    return () => clearTimeout(timer);
  }, [text]);
  const active = open && (term !== '' || pages > 1);
  const read = useQuery({
    queryKey: deskMoreMailKey(scope, pages, term), enabled: active,
    queryFn: ({ signal }) => readMailPages(scope, signal, pages, term),
    // The rows stay while more of the same list loads, never while another search does.
    placeholderData: (previous, query) => (query?.queryKey.at(-1) === term ? keepPreviousData(previous) : undefined),
    staleTime: DESK_LIST_STALE_MS, gcTime: DESK_GC_MS, retry: false, refetchOnWindowFocus: false, refetchOnReconnect: false,
    refetchInterval: active ? DESK_LIST_REFRESH_MS : false, refetchIntervalInBackground: false,
  });
  return {
    text, setText, searching: open && term !== '', read, data: active ? read.data : undefined, active,
    /** Undefined when this many pages are the most the page shows. */
    older: pages < MORE_MAIL_PAGES ? () => setPages(n => n + 1) : undefined,
    loadingOlder: active && read.isPlaceholderData && read.isFetching,
  };
}
