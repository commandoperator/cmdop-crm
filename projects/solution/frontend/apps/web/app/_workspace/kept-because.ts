/** The reason in Django's 422, or null for any other failure. */
export function refusalReason(error: unknown): string | null {
  if (!(error instanceof Error) || error.name !== 'APIError' || !('statusCode' in error) || error.statusCode !== 422) return null;
  const reason = 'response' in error ? (error.response as { reason?: unknown } | null)?.reason : undefined;
  return typeof reason === 'string' ? reason : null;
}

/** Why Django kept a person in People. Null for any other failure. */
export function keptBecause(error: unknown): 'in-deal' | 'marked' | null {
  const reason = refusalReason(error);
  return reason === 'do_not_contact' ? 'marked' : reason === 'open_deal' ? 'in-deal' : null;
}
