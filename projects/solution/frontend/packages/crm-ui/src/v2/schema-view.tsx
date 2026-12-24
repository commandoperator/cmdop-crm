import { useState } from 'react';
import { useV2Labels } from './shell';
import { dealCountText } from './leads';
import { Button } from '@djangocfg/ui-core/components';

// Stages and field choices as they are, and the history of their changes.
// Nothing here edits them: an agent changes the deployment's configuration file and applies it with `configure`, which
// records every change with its actor and can undo it. This view only shows the result.

export type SchemaStage = Readonly<{
  key: string; name: string;
  /** `open`, or a final outcome (`won`, `lost`). */
  outcome: string;
  /** Forecast weight, 0–100. */
  weight: number;
  ownerOnly: boolean;
  archived: boolean;
  deals: number;
}>;
export type SchemaPipeline = Readonly<{ key: string; name: string; stages: readonly SchemaStage[] }>;
export type SchemaChoice = Readonly<{ key: string; label: string; enabled: boolean }>;
export type SchemaField = Readonly<{ field: string; label: string; choices: readonly SchemaChoice[] }>;

/** One recorded configuration change, as the engine keeps it (`SchemaChange`): who, what, from → to. */
export type SchemaChange = Readonly<{
  id: string;
  /** The host's words for when ("Today 10:42", "Mon 15 Dec"); the component reads no clock. */
  when: string;
  /** Display name of the person, configuration agent or service. */
  who: string;
  actor: 'person' | 'agent' | 'service';
  /** What changed, in the profile's words ("Stage Agreement sent", "Area choice Old Town"). */
  subject: string;
  changes: readonly Readonly<{ field: string; from: string; to: string }>[];
  /** The configuration commit the change came from, when it came from a file. */
  source?: string;
  undone?: boolean;
}>;

export type SchemaBrand = Readonly<{ key: string; name: string }>;
export type SchemaSource = Readonly<{
  key: string;
  name: string;
  brand: string | null;
  sender: 'brand' | 'per_lead' | 'arrived';
  replies: 'draft' | 'none' | 'timeline';
  enabled: boolean;
  pipelineKey: string;
  excludedMarkets: readonly string[];
  autopilot: boolean;
}>;

export type SchemaState =
  | Readonly<{
      state: 'ready';
      pipelines: readonly SchemaPipeline[];
      fields: readonly SchemaField[];
      changes: readonly SchemaChange[];
      /** Absent when the host only supplies stages and choices. An empty array is a completed read. */
      sources?: readonly SchemaSource[];
      brands?: readonly SchemaBrand[];
    }>
  | Readonly<{ state: 'loading' | 'unavailable' | 'denied' }>;

const how = 'Ask the assistant to propose an update. See Changes for the history.';

/** Stages of each pipeline in order, archived ones included, read only. */
export function StagesPane({ schema, ownerName = 'the owner' }: { schema: SchemaState; ownerName?: string }) {
  const { terms } = useV2Labels();
  const [current, setCurrent] = useState<string | null>(null);
  if (schema.state !== 'ready') return <Unread state={schema.state} what="stages" />;
  const pipeline = schema.pipelines.find((item) => item.key === current) ?? schema.pipelines[0];
  if (!pipeline) return <p className="v2-quiet">No pipelines yet.</p>;
  return (
    <section className="grid min-w-0 content-start gap-4" aria-label="Stages">
      <header className="v2-record-title"><h2>Stages</h2></header>
      {schema.pipelines.length > 1 ? (
        <div className="v2-move-actions" role="group" aria-label="Pipeline">
          {schema.pipelines.map((item) => (
            <Button key={item.key} size="sm" className="h-auto min-h-11 max-w-full whitespace-normal wrap-anywhere"
              variant={item.key === pipeline.key ? 'default' : 'outline'} aria-pressed={item.key === pipeline.key}
              onClick={() => setCurrent(item.key)}>{item.name}</Button>
          ))}
        </div>
      ) : <h3 className="wrap-anywhere">{pipeline.name}</h3>}
      {pipeline.stages.length === 0 ? <p className="v2-quiet">No stages yet.</p> : (
        <ol className="v2-schema-list" aria-label={`${pipeline.name} stages`}>
          {pipeline.stages.map((stage) => (
            <li key={stage.key} className="v2-schema-row" data-archived={stage.archived || undefined}>
              <div className="v2-schema-line">
                <span className="v2-line-main">{stage.name}{stage.archived ? <span className="v2-quiet"> · archived</span> : null}</span>
                <span className="v2-quiet">{[
                  stage.outcome !== 'open' ? `Final: ${stage.outcome}` : null, `${stage.weight}%`,
                  stage.ownerOnly ? `Only ${ownerName}` : null, dealCountText(stage.deals, terms),
                ].filter(Boolean).join(' · ')}</span>
              </div>
            </li>
          ))}
        </ol>
      )}
      <p className="v2-quiet v2-small">{how}</p>
    </section>
  );
}

/** The choices of each field in order; a retired choice stays on the deals that hold it. */
export function ChoicesPane({ schema }: { schema: SchemaState }) {
  const { terms } = useV2Labels();
  if (schema.state !== 'ready') return <Unread state={schema.state} what="field choices" />;
  return (
    <section className="grid content-start gap-4" aria-label="Field choices">
      <header className="v2-record-title"><h2>Field choices</h2></header>
      {schema.fields.length === 0 ? <p className="v2-quiet">No choices yet.</p> : null}
      {schema.fields.map((field) => (
        <section key={field.field} className="v2-block" aria-label={field.label}>
          <h3>{field.label}</h3>
          {field.choices.length === 0 ? <p className="v2-quiet">No choices yet.</p> : (
            <ol className="v2-schema-list" aria-label={`${field.label} choices`}>
              {field.choices.map((choice) => (
                <li key={choice.key} className="v2-schema-row" data-archived={!choice.enabled || undefined}>
                  <div className="v2-schema-line">
                    <span className="v2-line-main">{choice.label}{choice.enabled ? null : <span className="v2-quiet"> · retired</span>}</span>
                  </div>
                </li>
              ))}
            </ol>
          )}
        </section>
      ))}
      <p className="v2-quiet v2-small">Existing {terms.deals.toLowerCase()} keep retired choices. {how}</p>
    </section>
  );
}

const replyPolicy = { draft: 'Draft reply', none: 'Intake only', timeline: 'Timeline only' };

/** Sources come in display order. A brand alone does not choose the sending mailbox. */
export function SourcesPane({ schema }: { schema: SchemaState }) {
  if (schema.state !== 'ready') return <Unread state={schema.state} what="lead sources" />;
  if (!schema.sources) return <Unread state="unavailable" what="lead sources" />;
  const brands = new Map(schema.brands?.map(brand => [brand.key, brand]));
  const pipelines = new Map(schema.pipelines.map(pipeline => [pipeline.key, pipeline.name]));
  return (
    <section className="grid min-w-0 content-start gap-4" aria-label="Lead sources">
      <header className="v2-record-title"><h2>Lead sources</h2></header>
      {schema.sources.length === 0 ? <p className="v2-quiet">No lead sources configured.</p> : null}
      <ul className="v2-schema-list">
        {schema.sources.map(source => {
          const brand = source.brand ? brands.get(source.brand) : undefined;
          const sender = source.sender === 'arrived' ? 'Receiving mailbox'
            : source.sender === 'per_lead' ? 'Chosen per lead'
            : 'Brand mailbox';
          return (
            <li key={source.key} className="v2-schema-row">
              <details aria-label={source.name}>
                <summary className="cursor-pointer wrap-anywhere">
                  <strong>{source.name}</strong>
                  <span className="v2-quiet"> · {source.enabled ? replyPolicy[source.replies] : 'Disabled'}</span>
                  {source.enabled && source.replies === 'draft' ? (
                    <span className="v2-quiet v2-small block">{brand && source.sender === 'brand' ? brand.name : sender}</span>
                  ) : null}
                </summary>
                <dl className="v2-fields mt-2">
                  {(!source.enabled || source.replies !== 'draft') ? <div><dt>Handling</dt><dd>{replyPolicy[source.replies]}</dd></div> : null}
                  {source.brand ? <div><dt>Brand</dt><dd>{brand?.name ?? 'Brand unavailable'}</dd></div> : null}
                  {source.pipelineKey ? <div><dt>Pipeline</dt><dd>{pipelines.get(source.pipelineKey) ?? 'Pipeline unavailable'}</dd></div> : null}
                  {source.replies === 'draft' ? <>
                    <div><dt>Reply from</dt><dd>{sender}</dd></div>
                    <div><dt>Autopilot</dt><dd>{source.autopilot ? 'On' : 'Off'}</dd></div>
                  </> : null}
                  {source.excludedMarkets.length ? <div><dt>Excluded markets</dt><dd>{source.excludedMarkets.join(', ')}</dd></div> : null}
                </dl>
              </details>
            </li>
          );
        })}
      </ul>
      {schema.brands?.length ? (
        <section className="v2-block" aria-label="Brands">
          <h3>Brands</h3>
          <ul className="v2-schema-list">
            {schema.brands.map(brand => <li key={brand.key} className="wrap-anywhere">{brand.name}</li>)}
          </ul>
        </section>
      ) : null}
    </section>
  );
}

/** Keep the same attribution in the list and detail, including when the read hid an account address. */
export function changeByline({ who, actor, when }: SchemaChange) {
  const fallback = { person: 'Team member', agent: 'Configuration agent', service: 'Service account' };
  const hidden = who === 'Team member' || who.includes('@');
  const name = hidden ? fallback[actor]
    : actor === 'person' || who.toLowerCase().endsWith(` ${actor}`) ? who : `${who} (${actor})`;
  return `${name} · ${when}`;
}

/** Every configuration change, newest first: who (a person, service or configuration agent), what, from → to, and whether it was undone. */
export function SchemaChangesPane({ schema }: { schema: SchemaState }) {
  if (schema.state !== 'ready') return <Unread state={schema.state} what="changes" />;
  return (
    <section className="grid content-start gap-4" aria-label="Changes">
      <header className="v2-record-title"><h2>Changes</h2></header>
      {schema.changes.length === 0 ? <p className="v2-quiet">No changes since the configuration was first applied.</p> : (
        <ol className="v2-history v2-settings-history" aria-label="Configuration changes">
          {schema.changes.map((change) => (
            <li key={change.id}>
              <span className="v2-history-main">
                <span>{change.subject}</span>
                {change.changes.length ? (
                  <ul className="v2-history-changes" aria-label="Changed fields">
                    {change.changes.map((item) => <li key={item.field}>{item.field}: {item.from || 'empty'} → {item.to || 'empty'}</li>)}
                  </ul>
                ) : <span className="v2-quiet v2-small">Details unavailable</span>}
                {change.source ? <span className="v2-quiet v2-small">From {change.source}</span> : null}
                {change.undone ? <span className="v2-quiet">Undone</span> : null}
              </span>
              <span className="v2-history-side">
                <time>{changeByline(change)}</time>
              </span>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

function Unread({ state, what }: { state: 'loading' | 'unavailable' | 'denied'; what: string }) {
  return <p className="v2-quiet" role="status">{{ loading: `Reading the ${what}…`, unavailable: `The ${what} cannot be read right now.`, denied: `You do not have access to the ${what}.` }[state]}</p>;
}
