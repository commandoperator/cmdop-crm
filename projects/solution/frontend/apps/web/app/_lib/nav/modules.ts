/**
 * The navigation modules this web host can install. Each module owns its places and their addresses; the
 * consumer profile picks among them. A consumer's own module lives with that consumer and uses the same contract.
 */
import { crmPaths, isCrmUuid } from '../routes.ts';
import type { NavMatch, NavModule } from './compose.ts';

const at = (...path: string[]): NavMatch => (rest) => rest.length === path.length && path.every((part, i) => rest[i] === part);
const query = (name: string, value: string, fallback: string): NavMatch => (_, params) => (params.get(name) ?? fallback) === value;
const both = (...checks: NavMatch[]): NavMatch => (rest, params) => checks.every((check) => check(rest, params));
const either = (...checks: NavMatch[]): NavMatch => (rest, params) => checks.some((check) => check(rest, params));
/** The inbox and an inquiry opened from it belong to the Desk. */
const desk: NavMatch = (rest) => rest.length === 0 || (rest.length === 2 && rest[0] === 'inquiries' && isCrmUuid(rest[1]));

const queues = [
  ['reply', 'Needs reply'], ['waiting', 'Waiting on them'], ['all', 'All mail'],
] as const;

/** The core: Desk with its queues, People with its views, Settings. Comes with every workspace. */
export const coreModule: NavModule = {
  id: 'core',
  // The phone's Back to the menu.
  terms: { menu: 'Menu' },
  areas: [
    {
      id: 'desk', word: 'Desk', icon: 'desk', placement: 'group',
      views: queues.map(([id, word]) => ({
        id, word, icon: id, href: (projectId: string) => crmPaths.deskQueue(projectId, id),
        match: both(desk, query('queue', id, 'reply')), count: `queue.${id}`,
      })),
    },
    {
      id: 'people', word: 'People', icon: 'people', placement: 'section',
      views: [
        { id: 'contact', word: 'Contacts', icon: 'view', href: (projectId) => crmPaths.peopleKind(projectId, 'contact'),
          match: both(at('people'), query('kind', 'contact', 'contact')) },
        { id: 'company', word: 'Companies', icon: 'view', href: (projectId) => crmPaths.peopleKind(projectId, 'company'),
          match: both(at('people'), query('kind', 'company', 'contact')) },
      ],
    },
    {
      id: 'settings', word: 'Settings', icon: 'settings', placement: 'footer',
      views: [{ id: 'settings', word: 'Settings', icon: 'settings', href: (projectId) => crmPaths.settings(projectId), match: at('settings') }],
    },
  ],
};

/** Sales: an optional module (Django `cmdop_crm.crm.apps.sales`, web `CRM_WEB_SALES_HOST`), shown with the `sales` grant. */
export const salesModule: NavModule = {
  id: 'sales',
  // A deal is no sidebar place, but People and the deal page name them.
  terms: { 'sales.deals': 'Deals', 'sales.deal': 'Deal' },
  areas: [{
    id: 'sales', word: 'Sales', icon: 'sales', placement: 'section', grant: 'sales',
    entry: 'pipeline',
    views: [
      { id: 'leads', word: 'Leads', icon: 'view', href: (projectId) => crmPaths.salesLeads(projectId), match: at('sales', 'leads') },
      // One entry per pipeline once the Pipeline page reports two or more; `?pipeline=<key>` reads that board.
      { id: 'pipeline', word: 'Pipeline', icon: 'view', each: { collection: 'sales.pipelines', param: 'pipeline' },
        href: (projectId) => crmPaths.salesPipeline(projectId),
        match: either(at('sales', 'pipeline'), (rest) => rest.length === 3 && rest[0] === 'sales' && rest[1] === 'deals' && isCrmUuid(rest[2])) },
    ],
  }],
};

const workLists = [
  ['ready', 'Ready to send'], ['follow_ups', 'Follow-ups due today'], ['new_leads', 'New leads'], ['held', 'Held for review'],
] as const;

/**
 * The engine's work lists: an optional module beside the Desk, on the inbox address with
 * `?queue=<list>`. Shown with the `sales` grant (follow-ups, leads and held leads are Sales records). No host installs
 * it yet: it waits for the engine's list reads in the web gateway, so a deployment without them has no trace of it.
 */
export const listsModule: NavModule = {
  id: 'lists',
  areas: [{
    id: 'lists', word: 'Today', icon: 'desk', placement: 'group', grant: 'sales',
    views: workLists.map(([id, word]) => ({
      id, word, icon: 'view', href: (projectId: string) => crmPaths.deskQueue(projectId, id),
      match: both(desk, query('queue', id, 'reply')), count: `lists.${id}`,
    })),
  }],
};

const callQueues = [['live', 'Live'], ['follow-up', 'Needs follow-up'], ['all', 'All calls']] as const;

/**
 * Calls: an optional module (Django `cmdop_crm.calls`, web `CRM_WEB_CALLS_HOST`), shown with the `calls` grant.
 * A deployment without calls never installs it, so its sidebar has no trace of calls. The closed entry counts what
 * waits for the person: live calls and calls with a guest not yet in People.
 */
export const callsModule: NavModule = {
  id: 'calls',
  areas: [{
    id: 'calls', word: 'Calls', icon: 'calls', placement: 'section', grant: 'calls',
    count: ['calls.live', 'calls.follow-up'],
    views: callQueues.map(([id, word]) => ({
      id, word, icon: 'view', href: (projectId: string) => crmPaths.callsQueue(projectId, id),
      match: both(at('calls'), query('queue', id, 'live')), count: id === 'all' ? undefined : `calls.${id}`,
    })),
  }],
};

/** Every module this host knows; a profile names among them. */
// An optional Inbox view of the current obligations. No engine lists or Sales access implied.
const briefModule: NavModule = {
  id: 'desk-brief',
  areas: [{
    id: 'brief', word: 'Overview', icon: 'desk', placement: 'group',
    views: [{
      id: 'morning', word: 'Morning brief', icon: 'desk',
      href: project => crmPaths.deskQueue(project, 'brief'),
      match: (rest, params) => !rest.length && params.size === 1 && params.get('queue') === 'brief',
    }],
  }],
};

export const navModules: readonly NavModule[] = [coreModule, briefModule, listsModule, salesModule, callsModule];
