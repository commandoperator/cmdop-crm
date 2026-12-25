/**
 * The headers of every answer. Scripts run by nonce only; the browser may speak to this page and to the deployment's
 * media server and to nothing else; nobody may frame it; the link itself is never sent on as a referrer.
 */
export function pageHeaders(nonce: string, media: string, development = false): Record<string, string> {
  const http = media.replace(/^wss:/, 'https:');
  return {
    'Content-Security-Policy': [
      "default-src 'none'", `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${development ? " 'unsafe-eval'" : ''}`, "style-src 'self' 'unsafe-inline'",
      "img-src 'self' data: blob:", "font-src 'self' data:", "media-src 'self' blob: mediastream:", "worker-src 'self' blob:",
      `connect-src 'self' ${media} ${http}`, "form-action 'none'", "base-uri 'none'", "frame-ancestors 'none'",
    ].join('; '),
    'Permissions-Policy': 'camera=(self), microphone=(self), display-capture=(self), screen-wake-lock=(self), geolocation=(), payment=(), usb=()',
    'Referrer-Policy': 'no-referrer',
    'X-Content-Type-Options': 'nosniff',
    'X-Robots-Tag': 'noindex, nofollow',
    'Cache-Control': 'private, no-store',
  };
}
