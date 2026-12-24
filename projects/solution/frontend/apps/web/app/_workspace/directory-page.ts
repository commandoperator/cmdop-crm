import type { DirectoryKind } from '@reforms-crm/ui';
import { isCrmUuid } from '../_lib/routes';

type Page = {
  records: readonly { id: string; kind: DirectoryKind; name: string }[];
  nextCursor: string | null;
};

// People and companies come by name, the links of a record by UUID. Every record stands once; a full page names its last UUID.
// A final empty page is valid when the previous one ended exactly at the page limit.
export function checkDirectoryPage(page: Page, kind: DirectoryKind, after = '') {
  let last = after;
  const seen = new Set([after]);
  for (const row of page.records) {
    if (row.kind !== kind || !isCrmUuid(row.id) || seen.has(row.id) || !row.name.trim())
      throw new Error('Unexpected directory row');
    seen.add(row.id);
    last = row.id;
  }
  if (page.nextCursor !== null && (!page.records.length || page.nextCursor !== last))
    throw new Error('Unexpected directory cursor');
}
