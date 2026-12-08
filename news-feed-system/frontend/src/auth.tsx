import { Eye, EyeOff } from 'lucide-react';
import { useState, type FormEvent, type ReactNode } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { api, errorMessage } from './api';
import { Brand, Status } from './ui';

type AuthResult = { onboarding_required: boolean };

export function AccountFrame({ title, children }: { title: string; children: ReactNode }) {
  return <main className="auth-layout">
    <div className="auth-side">
      <div className="auth-brand"><Brand /></div>
      <section className="auth-panel" aria-labelledby="auth-title">
        <h1 id="auth-title">{title}</h1>
        {children}
      </section>
    </div>
    <div className="auth-photo" aria-hidden="true" />
  </main>;
}

function PasswordField({ registration }: { registration: boolean }) {
  const [visible, setVisible] = useState(false);
  return <label>Password
    <span className="password-field">
      <input name="password" type={visible ? 'text' : 'password'} autoComplete={registration ? 'new-password' : 'current-password'}
        minLength={registration ? 12 : undefined} maxLength={128} required placeholder={registration ? 'At least 12 characters' : 'Enter your password'} />
      <button type="button" className="icon-button" aria-label={visible ? 'Hide password' : 'Show password'} onClick={() => setVisible(!visible)}>
        {visible ? <EyeOff size={18} /> : <Eye size={18} />}
      </button>
    </span>
  </label>;
}

export function Credentials({ registration = false }: { registration?: boolean }) {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const client = useQueryClient();
  const [username, setUsername] = useState('');
  const [checked, setChecked] = useState('');
  const availability = useQuery({
    queryKey: ['username-availability', checked],
    queryFn: ({ signal }) => api<{ available: boolean }>(
      `auth/username-availability?${new URLSearchParams({ username: checked })}`, { signal },
    ),
    enabled: registration && Boolean(checked),
    retry: false,
    staleTime: 0,
  });
  const usernameAvailable = checked === username.toLowerCase() ? availability.data?.available : undefined;
  const submit = useMutation({
    mutationFn: (body: object) => api<AuthResult>(registration ? 'auth/register' : 'auth/login', { method: 'POST', body }),
    onSuccess: (result, body) => {
      if (registration) {
        const email = (body as { email: string }).email;
        sessionStorage.setItem('newsagent-verification-email', email);
        navigate('/verify-email');
      } else {
        client.clear();
        navigate(result.onboarding_required ? '/onboarding' : '/feed', { replace: true });
      }
    },
  });
  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    submit.mutate(Object.fromEntries(new FormData(event.currentTarget)));
  }
  return <AccountFrame title={registration ? 'Create your account' : 'Welcome back'}>
    <p className="auth-intro">{registration ? 'Set up a news feed around the topics you follow.' : 'Sign in to read your daily briefing.'}</p>
    <form className="fields" onSubmit={handleSubmit}>
      {registration ? <>
        <label>Username<input name="username" placeholder="Choose a username" autoComplete="username" minLength={3} maxLength={30}
          pattern="[A-Za-z][A-Za-z0-9_]{2,29}" required value={username} onChange={event => setUsername(event.target.value)}
          onBlur={event => { if (event.currentTarget.validity.valid) setChecked(event.currentTarget.value.toLowerCase()); }} /></label>
        <Status error={usernameAvailable === false}>{usernameAvailable === true ? 'Username available.' : usernameAvailable === false ? 'Username is already taken.' : null}</Status>
        <label>Email<input name="email" type="email" placeholder="you@example.com" autoComplete="email" required /></label>
      </> : <label>Username or email<input name="identifier" placeholder="Enter your username or email" maxLength={320} autoComplete="username" required /></label>}
      <PasswordField registration={registration} />
      <Status error>{submit.error && errorMessage(submit.error)}</Status>
      <button className="button primary w-full" type="submit" disabled={submit.isPending || usernameAvailable === false}>{submit.isPending ? 'Please wait…' : registration ? 'Create account' : 'Sign in'}</button>
    </form>
    <div className="divider"><span>or</span></div>
    <a className="button secondary w-full" href="/api/v1/auth/google"><span className="google-mark" aria-hidden>G</span> Continue with Google</a>
    <Status error>{params.get('google') === 'unavailable' && 'Google sign-in is currently unavailable.'}</Status>
    <p className="auth-links">{registration ? <>Already have an account? <Link to="/login">Sign in</Link></> : <>New to NewsAgent? <Link to="/register">Create an account</Link></>}</p>
    {!registration && <Link className="verify-link" to="/verify-email">Verify your email</Link>}
  </AccountFrame>;
}

export function VerifyEmail() {
  const navigate = useNavigate();
  const client = useQueryClient();
  const [email, setEmail] = useState(() => sessionStorage.getItem('newsagent-verification-email') || '');
  const verify = useMutation({
    mutationFn: (body: object) => api<AuthResult>('auth/verify-email', { method: 'POST', body }),
    onSuccess: (result) => {
      client.clear();
      sessionStorage.removeItem('newsagent-verification-email');
      navigate(result.onboarding_required ? '/onboarding' : '/feed', { replace: true });
    },
  });
  const resend = useMutation({ mutationFn: () => api('auth/resend-verification', { method: 'POST', body: { email } }) });
  return <AccountFrame title="Verify your email">
    <p className="auth-intro">Enter the six-digit code we sent to your inbox.</p>
    <form className="fields" onSubmit={event => { event.preventDefault(); verify.mutate(Object.fromEntries(new FormData(event.currentTarget))); }}>
      <label>Email<input name="email" type="email" autoComplete="email" value={email} onChange={event => setEmail(event.target.value)} required /></label>
      <label>Verification code<input name="code" inputMode="numeric" autoComplete="one-time-code" placeholder="000000" pattern="[0-9]{6}" maxLength={6} required /></label>
      <Status error>{verify.error && errorMessage(verify.error)}</Status>
      <button type="submit" className="button primary" disabled={verify.isPending}>{verify.isPending ? 'Verifying…' : 'Verify email'}</button>
      <button type="button" className="button secondary" disabled={resend.isPending} onClick={event => {
        const field = event.currentTarget.form?.elements.namedItem('email');
        if (field instanceof HTMLInputElement && field.reportValidity()) resend.mutate();
      }}>{resend.isPending ? 'Sending…' : 'Send another code'}</button>
    </form>
    <Status error={resend.isError}>{resend.isError ? errorMessage(resend.error) : resend.isSuccess ? 'If the email still needs verification, check your inbox.' : null}</Status>
    <p className="auth-links"><Link to="/login">Back to sign in</Link></p>
  </AccountFrame>;
}
