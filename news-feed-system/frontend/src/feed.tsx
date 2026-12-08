import { useEffect, useRef } from 'react';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import { CalendarClock, Link2, Newspaper, Settings2 } from 'lucide-react';
import { Link, useOutletContext, useParams } from 'react-router-dom';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { api, ApiError, errorMessage, formatDate, withCursor, type FeedCard, type FeedPage, type Generation, type NewsDetail, type Preferences, type Session } from './api';
import { preferencesKey } from './preferences';
import { BackToFeed, Loading, Retry, Status, StoryImage } from './ui';
import { Comments } from './features/comments/Comments';

const dateOptions = { month: 'short', day: 'numeric', year: 'numeric' } as const;
const feedKey = ['feed'];

function storyTitle(story: FeedCard) {
  return story.is_owner ? story.headline : `@${story.owner_name} · ${story.headline}`;
}

function StoryMetadata({ story, timeZone }: { story: FeedCard; timeZone?: string }) {
  return <div className="story-meta"><span>{story.is_owner ? 'Your briefing' : 'Friend’s briefing'}</span><span aria-hidden>·</span>
    <time dateTime={story.published_at}>{formatDate(story.published_at, { ...dateOptions, timeZone })}</time></div>;
}

function StoryCard({ story, timeZone, lead = false }: { story: FeedCard; timeZone: string; lead?: boolean }) {
  return <article className={lead ? 'story-card lead' : 'story-card'}>
    <Link to={`/news/${story.id}`} className="story-link">
      <div className="story-media"><StoryImage src={story.image_url} eager={lead} /></div>
      <div className="story-content"><StoryMetadata story={story} timeZone={timeZone} /><h3>{storyTitle(story)}</h3></div>
    </Link>
  </article>;
}

function groupStoriesByDay(stories: FeedCard[], timeZone: string) {
  const formatter = new Intl.DateTimeFormat(undefined, { ...dateOptions, timeZone });
  const days = new Map<string, FeedCard[]>();
  for (const story of stories) {
    const day = formatter.format(new Date(story.published_at));
    const group = days.get(day);
    if (group) group.push(story);
    else days.set(day, [story]);
  }
  return [...days];
}

export function Feed() {
  const session = useOutletContext<Session>();
  const client = useQueryClient();
  const prefs = useQuery({ queryKey: preferencesKey, queryFn: ({ signal }) => api<Preferences>('preferences', { signal }) });
  const feed = useInfiniteQuery({
    queryKey: feedKey,
    initialPageParam: null as string | null,
    queryFn: ({ pageParam, signal }) => api<FeedPage>(withCursor('feed', 'cursor', pageParam), { signal }),
    getNextPageParam: page => page.next_cursor,
    refetchInterval: 30_000,
  });
  const moreStories = useRef<HTMLButtonElement>(null);
  const { fetchNextPage, hasNextPage, isFetching, isFetchNextPageError } = feed;
  useEffect(() => {
    const button = moreStories.current;
    if (!button || !hasNextPage || isFetching || isFetchNextPageError || typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) {
        observer.disconnect();
        void fetchNextPage({ cancelRefetch: false });
      }
    }, { rootMargin: '0px 0px 320px' });
    observer.observe(button);
    return () => observer.disconnect();
  }, [fetchNextPage, hasNextPage, isFetching, isFetchNextPageError]);
  const job = useQuery({
    queryKey: ['generation', session.first_generation_job_id],
    queryFn: ({ signal }) => api<Generation>(`generation/${session.first_generation_job_id}`, { signal }),
    enabled: Boolean(session.first_generation_job_id),
    refetchInterval: query => query.state.data?.status === 'RUNNING' || query.state.data?.status === 'PENDING' ? 5000 : false,
  });
  const jobStatus = job.data?.status;
  useEffect(() => {
    if (jobStatus === 'COMPLETED') void client.invalidateQueries({ queryKey: feedKey });
  }, [client, jobStatus]);
  const timeZone = prefs.data?.timezone ?? 'Asia/Kolkata';
  const now = new Date().toISOString();
  const today = formatDate(now, { ...dateOptions, timeZone });
  const [[latestDate, latestStories] = ['', []], ...recentDays] = groupStoriesByDay(
    feed.data?.pages.flatMap(page => page.items) ?? [], timeZone,
  );
  const [lead, ...remaining] = latestStories;
  const preparing = Boolean(session.first_generation_job_id) && (job.isPending || jobStatus === 'PENDING' || jobStatus === 'RUNNING');
  return <main className="page feed-page" id="main-content">
    <div className="page-heading feed-heading">
      <time className="edition-date" dateTime={now}>{formatDate(now, {
        weekday: 'long', month: 'long', day: 'numeric', timeZone,
      })}</time>
      <h1>Your feed</h1>
      <p>The latest news, shaped by your interests.</p>
    </div>
    <div className="feed-grid">
      <aside className="feed-sidebar">
        <section className="surface sidebar-panel">
          <h2 className="section-title"><Settings2 size={18} aria-hidden /> Your interests</h2>
          {prefs.data ? <p className="interests">{prefs.data.description}</p> : <p>Choose the topics you want to follow.</p>}
          <Link className="text-link" to="/settings">Edit preferences</Link>
        </section>
        {prefs.data && <section className="surface sidebar-panel">
          <h2 className="section-title"><CalendarClock size={18} aria-hidden /> Next refresh</h2>
          <p><time dateTime={prefs.data.next_run_at}>{formatDate(prefs.data.next_run_at, {
            weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
            timeZone, timeZoneName: 'short',
          })}</time></p>
        </section>}
      </aside>
      <div className="stories">
        {feed.isPending ? <Loading>Loading your feed…</Loading> : feed.isError && !feed.data ? <Retry message={errorMessage(feed.error)} retry={() => void feed.refetch()} /> :
          lead ? <>
            <section className="stories" aria-labelledby="latest-feeds-heading">
              <h2 id="latest-feeds-heading" className={latestDate === today ? 'sr-only' : 'feed-day'}>{latestDate}</h2>
              <StoryCard story={lead} timeZone={timeZone} lead />
              {remaining.length > 0 && <div className="story-grid">{remaining.map(story => <StoryCard story={story} timeZone={timeZone} key={story.id} />)}</div>}
            </section>
            {recentDays.length > 0 && <section className="recent-feeds" aria-labelledby="recent-feeds-heading">
              <h2 id="recent-feeds-heading">Recent feeds</h2>
              {recentDays.map(([day, dayStories]) => <div className="stories" key={day}>
                <p className="feed-day">{day}</p>
                <div className="story-grid">{dayStories.map(story => <StoryCard story={story} timeZone={timeZone} key={story.id} />)}</div>
              </div>)}
            </section>}
            <Status error>{feed.isFetchNextPageError && errorMessage(feed.error)}</Status>
            {hasNextPage && <button ref={moreStories} className="button secondary load-more" disabled={isFetching}
              onClick={() => void fetchNextPage({ cancelRefetch: false })}>
              {feed.isFetchingNextPage ? 'Loading…' : 'Load older stories'}
            </button>}
          </> : <section className="surface empty feed-empty">
            <span className="empty-icon"><Newspaper size={25} aria-hidden /></span>
            <h2>{preparing ? 'Your first briefing is on its way' : 'No stories yet'}</h2>
            <p>{preparing ? 'Your feed will update when your briefing is ready.' : jobStatus === 'FAILED'
              ? 'Your first briefing could not be generated. Another run is scheduled at midnight.'
              : 'New briefings appear here after the midnight refresh.'}</p>
            {job.isError && <button className="button secondary" onClick={() => void job.refetch()}>Check generation status</button>}
            {!preparing && <button className="button secondary" onClick={() => void feed.refetch()}>Refresh feed</button>}
          </section>}
      </div>
    </div>
  </main>;
}

export function Article() {
  const { postId } = useParams();
  const session = useOutletContext<Session>();
  const details = useInfiniteQuery({
    queryKey: ['news', postId],
    initialPageParam: null as string | null,
    queryFn: ({ pageParam, signal }) => api<NewsDetail>(withCursor(`news/${encodeURIComponent(postId || '')}`, 'comments_cursor', pageParam), { signal }),
    getNextPageParam: page => page.next_comments_cursor,
  });
  const unavailable = details.error instanceof ApiError && [404, 422].includes(details.error.status);
  const story = unavailable ? undefined : details.data?.pages[0];
  const comments = details.data?.pages.flatMap(page => page.comments) || [];
  return <main className="page reader-page" id="main-content">
    <BackToFeed />
    {details.isPending ? <Loading>Loading this story…</Loading> : !story ? (
      unavailable
        ? <section className="surface empty"><h1>Story unavailable</h1><p>This story may have been removed or is no longer shared with you.</p></section>
        : <Retry message={errorMessage(details.error)} retry={() => void details.refetch()} />
    ) : <>
      <article aria-labelledby="article-title">
        <div className="article-header">
          <StoryMetadata story={story} />
          <h1 id="article-title">{storyTitle(story)}</h1>
        </div>
        <figure className="article-image"><StoryImage src={story.image_url} eager />
          {story.image_attribution && <figcaption>{story.image_attribution}</figcaption>}
        </figure>
        <div className="reader-grid">
          <div className="prose"><Markdown remarkPlugins={[remarkGfm]} skipHtml disallowedElements={['img']}>{story.body_markdown}</Markdown></div>
          <aside className="surface sidebar-panel sources">
            <h2 className="section-title">Original sources</h2>
            {story.sources.length ? <ul>{story.sources.map(source => <li key={source.url}>
              <a href={source.url} target="_blank" rel="noopener noreferrer">{source.title}<Link2 aria-hidden size={15} /></a>
              <span>{source.publisher || (source.source_type === 'youtube' ? 'YouTube' : new URL(source.url).hostname)}</span>
            </li>)}</ul> : <p>No sources are listed.</p>}
          </aside>
        </div>
      </article>
      <Comments key={story.id} postId={story.id} viewerId={session.user_id} comments={comments}
        loadMore={details.hasNextPage ? () => void details.fetchNextPage() : undefined}
        loadingMore={details.isFetchingNextPage} loadError={details.isFetchNextPageError ? details.error : null} />
    </>}
  </main>;
}
