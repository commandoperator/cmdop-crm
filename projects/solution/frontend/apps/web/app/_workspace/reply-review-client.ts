import { djangoFetch } from '@djangocfg/api';
import type { ReplyReviewClient, ReplyReviewScope, SelectedConfirmation, SelectedReceipt, SelectedReview } from '@reforms-crm/ui';

// Same-origin gateway routes. The Review, confirmation and receipt operations are not in the generated client: Django
// mounts them only with a qualified review host. djangoFetch carries the session and returns an APIError on HTTP errors.
const base = ({ tenantId, projectId, sourceId }: ReplyReviewScope) =>
  `/apix/crm/tenants/${tenantId}/projects/${projectId}/inquiries/${sourceId}`;

const post = <T,>(url: string, body: Record<string, string>) => djangoFetch<T>(url, {
  method: 'POST', body: JSON.stringify(body), headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
  cache: 'no-store', expectedStatus: 200,
});

export const replyReviewClient: ReplyReviewClient = {
  present: (scope, body) => post<SelectedReview>(`${base(scope)}/review/`, body),
  confirm: (scope, body) => post<SelectedConfirmation>(`${base(scope)}/confirm/`, body),
  receipt: (scope, intentId) => djangoFetch<SelectedReceipt>(`${base(scope)}/receipts/${intentId}/`, {
    method: 'GET', headers: { Accept: 'application/json' }, cache: 'no-store', expectedStatus: 200,
  }),
};
