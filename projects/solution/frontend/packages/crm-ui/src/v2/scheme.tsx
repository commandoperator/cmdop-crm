import { useEffect, useState } from 'react';
import { diagramPlugin } from '@djangocfg/widget-media/diagram';
import { Button } from '@djangocfg/ui-core/components';
import { useV2Labels } from './shell';
import { schemeChart } from './scheme-chart';
import type { SchemaState } from './schema-view';

// Settings, "How it works": the way of a lead through this project, drawn from the configuration that is in force. Nobody draws or
// edits it, so it cannot fall behind. The same way stands below in words: the picture is never the only place that says it.

function Drawing({ chart, label }: { chart: string; label: string }) {
  const [svg, setSvg] = useState<string | null>(null);
  useEffect(() => {
    let current = true;
    // The parser loads with the first drawing only. Without it the words below are the page.
    diagramPlugin.getMermaid().render('settings-scheme', chart)
      .then(done => { if (current) setSvg(done.svg); }, () => { if (current) setSvg(null); });
    return () => { current = false; };
  }, [chart]);
  // Names are escaped by the renderer and stripped of syntax by `schemeLabel`; both are tested.
  return svg ? <div className="v2-scheme" role="img" aria-label={label} dangerouslySetInnerHTML={{ __html: svg }} /> : null;
}

const list = (names: readonly string[]) => names.join(', ');

export function SchemePane({ schema }: { schema: SchemaState }) {
  const { terms } = useV2Labels();
  const [current, setCurrent] = useState<string | null>(null);
  if (schema.state !== 'ready') {
    return <p className="v2-quiet" role="status">{{ loading: 'Reading the configuration…', unavailable: 'The configuration cannot be read right now.', denied: 'You do not have access to the configuration.' }[schema.state]}</p>;
  }
  const pipeline = schema.pipelines.find(item => item.key === current) ?? schema.pipelines[0];
  const sources = schema.sources ?? [];
  const on = sources.filter(source => source.enabled), off = sources.filter(source => !source.enabled);
  // The engine opens a deal without a person only for a source that drafts replies and names its pipeline.
  const alone = on.filter(source => source.replies === 'draft' && source.pipelineKey && source.pipelineKey === pipeline?.key);
  const stages = pipeline?.stages.filter(stage => !stage.archived) ?? [];
  const open = stages.filter(stage => stage.outcome === 'open'), final = stages.filter(stage => stage.outcome !== 'open');
  const deal = terms.deal.toLowerCase(), leads = terms.leads.toLowerCase();
  return (
    <section className="grid min-w-0 content-start gap-4" aria-label="How it works">
      <header className="v2-record-title"><h2>How it works</h2></header>
      {schema.pipelines.length > 1 ? (
        <div className="v2-move-actions" role="group" aria-label={terms.pipeline}>
          {schema.pipelines.map(item => (
            <Button key={item.key} size="sm" className="h-auto min-h-11 max-w-full whitespace-normal wrap-anywhere"
              variant={item.key === pipeline?.key ? 'default' : 'outline'} aria-pressed={item.key === pipeline?.key}
              onClick={() => setCurrent(item.key)}>{item.name}</Button>
          ))}
        </div>
      ) : null}
      <Drawing label={`The way of a lead${pipeline ? ` through ${pipeline.name}` : ''}, described below`}
        chart={schemeChart({ sources: on.map(source => source.name), pipeline, words: {
          sources: 'Lead sources', leads: terms.leads, decide: 'You decide', add: 'Add to CRM', refuse: 'Not a fit or spam', closed: 'Out of the list', itself: 'Without asking',
        }, direct: alone.length > 0 })} />
      <section className="v2-block" aria-label="In words">
        <h3>In words</h3>
        <ol className="v2-scheme-steps">
          <li>{on.length ? `New ${leads} come from: ${list(on.map(source => source.name))}.` : `No lead source is switched on.`}
            {off.length ? <span className="v2-quiet"> Switched off: {list(off.map(source => source.name))}.</span> : null}</li>
          <li>You look at each one. “Add to CRM” creates the person and the {deal}; “Not a fit” and “Spam” take it out of the list.
            {alone.length ? <span className="v2-quiet"> Set to open {terms.deals.toLowerCase()} without asking: {list(alone.map(source => source.name))}.</span> : null}</li>
          <li>{open.length ? `A new ${deal} starts at ${open[0]!.name}${open.length > 1 ? ` and goes on through ${list(open.slice(1).map(stage => stage.name))}` : ''}.` : `No stages are set up yet.`}</li>
          {final.length ? <li>It ends as {list(final.map(stage => stage.name))}.</li> : null}
        </ol>
      </section>
      <p className="v2-quiet v2-small">Drawn from the current settings. Ask the assistant to propose an update.</p>
    </section>
  );
}
