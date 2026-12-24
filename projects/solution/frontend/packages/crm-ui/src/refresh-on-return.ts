export function refreshOnReturn(check: () => void) {
  // A restored tab can become visible while another window still owns focus.
  const visible = () => { if (document.visibilityState === 'visible') check(); };
  const restore = (event: PageTransitionEvent) => { if (event.persisted) check(); };
  // Clicking into a new iframe gives it focus between pointerdown and click.
  // Replacing its controls then swallows that first click. Only a return needs a check.
  let entered = window === window.top || document.hasFocus();
  const focus = () => {
    if (entered) check();
    entered = true;
  };
  document.addEventListener('visibilitychange', visible);
  window.addEventListener('focus', focus);
  window.addEventListener('online', check);
  window.addEventListener('pageshow', restore);
  return () => {
    document.removeEventListener('visibilitychange', visible);
    window.removeEventListener('focus', focus);
    window.removeEventListener('online', check);
    window.removeEventListener('pageshow', restore);
  };
}
