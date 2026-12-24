import type { SchemaChange, SchemaChoice, SchemaState } from '@reforms-crm/ui';
import { projectSettingsRead } from '../_lib/gateway/settings-read-projection.mjs';
import {
  guardedSalesReadCore, type SalesReadDependencies, type SalesReadOptions, type SalesScope,
} from './sales-read-guard.ts';
import { salesReadText } from './sales-text.ts';

type Scope = Readonly<{ tenantId: string; projectId: string; viewerId: string }>;
const choiceLabels = { budget_band: 'Budget band', area: 'Area', product: 'Product' };
const subjects = { stage: 'Stage', pipeline: 'Pipeline', choice: 'Choice', brand: 'Brand', source: 'Lead source' };
const fields = {
  name: 'Name', label: 'Label', weight: 'Forecast weight', owner_only: 'Owner only',
  archived: 'Archived', outcome: 'Outcome', order: 'Stage order', sender: 'Reply from',
  replies: 'Handling', autopilot: 'Autopilot', enabled: 'Enabled', position: 'Position',
};

type ChangeValue = string | boolean | number | string[] | null;
type HistoryRow = {
  id: number; at: string; who: string; by: 'configuration' | 'person' | 'service';
  subject: keyof typeof subjects; key: string; created: boolean; undone: boolean;
  changes: Record<string, [ChangeValue, ChangeValue]>;
};

function displayValue(field: string, value: ChangeValue, stages: ReadonlyMap<string, string>) {
  if (value === null) return '';
  if (Array.isArray(value)) return value.map(key => stages.get(key) ?? 'Unavailable stage').join(' → ');
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (field === 'weight') return `${value}%`;
  if (field === 'sender') return value === 'brand' ? 'Brand mailbox' : value === 'arrived' ? 'Receiving mailbox' : 'Chosen per lead';
  if (field === 'replies') return value === 'draft' ? 'Draft reply' : value === 'none' ? 'Intake only' : 'Timeline only';
  return String(value);
}

/** Adapt the scoped settings projection to the read-only Settings panes. The host supplies the current scope. */
export function settingsSchema(raw: unknown, scope: Scope): SchemaState {
  const read = projectSettingsRead(raw, scope);
  if (!read) return { state: 'unavailable' };
  const { pipelines, sources, brands, choices } = read.schema;
  const names = new Map<string, string>();
  const stageNames = new Map<string, Map<string, string>>();
  for (const pipeline of pipelines) {
    names.set(`pipeline/${pipeline.key}`, `Pipeline ${pipeline.name}`);
    const stages = new Map<string, string>();
    for (const stage of pipeline.stages) {
      stages.set(stage.key, stage.name);
      names.set(`stage/${pipeline.key}/${stage.key}`, `Stage ${stage.name} (${pipeline.name})`);
    }
    stageNames.set(pipeline.key, stages);
  }
  for (const source of sources) names.set(`source/${source.key}`, `Lead source ${source.name}`);
  for (const brand of brands) names.set(`brand/${brand.key}`, `Brand ${brand.name}`);

  // Empty fields are meaningful. Preserve the server's ordering and retired choices within each field.
  const grouped = Object.entries(choiceLabels).map(([field, label]) => {
    const rows: SchemaChoice[] = [];
    for (const choice of choices) {
      if (choice.field !== field) continue;
      rows.push({ key: choice.key, label: choice.label, enabled: choice.enabled });
      names.set(`choice/${field}/${choice.key}`, `${label} choice ${choice.label}`);
    }
    return { field, label, choices: rows };
  });

  const changes = read.schema.changes.map((row: HistoryRow): SchemaChange => {
    const title = names.get(`${row.subject}/${row.key}`) ?? subjects[row.subject];
    const stages = stageNames.get(row.key) ?? new Map<string, string>();
    return {
      id: String(row.id), when: salesReadText.when(row.at), who: row.who,
      actor: row.by === 'configuration' ? 'agent' : row.by,
      subject: row.created ? `${title} added` : title,
      undone: row.undone,
      // A redacted change can have no visible pairs. Keep its subject, actor and date.
      changes: Object.entries(fields).flatMap(([key, field]) => {
        const pair = row.changes[key];
        if (!pair) return [];
        return [{ field, from: displayValue(key, pair[0], stages), to: displayValue(key, pair[1], stages) }];
      }),
    };
  });
  // A project that uses none of these fields shows none of their names.
  const used = grouped.some(field => field.choices.length > 0) ? grouped : [];
  return { state: 'ready', pipelines, fields: used, brands, sources, changes };
}

type SettingsReads = SalesReadDependencies & Readonly<{
  configuration: (tenantId: string, projectId: string, options: SalesReadOptions) => Promise<unknown>;
}>;

/** The workspace supplies all three reads and the authenticated identity. */
export async function readSettingsSchema(
  scope: SalesScope, signal: AbortSignal, reads: SettingsReads,
): Promise<SchemaState> {
  const { tenantId, projectId, principalId: viewerId } = scope;
  try {
    const body = await guardedSalesReadCore(scope, signal,
      options => reads.configuration(tenantId, projectId, options), reads);
    if (!signal.aborted) return settingsSchema(body, { tenantId, projectId, viewerId });
  } catch (error) {
    if (!signal.aborted && error instanceof Error && error.name === 'APIError' && 'statusCode' in error &&
        (error.statusCode === 401 || error.statusCode === 403)) return { state: 'denied' };
  }
  return { state: 'unavailable' };
}
