/** Django or the gateway says this person may not see this here: not signed in, no grant, or no such place for them. A lost connection is none of these. */
export function accessRefused(error: unknown): boolean {
  return error instanceof Error && 'statusCode' in error && (error.statusCode === 401 || error.statusCode === 403 || error.statusCode === 404);
}

/** No answer at all, or a server that could not answer: it says nothing about what the person may see. A wrong or refused answer is not this. */
export function noAnswer(error: unknown): boolean {
  return error instanceof Error && (error.name === 'NetworkError' || (error.name === 'APIError' && 'statusCode' in error && Number(error.statusCode) >= 500));
}
