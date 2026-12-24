/**
 * A consumer's navigation: which modules it uses, in which order, and
 * its words. Configuration only: it names module ids and word keys, imports no module and grants nothing; the web host
 * intersects it with the modules that are installed and the person's grants.
 */
export type NavProfile = Readonly<{
  /** Module ids in sidebar order. `core` is always first and cannot be left out. */
  modules: readonly string[];
  /** Areas this business does not show, e.g. `desk` where no mailbox is connected. Their pages keep their own checks. */
  without?: readonly string[];
  /** Words by key: `<area>` for an area, `<area>.<view>` for a view. An unknown key is refused when composing. */
  words?: Readonly<Record<string, string>>;
}>;

/** The path segment under which every consumer-owned section lives: `/desk/<project>/ext/<module id>/…`. */
export const CONSUMER_SEGMENT = 'ext';

/** The address of a consumer section's page: the only form of href a consumer module may use. */
export function consumerHref(projectId: string, moduleId: string, ...parts: readonly string[]): string {
  return ['', 'desk', projectId, CONSUMER_SEGMENT, moduleId, ...parts].map(encodeURIComponent).join('/');
}

/**
 * How a shipped section reads its own Django routes. The host gives the page this function, scoped
 * to `/apix/crm/tenants/<t>/projects/<p>/ext/<consumer>/`; the page names only the path under it ("deal-room/"). The
 * host owns the session, the gateway admission and the grant fence; the page owns parsing what comes back.
 */
export type ConsumerReadResult =
  | Readonly<{ status: 'ok'; body: unknown }>
  | Readonly<{ status: 'denied' | 'unavailable' }>;
export type ConsumerRead = (path: string, signal: AbortSignal) => Promise<ConsumerReadResult>;

// The module contract. The host's own modules (core, Sales, Calls) and a consumer's own modules are written
// against the same types; composing, matching and drawing them stays in the web host (`apps/web/app/_lib/nav`).

/** `group`: always open with its views (Desk's queues); `section`: one entry, its views as a group while open;
 *  `footer`: pinned at the bottom (Settings). */
export type NavPlacement = 'group' | 'section' | 'footer';
/** Does this view own the address? `rest` is the path after `/desk/<projectId>`. */
export type NavMatch = (rest: readonly string[], query: URLSearchParams) => boolean;

export type NavView = Readonly<{
  id: string;
  /** Neutral default word; a profile may replace it under the key `<area>.<view>`. */
  word: string;
  icon: string;
  href: (projectId: string) => string;
  match: NavMatch;
  /** Key of the count this view shows, if any (e.g. `queue.reply`). */
  count?: string;
  /**
   * The view stands for each item of a data collection (Sales: one entry per pipeline). With two or more items
   * it becomes one view per item, `<view>.<item>`, each at its own address (`?<param>=<item>`); the first item also owns
   * the bare address. With fewer it stays one view. The host reports the items (`reportCollection`); none: one view.
   */
  each?: Readonly<{ collection: string; param: string }>;
}>;
export type NavArea = Readonly<{
  id: string;
  word: string;
  icon: string;
  placement: NavPlacement;
  /** The grant that shows the area; none means it comes with the workspace. */
  grant?: string;
  /** The view a closed section's entry opens; the first view if not given. */
  entry?: string;
  /** Counts the closed entry shows, summed (Calls: live + needs follow-up); the open section shows its views' own. */
  count?: readonly string[];
  views: readonly NavView[];
}>;
/** `terms`: words the module's pages use that are no place in the sidebar (Sales: "Deals"), by key and default. */
export type NavModule = Readonly<{ id: string; areas: readonly NavArea[]; terms?: Readonly<Record<string, string>> }>;
