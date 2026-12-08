import { CalendarClock, Check, Settings2, UserRound } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate, useOutletContext } from 'react-router-dom';
import { api, errorMessage, formatDate, type Preferences, type Session } from './api';
import { AccountFrame } from './auth';
import { Avatar, Loading, Retry, Status } from './ui';
import { FriendsPanel } from './features/friends/FriendsPanel';

export const preferencesKey = ['preferences'];

function PreferenceFields({ preferences }: { preferences?: Preferences }) {
  return <>
    <label>News interests
      <textarea name="description" rows={5} required minLength={3} maxLength={600}
        defaultValue={preferences?.description} placeholder="For example, clean energy, Formula 1, and AI policy in India." />
    </label>
    <label>Time zone
      <input name="timezone" required maxLength={64} spellCheck={false} defaultValue={preferences?.timezone || 'Asia/Kolkata'} />
    </label>
  </>;
}

export function Onboarding() {
  const navigate = useNavigate();
  const client = useQueryClient();
  const submit = useMutation({
    mutationFn: (body: object) => api<Preferences & { job_id: string }>('onboarding', { method: 'POST', body }),
    onSuccess: result => {
      client.setQueryData(preferencesKey, result);
      client.setQueryData<Session>(['session'], session => session && ({
        ...session, onboarding_required: false, first_generation_job_id: result.job_id,
      }));
      navigate('/feed', { replace: true });
    },
  });
  return <AccountFrame title="What do you follow?">
    <p className="auth-intro">Describe the news you want to see. Your daily briefing is prepared at midnight in your time zone.</p>
    <form className="fields" onSubmit={event => { event.preventDefault(); submit.mutate(Object.fromEntries(new FormData(event.currentTarget))); }}>
      <PreferenceFields />
      <Status error>{submit.error && errorMessage(submit.error)}</Status>
      <button className="button primary" type="submit" disabled={submit.isPending}>
        {submit.isPending ? 'Creating your search plan…' : 'Create my feed'}
      </button>
    </form>
  </AccountFrame>;
}

export function SettingsPage() {
  const session = useOutletContext<Session>();
  const preferences = useQuery({ queryKey: preferencesKey, queryFn: ({ signal }) => api<Preferences>('preferences', { signal }) });
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: (body: object) => api<Preferences>('preferences', { method: 'PATCH', body }),
    onSuccess: result => client.setQueryData(preferencesKey, result),
  });
  const linkGoogle = useMutation({
    mutationFn: () => api<{ authorization_url: string }>('auth/google/link', { method: 'POST' }),
    onSuccess: result => location.assign(result.authorization_url),
  });
  const name = session.display_name || session.username;
  return <main className="page settings-page" id="main-content">
    <div className="page-heading"><h1>Settings</h1><p>Manage your account and the news you follow.</p></div>
    <div className="settings-grid">
      <section className="surface settings-panel" aria-labelledby="profile-heading">
        <h2 id="profile-heading" className="section-title"><UserRound size={19} aria-hidden /> Profile</h2>
        <div className="profile-person"><Avatar name={name} url={session.avatar_url} large /><div><h3>{name}</h3><p>@{session.username}</p></div></div>
        <dl className="profile-details"><dt>Email</dt><dd>{session.email}</dd></dl>
        <div className="profile-connection">
          {session.google_linked ? <span className="profile-linked"><Check size={16} aria-hidden /> Google account linked</span>
            : <button className="button secondary" disabled={linkGoogle.isPending} onClick={() => linkGoogle.mutate()}>Link Google account</button>}
          <Status error>{linkGoogle.error && errorMessage(linkGoogle.error)}</Status>
        </div>
      </section>
      <section className="surface settings-panel" aria-labelledby="preferences-heading">
        <h2 id="preferences-heading" className="section-title"><Settings2 size={19} aria-hidden /> Feed preferences</h2>
        {preferences.isPending ? <Loading /> : preferences.isError ? <Retry message={errorMessage(preferences.error)} retry={() => void preferences.refetch()} /> :
          <form className="fields" onChange={() => { if (save.isSuccess || save.isError) save.reset(); }}
            onSubmit={event => { event.preventDefault(); save.mutate(Object.fromEntries(new FormData(event.currentTarget))); }}>
            <PreferenceFields preferences={preferences.data} />
            <p className="field-note"><CalendarClock size={18} aria-hidden /> Interest changes take effect at the next midnight refresh.</p>
            {preferences.data.pending_plan_at && <p className="pending-note">New plan starts {formatDate(preferences.data.pending_plan_at, {
              month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZone: preferences.data.timezone, timeZoneName: 'short',
            })}.</p>}
            <Status error={save.isError}>{save.isError ? errorMessage(save.error) : save.isSuccess ? 'Preferences saved.' : null}</Status>
            <button type="submit" className="button primary justify-self-start" disabled={save.isPending}>
              {save.isPending ? 'Saving changes…' : 'Save changes'}
            </button>
          </form>}
      </section>
    </div>
    <FriendsPanel />
  </main>;
}
