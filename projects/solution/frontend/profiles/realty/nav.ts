import type { NavProfile } from '../nav.ts';
import { ownerName } from './owner.ts';

/**
 * Realty: the core and Sales. Calls is named here but stays absent until the host
 * installs it.
 *
 * Words: a lead is an
 * "Inquiry" (the Realty Django consumer's lead label is "Property inquiry"), a deal is an "Opportunity" (the word the
 * Realty Desk already uses, so one profile says one thing). "Sales" and the pipeline names (Buyers, Sellers,
 * Developers, Referral partners) stay: the pipelines come from the Realty Django configuration.
 */
export const realtyNav: NavProfile = {
  // The engine's work lists beside the Desk; the word used for the held list.
  modules: ['core', 'desk-brief', 'lists', 'sales', 'calls'],
  words: { 'lists.held': `Held for ${ownerName}`, 'sales.leads': 'Inquiries', 'sales.deals': 'Opportunities', 'sales.deal': 'Opportunity' },
};
