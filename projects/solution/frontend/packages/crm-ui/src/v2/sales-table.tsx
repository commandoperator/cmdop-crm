import { useEffect, useRef, type ReactNode } from 'react';
import { Button, Table, TableBody, TableCell, TableHead, TableHeader, TableRow, ToolbarTitle } from '@djangocfg/ui-core/components';
import { PipelineSwitch, type PipelineView, MoreButton, SearchField } from './controls';
import { PhoneBack, V2Shell, useV2Labels, type V2PhoneView } from './shell';
import { dealCountText } from './leads';

// CRM V2 Sales table: one pipeline's open deals as a table with search. A candidate
// in Storybook: the host's read waits for its gateway review. The host formats every cell; a column shows only when
// some row has a value, so a deployment without, say, areas never draws an empty column.

export type SalesTableRow = Readonly<{
  id: string;
  name: string;
  /** The stage's name. */
  stage: string;
  /** Host text, e.g. "72%". */
  score?: string;
  /** Why the score is what it is, as written by a person. */
  scoreReason?: string;
  /** Host text of the next follow-up day. */
  followUp?: string;
  /** The follow-up is past. */
  overdue?: boolean;
  budget?: string;
  /** Host text of the closing day. */
  closing?: string;
  area?: string;
  product?: string;
  /** The start of the next step, as a person wrote it (read only). */
  nextStep?: string;
}>;

export type SalesTableState =
  | { state: 'ready'; rows: readonly SalesTableRow[]; total: number; hasMore?: boolean }
  | { state: 'loading' | 'unavailable' | 'denied' };

export type SalesTableProps = {
  /** Only offered by a host that supplies both views. */
  onViewChange?: (view: PipelineView) => void;
  /** The pipeline's name, the page title. */
  pipeline: string;
  list: SalesTableState;
  /** The search the list answers; the host reads again on a new one. */
  search: string;
  onSearch?: (text: string) => void;
  onOpen?: (id: string) => void;
  /** Focus the original row when the host remounts the table after opening its record. */
  returnToId?: string;
  onMore?: () => void;
  onBack?: () => void;
  phoneView?: V2PhoneView;
};

type Column = Readonly<{ key: keyof SalesTableRow; label: string; cell?: (row: SalesTableRow) => ReactNode }>;

const optional: readonly Column[] = [
  { key: 'score', label: 'Score', cell: (row) => (
    <>{row.score}{row.scoreReason ? <span className="v2-table-sub">{row.scoreReason}</span> : null}</>
  ) },
  { key: 'followUp', label: 'Follow-up', cell: (row) => (
    <>{row.followUp}{row.overdue ? <span className="v2-table-sub text-destructive">Overdue</span> : null}</>
  ) },
  { key: 'budget', label: 'Budget' },
  { key: 'closing', label: 'Closing' },
  { key: 'area', label: 'Area' },
  { key: 'product', label: 'Product' },
  { key: 'nextStep', label: 'Next step', cell: (row) => <span className="v2-table-clamp">{row.nextStep}</span> },
];

export function SalesTable(props: SalesTableProps) {
  const labels = useV2Labels();
  const origin = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    // The phone pane is hidden until V2Shell reports its new layout.
    if (!props.returnToId || !origin.current) return;
    const frame = requestAnimationFrame(() => origin.current?.focus());
    return () => cancelAnimationFrame(frame);
  }, [props.returnToId]);
  const { list, search, phoneView = 'list' } = props;
  const deals = (n: number) => dealCountText(n, labels.terms);
  const rows = list.state === 'ready' ? list.rows : [];
  const columns = optional.filter((column) => rows.some((row) => row[column.key]));
  const subtitle = list.state !== 'ready' ? undefined
    : search ? `${deals(list.total)} ${list.total === 1 ? "matches" : "match"} “${search}”` : `${deals(list.total)} open`;
  return (
    <V2Shell layout="table" phoneView={phoneView}>
      <section className="v2-list v2-pane v2-table-pane" aria-label={labels.terms.deals}>
        <header className="v2-list-head v2-records-head">
          <PhoneBack onBack={props.onBack} label={labels.menu} />
          <ToolbarTitle title={props.pipeline} subtitle={subtitle} />
          {props.onViewChange ? <PipelineSwitch view="table" onChange={props.onViewChange} /> : null}
          <SearchField search={search} onSearch={props.onSearch} label={`Search ${labels.terms.deals.toLowerCase()}`} />
        </header>
        {list.state === 'ready' ? (
          rows.length === 0 ? (
            <p className="v2-list-note" role="status">
              {search ? `No ${labels.terms.deals.toLowerCase()} match “${search}”.` : `No open ${labels.terms.deals.toLowerCase()}.`}
            </p>
          ) : (
            <div className="v2-pane-scroll v2-table-scroll">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead scope="col">{labels.terms.deal}</TableHead>
                    <TableHead scope="col">Stage</TableHead>
                    {columns.map((column) => <TableHead key={column.key} scope="col">{column.label}</TableHead>)}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.map((row) => (
                    <TableRow key={row.id}>
                      <TableCell className="v2-table-name">
                        {props.onOpen ? (
                          <Button variant="link" ref={row.id === props.returnToId ? origin : undefined} className="h-auto p-0 text-left font-semibold" onClick={() => props.onOpen!(row.id)}>
                            {row.name}
                          </Button>
                        ) : <strong>{row.name}</strong>}
                      </TableCell>
                      <TableCell>{row.stage}</TableCell>
                      {columns.map((column) => (
                        <TableCell key={column.key}>{column.cell ? column.cell(row) : (row[column.key] as string | undefined)}</TableCell>
                      ))}
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              <p className="v2-table-foot" role="status">
                {list.total > rows.length ? `Showing ${rows.length} of ${list.total}` : null}
                {list.hasMore && props.onMore ? <MoreButton onClick={props.onMore} /> : null}
              </p>
            </div>
          )
        ) : (
          <p className="v2-list-note" role="status">
            {{ loading: `Loading ${labels.terms.deals.toLowerCase()}…`, unavailable: 'Sales is unavailable right now.', denied: 'You do not have access to Sales.' }[list.state]}
          </p>
        )}
      </section>
    </V2Shell>
  );
}
