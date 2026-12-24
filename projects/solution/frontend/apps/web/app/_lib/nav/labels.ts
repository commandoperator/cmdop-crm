import { navWord, type NavRegistry } from './compose.ts';

/**
 * The page words (crm-ui `V2LabelsProvider`) from the same composed
 * registry as the sidebar, so a consumer profile sets a word once and both read it. Structural: the shape of crm-ui's
 * `V2LabelsInput`, without importing the UI package. A key the composition lacks (Sales not installed) keeps
 * crm-ui's neutral default.
 */
export function pageLabels(registry: NavRegistry) {
  const has = (key: string) => key in registry.words || key in registry.terms ||
    registry.areas.some((area) => area.id === key || area.views.some((view) => `${area.id}.${view.id}` === key));
  const pick = <K extends string>(entries: readonly (readonly [K, string])[]) => Object.fromEntries(
    entries.filter(([, key]) => has(key)).map(([name, key]) => [name, wordFor(registry, key)]),
  ) as Partial<Record<K, string>>;
  return {
    ...pick([['desk', 'desk'], ['menu', 'menu']] as const),
    queues: pick([['reply', 'desk.reply'], ['waiting', 'desk.waiting'], ['all', 'desk.all'], ['ready', 'lists.ready'],
      ['follow_ups', 'lists.follow_ups'], ['new_leads', 'lists.new_leads'], ['held', 'lists.held']] as const),
    sections: pick([['people', 'people'], ['sales', 'sales'], ['settings', 'settings']] as const),
    terms: pick([['leads', 'sales.leads'], ['pipeline', 'sales.pipeline'], ['deals', 'sales.deals'], ['deal', 'sales.deal']] as const),
  };
}

function wordFor(registry: NavRegistry, key: string): string {
  const [areaId, viewId] = key.split('.');
  const area = registry.areas.find((item) => item.id === areaId);
  const declared = viewId ? area?.views.find((view) => view.id === viewId)?.word : area?.word;
  return navWord(registry, key, declared ?? key);
}
