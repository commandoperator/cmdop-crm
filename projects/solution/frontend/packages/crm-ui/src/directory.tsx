// Structural copies of the generated `crm` client shapes (DirectoryCard, AffiliationCard).
// Shared by the Web data adapters and PeopleBook.
export type DirectoryKind = 'contact' | 'company';

export type DirectoryRecord = {
  id: string;
  kind: DirectoryKind;
  name: string;
  version: number;
  projectVersion: number;
};

export type DirectoryAffiliation = DirectoryRecord & { relationVersion: number };

export type DirectoryListState =
  | { state: 'ready'; search: string; records: readonly DirectoryRecord[]; nextCursor: string | null }
  | { state: 'loading' | 'unavailable' | 'denied' };

export type DirectoryDetailState =
  | {
      state: 'ready';
      record: DirectoryRecord;
      affiliations: { records: readonly DirectoryAffiliation[]; nextCursor: string | null };
    }
  | { state: 'loading' | 'unavailable' };
