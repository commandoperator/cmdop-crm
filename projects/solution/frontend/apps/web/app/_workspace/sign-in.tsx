'use client';

import { useCallback } from 'react';
import { useAppT } from '@djangocfg/i18n';
import { AuthLayout } from '@djangocfg/layouts';
import { useAuth } from '@djangocfg/api/auth';

// A generated picture.
export const signInBackground = {
  enabled: true,
  imageUrl: '/auth/sign-in.jpg',
  gradient: '',
  overlay: '',
  blur: '0px',
};

// The framework's sign-in page. After sign-in the visitor returns to the desk.
export function CrmSignIn({ sourceUrl = "/" }: { sourceUrl?: string }) {
  const { routes } = useAuth();
  const t = useAppT();
  const codeLabel = t('layouts.auth.otp.title');
  // Layouts 2.1.758 mounts an unnamed input after the email step. Keep the
  // framework's field and error description, and defer to any native label.
  const labelCode = useCallback((root: HTMLDivElement) => {
    let named: HTMLInputElement | undefined;
    const ensureName = () => {
      const input = root.querySelector<HTMLInputElement>('input[autocomplete="one-time-code"]');
      if (input && !input.labels?.length && !input.hasAttribute('aria-labelledby') && !input.hasAttribute('aria-label')) {
        input.setAttribute('aria-label', codeLabel);
        named = input;
      }
    };
    ensureName();
    const observer = new MutationObserver(ensureName);
    observer.observe(root, { childList: true, subtree: true });
    return () => {
      observer.disconnect();
      if (named?.getAttribute('aria-label') === codeLabel) named.removeAttribute('aria-label');
    };
  }, [codeLabel]);

  return (
    <div ref={labelCode}>
      <AuthLayout sourceUrl={sourceUrl} redirectUrl={routes.defaultCallback} background={signInBackground} />
    </div>
  );
}
