/** The way of a lead through one project, as Mermaid source written from the configuration itself. No React, no renderer. */
export type SchemeStage = Readonly<{ name: string; outcome: string; archived: boolean }>;
export type SchemeWords = Readonly<{ sources: string; leads: string; decide: string; add: string; refuse: string; closed: string; itself: string }>;

const SOURCES = 6;
const LINE = 22;

/** A name from the configuration is text and nothing else: what Mermaid reads as syntax becomes a look-alike. Long names wrap. */
export function schemeLabel(name: string): string {
  const plain = [...name].map(char => char < ' ' || char === '\u007f' ? ' ' : char).join('')
    .replace(/["`]/g, '\u2019').replace(/[([{]/g, '\u2768').replace(/[)\]}]/g, '\u2769')
    .replace(/</g, '\u2039').replace(/>/g, '\u203a').replace(/\|/g, '/').replace(/[;#\\]/g, ',').replace(/&/g, '+')
    .replace(/\s+/g, ' ').trim().slice(0, 80);
  const lines: string[] = [];
  for (const word of plain.split(' ')) {
    const last = lines.at(-1);
    if (last !== undefined && last.length + word.length < LINE) lines[lines.length - 1] = `${last} ${word}`;
    else lines.push(word);
  }
  return lines.join('<br/>') || '\u2026';
}

/** Top to bottom, because it stands in a column and on a phone. Archived stages and switched-off sources are not part of the way. */
export function schemeChart(
  { sources, pipeline, words, direct = false }: Readonly<{ sources: readonly string[]; /** Some source opens a deal without a decision. */ direct?: boolean; pipeline?: Readonly<{ name: string; stages: readonly SchemeStage[] }>; words: SchemeWords }>,
): string {
  const label = (text: string) => `"${schemeLabel(text)}"`;
  const lines = ['flowchart TD'];
  if (sources.length) {
    const shown = sources.slice(0, SOURCES);
    // One box with a list, not a box each: side by side they would make the drawing too small to read on a phone.
    const rows = [...shown.map(schemeLabel), ...(sources.length > shown.length ? [`and ${sources.length - shown.length} more`] : [])];
    lines.push(`subgraph from[${label(words.sources)}]`, `s["${rows.join('<br/>')}"]`);
    lines.push('end', `from --> lead([${label(words.leads)}])`);
  }
  lines.push(`lead([${label(words.leads)}]) --> decide{${label(words.decide)}}`);
  const stages = pipeline?.stages.filter(stage => !stage.archived) ?? [];
  const open = stages.filter(stage => stage.outcome === 'open');
  if (pipeline && open.length) {
    lines.push(`subgraph way[${label(pipeline.name)}]`, ...open.map((stage, i) => `t${i}[${label(stage.name)}]`),
      ...open.slice(1).map((_, i) => `t${i} --> t${i + 1}`), 'end', `decide -->|${label(words.add)}| way`);
    if (direct) lines.push(`lead -->|${label(words.itself)}| way`);
    stages.filter(stage => stage.outcome !== 'open').forEach((stage, i) => lines.push(`way --> f${i}([${label(stage.name)}])`));
  }
  lines.push(`decide -->|${label(words.refuse)}| closed([${label(words.closed)}])`);
  return lines.join('\n');
}
