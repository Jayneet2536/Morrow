import { useState, type ReactNode } from 'react';
import { useInfiniteQuery, useMutation, useQuery, useQueryClient, type InfiniteData } from '@tanstack/react-query';
import { Bell, Search, UsersRound } from 'lucide-react';
import { api, errorMessage, type FeedPage } from '../../api';
import { Avatar, Loading, Status } from '../../ui';
import { sendFriendRequest, type Relationship } from './requests';

type Person = { id: string; username: string; display_name: string | null; avatar_url: string | null };
type SearchMatch = Person & { relationship: Relationship };
type Page = { items: Person[]; next_cursor: string | null };
type Action = 'send' | 'accept' | 'ignore' | 'cancel' | 'remove';

export function usePendingFriendRequests() {
  return useQuery({
    queryKey: ['social', 'count'],
    queryFn: ({ signal }) => api<{ count: number }>('social/requests/count', { signal }),
    refetchInterval: 15_000,
  });
}

function useConnections(group: 'incoming' | 'outgoing' | 'friends') {
  return useInfiniteQuery({
    queryKey: ['social', group],
    initialPageParam: null as string | null,
    queryFn: ({ pageParam, signal }) => {
      const params = new URLSearchParams();
      if (group !== 'friends') params.set('direction', group);
      if (pageParam) params.set('after', pageParam);
      return api<Page>(`social/${group === 'friends' ? 'friends' : 'requests'}?${params}`, { signal });
    },
    getNextPageParam: page => page.next_cursor,
    refetchInterval: group === 'friends' ? 30_000 : 15_000,
  });
}

function PersonRow({ person, actions }: { person: Person; actions?: ReactNode }) {
  const name = person.display_name || person.username;
  return <li className="friend-row">
    <Avatar name={name} url={person.avatar_url} />
    <div className="friend-person">
      {person.display_name && <strong>{person.display_name}</strong>}
      <span className={person.display_name ? 'friend-username' : 'friend-name'}>@{person.username}</span>
    </div>
    <div className="friend-actions">{actions}</div>
  </li>;
}

function ConnectionList({ group, title, empty, actions }: {
  group: 'incoming' | 'outgoing' | 'friends';
  title: string;
  empty: string;
  actions: (person: Person) => ReactNode;
}) {
  const connections = useConnections(group);
  const people = connections.data?.pages.flatMap(page => page.items) ?? [];
  return <section className="connection-list" aria-labelledby={`friend-group-${group}`}>
    <h3 id={`friend-group-${group}`}>{title}</h3>
    {connections.isPending ? <Loading /> : connections.isError && !people.length
      ? <><Status error>{errorMessage(connections.error)}</Status><button className="button secondary" onClick={() => void connections.refetch()}>Try again</button></>
      : people.length
        ? <ul>{people.map(person => <PersonRow key={person.id} person={person} actions={actions(person)} />)}</ul>
        : <p className="friends-hint">{empty}</p>}
    {connections.isFetchNextPageError && <Status error>{errorMessage(connections.error)}</Status>}
    {connections.hasNextPage && <button type="button" className="button secondary" disabled={connections.isFetchingNextPage}
      onClick={() => void connections.fetchNextPage()}>Load more</button>}
  </section>;
}

export function FriendsPanel() {
  const client = useQueryClient();
  const [search, setSearch] = useState('');
  const pendingCount = usePendingFriendRequests().data?.count ?? 0;
  const results = useQuery({
    queryKey: ['social', 'people', search],
    queryFn: ({ signal }) => api<SearchMatch[]>(`social/people?${new URLSearchParams({ q: search })}`, { signal }),
    enabled: search.length >= 2,
  });
  const change = useMutation({
    mutationFn: ({ action, id }: { action: Action; id: string }) => {
      switch (action) {
        case 'send': return sendFriendRequest(id);
        case 'accept':
        case 'ignore': return api(`social/requests/${id}/${action}`, { method: 'POST' });
        case 'cancel': return api(`social/requests/${id}`, { method: 'DELETE' });
        case 'remove': return api(`social/friends/${id}`, { method: 'DELETE' });
      }
    },
    onSuccess: (_result, { action, id }) => {
      if (action === 'remove') {
        client.setQueriesData<InfiniteData<FeedPage>>(
          { queryKey: ['feed'] }, data => data && ({
            ...data, pages: data.pages.map(page => ({ ...page, items: page.items.filter(item => item.owner_id !== id) })),
          }),
        );
        client.removeQueries({ queryKey: ['news'] });
        client.removeQueries({ queryKey: ['comments'] });
      }
      void client.invalidateQueries({ queryKey: ['social'] });
      void client.invalidateQueries({ queryKey: ['feed'] });
    },
    onError: () => void client.invalidateQueries({ queryKey: ['social'] }),
  });

  function actionButton(person: Person, action: Action, text: string, primary = false) {
    return <button type="button" className={`button ${primary ? 'primary' : 'secondary'}`}
      aria-label={`${text} @${person.username}`} disabled={change.isPending}
      onClick={() => change.mutate({ action, id: person.id })}>{text}</button>;
  }

  return <section className="surface settings-panel friends-panel" id="friends-settings" aria-labelledby="friends-heading">
    <h2 className="section-title" id="friends-heading"><UsersRound size={19} aria-hidden /> Friends</h2>
    <div className="friends-grid">
      <div>
        <form className="fields" onSubmit={event => {
          event.preventDefault();
          const query = String(new FormData(event.currentTarget).get('username') || '').trim();
          if (query === search) void results.refetch();
          else setSearch(query);
        }}>
          <label htmlFor="friend-search-username">Find people by username</label>
          <div className="friend-search">
            <input id="friend-search-username" name="username" placeholder="Enter a username" autoComplete="off" minLength={2} maxLength={30}
              pattern="[A-Za-z0-9_]{2,30}" required />
            <button className="button primary" type="submit" aria-label="Search for users"><Search size={17} aria-hidden /> Search</button>
          </div>
        </form>
        <Status error>{change.error && errorMessage(change.error)}</Status>
        <Status>{change.isSuccess && ({ send: 'Friend request sent.', accept: 'Friend request accepted.', ignore: 'Friend request ignored.', cancel: 'Friend request cancelled.', remove: 'Friend removed.' })[change.variables.action]}</Status>
        {search && (results.isPending ? <Loading>Searching…</Loading> : results.isError
          ? <Status error>{errorMessage(results.error)}</Status> : results.data?.length
            ? <ul className="friend-results">{results.data.map(person => <PersonRow key={person.id} person={person} actions={
              person.relationship === 'none' ? actionButton(person, 'send', 'Send request') :
              <span className="friends-hint">{{ sent: 'Request sent', received: 'Request received', friends: 'Friends' }[person.relationship]}</span>
            } />)}</ul> : <p className="friends-hint friend-results">No users found.</p>)}
        <ConnectionList group="friends" title="Your friends" empty="You haven’t added anyone yet."
          actions={person => actionButton(person, 'remove', 'Remove friend')} />
      </div>
      <div>
        <div className="request-notice">
          <Bell size={17} aria-hidden /> <span role="status">{pendingCount ? `${pendingCount} new friend ${pendingCount === 1 ? 'request' : 'requests'}` : 'Friend requests'}</span>
        </div>
        <ConnectionList group="incoming" title="Incoming requests" empty="No incoming requests."
          actions={person => <>{actionButton(person, 'accept', 'Accept', true)}{actionButton(person, 'ignore', 'Ignore')}</>} />
        <ConnectionList group="outgoing" title="Sent requests" empty="No sent requests."
          actions={person => actionButton(person, 'cancel', 'Cancel')} />
      </div>
    </div>
  </section>;
}
