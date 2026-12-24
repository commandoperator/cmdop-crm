'use client';

import { useAuth } from '@djangocfg/api/auth';
import {
  AuthButton, AuthContainer, AuthError, AuthHeader, AuthLink, AuthShell, AuthTopBar,
} from '@djangocfg/layouts';
import { Input } from '@djangocfg/ui-core';
import { productionBrand } from '@reforms-crm/deployment-profiles';
import { useState, type FormEvent } from 'react';

import { crmPaths } from '../_lib/routes';
import { signInBackground } from './sign-in';

// AuthLayout always mounts the OTP flow. A preview signs its test accounts in here, with a password.
export function RcSignIn({ liveOrigin }: { liveOrigin: string | null }) {
  const { login } = useAuth();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const form = new FormData(event.currentTarget);
    setPending(true);
    setError('');
    try {
      const result = await login(String(form.get('email')), String(form.get('password')), { redirectUrl: crmPaths.projects() });
      if (!result.success || result.requires_2fa) {
        setError(result.requires_2fa ? 'This account requires an additional verification step.' : 'Sign-in failed.');
      }
    } catch { setError('Sign-in failed.'); }
    finally { setPending(false); }
  }
  return (
    <main>
      <AuthShell variant="fullsplit" background={signInBackground} topBar={<AuthTopBar />}>
        <AuthContainer step="identifier">
          <AuthHeader title={`Sign in to ${productionBrand}`} subtitle="This preview is for test accounts only." />
          {liveOrigin && (
            <AuthLink href={liveOrigin + crmPaths.auth()}>
              Sign in with Google on {new URL(liveOrigin).hostname}
            </AuthLink>
          )}
          <form method="post" className="auth-form-group" onSubmit={submit}>
            <label className="grid gap-1 text-sm">
              Email
              <Input className="auth-input" type="email" name="email" autoComplete="username" required />
            </label>
            <label className="grid gap-1 text-sm">
              Password
              <Input className="auth-input" type="password" name="password" autoComplete="current-password" required />
            </label>
            <AuthError message={error} />
            <AuthButton loading={pending}>Sign in</AuthButton>
          </form>
        </AuthContainer>
      </AuthShell>
    </main>
  );
}
