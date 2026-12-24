/** Shared by the Web host and instance profiles. An instance only supplies the features it uses. */
import type { ConsumerRead, NavModule, NavProfile } from './nav.ts';
import type { ObligationWords } from './obligations.ts';

/** What the host hands a shipped section's page. The page draws its own V2 columns inside the host's window. */
export type ConsumerPageProps = Readonly<{
  projectId: string;
  /** The address after `/desk/<project>/ext/<module>`, one decoded segment each. */
  path: readonly string[];
  query: URLSearchParams;
  /** Back from a list on the phone: the host's menu address. */
  openMenu: () => void;
  /** Reads under this deployment's own Django routes, through the host's session and gateway. */
  read: ConsumerRead;
}>;
/**
 * A React function component. Typed without React on purpose: this package stays configuration and imports no UI
 * library; the web host, which renders it, holds it as a React component.
 */
export type ConsumerPage = (props: ConsumerPageProps) => unknown;

/** One GET under this deployment's own Django prefix. No query; every path parameter is a UUID. */
export type ConsumerReadOperation = Readonly<{
  operationId: string;
  method: 'GET';
  /** `/apix/crm/tenants/{tenant_id}/projects/{project_id}/ext/<profile id>/…/` */
  path: string;
  pathParameters: Readonly<Record<string, Readonly<{ type: 'string'; format: 'uuid' }>>>;
  query: Readonly<Record<string, never>>;
}>;

/** The reads the deployment's sections make, as the gateway admits them. Django still checks every one. */
export type ConsumerReads = Readonly<{
  operations: readonly ConsumerReadOperation[];
  /** Pinned by the independent reviewer of `operations`, never computed by the author or at startup. */
  approvedSha256: string;
  /** Largest answer per operation ID, at most 128 KiB. */
  maxBytes: Readonly<Record<string, number>>;
  /** Rebuild the answer from its listed fields only, or null for any surprise. `parameters` holds the asked-for IDs. */
  project: (operationId: string, body: unknown, parameters: Readonly<Record<string, string>>) => object | null;
}>;

export type DeploymentProfile = Readonly<{
  /** The value of CRM_WEB_PROFILE that selects this profile: lowercase, a-z, 0-9 and '-'. */
  id: string;
  /** Require Django to name this profile on both workspace reads. Older installations allow a core-only answer. */
  requireNamedConsumer?: boolean;
  /** The brand shown before production (integration, rc). */
  brand: string;
  /** localStorage key of the theme choice; distinct per profile. */
  themeKey: string;
  nav: NavProfile;
  /**
   * Sections this deployment owns, written against the public module contract: each lives under
   * `/desk/<project>/ext/<module id>` (`consumerHref`), needs its own grant and is shown only where `nav.modules`
   * names it. The core's own profiles ship none; an instance's replacement package may.
   */
  modules?: readonly NavModule[];
  /** The page of each shipped module, by module id: the host draws it at `/desk/<project>/ext/<module>/…`. */
  pages?: Readonly<Record<string, ConsumerPage>>;
  /** Reads under this deployment's own Django routes; without them its pages show as unavailable. */
  reads?: ConsumerReads;
  words: ObligationWords;
  /** The Today page's lead line. */
  todayLead: string;
  /** Within a kind, items linked to a deal come first. */
  linkedFirst: boolean;
}>;
