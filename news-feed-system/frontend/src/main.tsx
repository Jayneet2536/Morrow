import '@fontsource-variable/manrope';
import '@fontsource-variable/newsreader';
import './styles.css';

import { StrictMode, useEffect } from 'react';
import { createRoot } from 'react-dom/client';
import { QueryCache, QueryClient, QueryClientProvider, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { LayoutList, LogOut, Settings2 } from 'lucide-react';
import { BrowserRouter, Link, Navigate, NavLink, Outlet, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { ApiError, api, errorMessage, type Session } from './api';
import { AccountFrame, Credentials, VerifyEmail } from './auth';
import { Article, Feed } from './feed';
import { Onboarding, SettingsPage } from './preferences';
import { Avatar, Brand, Loading, Retry, Status } from './ui';
import { usePendingFriendRequests } from './features/friends/FriendsPanel';

const queryClient = new QueryClient({
  queryCache: new QueryCache({
    onError: (error, query) => {
      if (error instanceof ApiError && error.status === 401 && query.queryKey[0] !== 'session') {
        void queryClient.invalidateQueries({ queryKey: ['session'] });
      }
    },
  }),
  defaultOptions: { queries: {
    retry: (attempt, error) => attempt < 1 && (!(error instanceof ApiError) || error.status === 0 || error.status >= 500),
  } },
});

function AppShell({ session }: { session: Session }) {
  const navigate = useNavigate();
  const client = useQueryClient();
  const pending = usePendingFriendRequests().data?.count ?? 0;
  const logout = useMutation({
    mutationFn: () => api('auth/logout', { method: 'POST' }),
    onSuccess: () => {
      client.clear();
      navigate('/login', { replace: true });
    },
  });
  const name = session.display_name || session.username;
  return <>
    <a className="skip-link" href="#main-content">Skip to content</a>
    <header className="topbar"><div className="topbar-inner">
      <Brand />
      <nav aria-label="Main navigation">
        <NavLink to="/feed"><LayoutList size={17} aria-hidden /> Feed</NavLink>
        <NavLink to="/settings" aria-label={pending ? `Settings, ${pending} pending friend ${pending === 1 ? 'request' : 'requests'}` : 'Settings'}>
          <Settings2 size={17} aria-hidden /> Settings {pending > 0 && <span className="request-count" aria-hidden>{pending}</span>}
        </NavLink>
      </nav>
      <div className="account-controls">
        <Link to="/settings" className="account-link" aria-label={`Settings for ${name}`}>
          <Avatar name={name} url={session.avatar_url} /><span>{name}</span>
        </Link>
        <button type="button" className="icon-button logout" aria-label="Sign out" title="Sign out" disabled={logout.isPending} onClick={() => logout.mutate()}><LogOut size={18} aria-hidden /></button>
      </div>
    </div></header>
    {logout.error && <div className="page"><Status error>{errorMessage(logout.error)}</Status></div>}
    <Outlet context={session} />
  </>;
}

function Protected() {
  const location = useLocation();
  const session = useQuery({ queryKey: ['session'], queryFn: ({ signal }) => api<Session>('auth/session', { signal }), staleTime: 30_000 });
  if (session.isPending) return <main className="page"><Loading>Opening NewsAgent…</Loading></main>;
  if (session.isError) {
    if (session.error instanceof ApiError && session.error.status === 401) return <Navigate to="/login" replace />;
    return <main className="page"><Retry message={errorMessage(session.error)} retry={() => void session.refetch()} /></main>;
  }
  if (session.data.onboarding_required) return location.pathname === '/onboarding' ? <Onboarding /> : <Navigate to="/onboarding" replace />;
  if (location.pathname === '/' || location.pathname === '/onboarding') return <Navigate to="/feed" replace />;
  return <AppShell session={session.data} />;
}

function App() {
  const { pathname } = useLocation();
  useEffect(() => { window.scrollTo(0, 0); }, [pathname]);
  return <Routes>
    <Route path="/login" element={<Credentials key="login" />} />
    <Route path="/register" element={<Credentials key="register" registration />} />
    <Route path="/verify-email" element={<VerifyEmail />} />
    <Route element={<Protected />}>
      <Route path="/" />
      <Route path="/onboarding" />
      <Route path="/feed" element={<Feed />} />
      <Route path="/news/:postId" element={<Article />} />
      <Route path="/settings" element={<SettingsPage />} />
    </Route>
    <Route path="*" element={<AccountFrame title="Page unavailable"><Link className="button secondary" to="/">Return to NewsAgent</Link></AccountFrame>} />
  </Routes>;
}

createRoot(document.getElementById('root')!).render(
  <StrictMode><QueryClientProvider client={queryClient}><BrowserRouter><App /></BrowserRouter></QueryClientProvider></StrictMode>,
);
