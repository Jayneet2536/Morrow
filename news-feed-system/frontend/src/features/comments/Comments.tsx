import { useState } from 'react';
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { MessageCircle } from 'lucide-react';
import { api, ApiError, errorMessage, formatDate, withCursor, type Comment, type CommentPage } from '../../api';
import { Avatar, Loading, Status } from '../../ui';
import { lookupRelationships, sendFriendRequest, type Relationship } from '../friends/requests';
import { refreshCommentThread, useLiveComments } from './live';

type Change = { type: 'create'; body: string; parentId: string | null } | { type: 'remove'; id: string };
type Thread = {
  postId: string;
  viewerId: string;
  replyTo: string | null;
  setReplyTo: (id: string | null) => void;
  pending?: Change;
  submit: (action: Change) => Promise<boolean>;
  requestFriend: (id: string) => void;
  requesting?: string;
};

function CommentForm({ reply = false, busy, submit }: {
  reply?: boolean;
  busy: boolean;
  submit: (body: string) => Promise<boolean>;
}) {
  const [text, setText] = useState('');
  return <form className="fields comment-form" onSubmit={async event => {
    event.preventDefault();
    if (text.trim() && !busy && await submit(text)) setText('');
  }}>
    <label>{reply ? 'Write a reply' : 'Write a comment'}
      <textarea rows={reply ? 2 : 3} maxLength={2000} required value={text} disabled={busy}
        onChange={event => setText(event.target.value)} />
    </label>
    <button type="submit" className="button primary" disabled={!text.trim() || busy}>
      {busy ? 'Posting…' : reply ? 'Post reply' : 'Post comment'}
    </button>
  </form>;
}

function CommentList({ comments, thread, depth = 0 }: { comments: Comment[]; thread: Thread; depth?: number }) {
  const authors = [...new Set(comments.flatMap(comment =>
    comment.author_id && comment.author_id !== thread.viewerId ? [comment.author_id] : []
  ))].sort();
  const relationships = useQuery({
    queryKey: ['social', 'comment-authors', authors],
    queryFn: ({ signal }) => lookupRelationships(authors, signal),
    enabled: authors.length > 0,
  });
  return <ul className="comment-list">{comments.map(comment =>
    <CommentBranch key={comment.id} comment={comment} thread={thread} depth={depth}
      relationship={comment.author_id ? relationships.data?.[comment.author_id] : undefined} />
  )}</ul>;
}

function CommentBranch({ comment, thread, depth, relationship }: {
  comment: Comment;
  thread: Thread;
  depth: number;
  relationship?: Relationship;
}) {
  const [expanded, setExpanded] = useState(false);
  const replies = useInfiniteQuery({
    queryKey: ['comments', thread.postId, comment.id],
    queryFn: ({ pageParam, signal }) => api<CommentPage>(
      withCursor(`news/${thread.postId}/comments/${comment.id}/replies`, 'cursor', pageParam), { signal },
    ),
    initialPageParam: null as string | null,
    getNextPageParam: page => page.next_cursor,
    enabled: expanded,
  });
  const responding = thread.replyTo === comment.id && !comment.deleted;
  const authorId = comment.author_id;
  const unavailable = replies.error instanceof ApiError && [401, 404].includes(replies.error.status);
  const children = unavailable ? [] : replies.data?.pages.flatMap(page => page.items) ?? [];
  return <li className="comment-item">
    <div className="comment-row">
      {!comment.deleted && <Avatar name={comment.author_name} />}
      <div className="comment-content">
        <div className="comment-header">
          <strong>{comment.author_name}</strong>
          <time dateTime={comment.created_at}>{formatDate(comment.created_at, { month: 'short', day: 'numeric', year: 'numeric' })}</time>
          {authorId && authorId !== thread.viewerId && relationship === 'none' &&
            <button type="button" className="comment-action" disabled={Boolean(thread.requesting)}
              aria-label={`Send friend request to ${comment.author_name}`} onClick={() => thread.requestFriend(authorId)}>
              {thread.requesting === authorId ? 'Sending…' : 'Add friend'}
            </button>}
          {relationship === 'sent' && <span className="friends-hint">Request sent</span>}
          {relationship === 'received' && <span className="friends-hint">Request received</span>}
        </div>
        <p>{comment.body}</p>
        <div className="comment-actions">
          {!comment.deleted && <button type="button" className="comment-action" aria-expanded={responding} disabled={Boolean(thread.pending)}
            onClick={() => thread.setReplyTo(responding ? null : comment.id)}>{responding ? 'Cancel reply' : 'Reply'}</button>}
          {(comment.has_replies || expanded) && <button type="button" className="comment-action" aria-expanded={expanded}
            onClick={() => setExpanded(!expanded)}>{expanded ? 'Hide replies' : 'Show replies'}</button>}
          {authorId === thread.viewerId && <button type="button" className="comment-action"
            disabled={Boolean(thread.pending)} onClick={() => void thread.submit({ type: 'remove', id: comment.id })}>Remove</button>}
        </div>
        {responding && <CommentForm key={comment.id} reply busy={Boolean(thread.pending)} submit={async body => {
          const posted = await thread.submit({ type: 'create', body, parentId: comment.id });
          if (posted) {
            setExpanded(true);
            thread.setReplyTo(null);
          }
          return posted;
        }} />}
      </div>
    </div>
    {expanded && <div className={depth < 3 ? 'comment-children indented' : 'comment-children'}>
      {replies.isPending ? <Loading>Loading replies…</Loading> : <CommentList comments={children} thread={thread} depth={depth + 1} />}
      <Status error>{replies.error && errorMessage(replies.error)}</Status>
      {!unavailable && replies.hasNextPage && <button type="button" className="comment-action" disabled={replies.isFetchingNextPage}
        onClick={() => void replies.fetchNextPage()}>Load older replies</button>}
    </div>}
  </li>;
}

export function Comments({ postId, viewerId, comments, loadMore, loadingMore, loadError }: {
  postId: string;
  viewerId: string;
  comments: Comment[];
  loadMore?: () => void;
  loadingMore: boolean;
  loadError?: Error | null;
}) {
  const client = useQueryClient();
  useLiveComments(postId);
  const [replyTo, setReplyTo] = useState<string | null>(null);
  const change = useMutation({
    mutationFn: (action: Change) => {
      const path = `news/${postId}/comments`;
      return action.type === 'create'
        ? api<void>(path, { method: 'POST', body: { body: action.body, parent_id: action.parentId } })
        : api<void>(`${path}/${action.id}`, { method: 'DELETE' });
    },
    onSuccess: () => refreshCommentThread(client, postId),
    onError: error => {
      if (error instanceof ApiError && [401, 404].includes(error.status)) {
        if (error.status === 401) void client.invalidateQueries({ queryKey: ['session'] });
        return client.invalidateQueries({ queryKey: ['news', postId] });
      }
    },
  });
  const friendship = useMutation({
    mutationFn: sendFriendRequest,
    onSettled: () => client.invalidateQueries({ queryKey: ['social'] }),
  });
  const thread: Thread = {
    postId, viewerId, replyTo, setReplyTo,
    pending: change.isPending ? change.variables : undefined,
    submit: async action => {
      try {
        await change.mutateAsync(action);
        return true;
      } catch {
        return false;
      }
    },
    requestFriend: id => friendship.mutate(id),
    requesting: friendship.isPending ? friendship.variables : undefined,
  };
  return <section className="comments" aria-labelledby="comments-heading">
    <h2 id="comments-heading" className="section-title"><MessageCircle size={20} aria-hidden /> Comments</h2>
    <CommentForm busy={change.isPending} submit={body => thread.submit({ type: 'create', body, parentId: null })} />
    <Status error>{change.error && errorMessage(change.error)}</Status>
    <Status error={friendship.isError}>
      {friendship.error ? errorMessage(friendship.error) : friendship.isSuccess && 'Friend request sent.'}
    </Status>
    {comments.length ? <CommentList comments={comments} thread={thread} /> : <p>No comments yet.</p>}
    <Status error>{loadError && errorMessage(loadError)}</Status>
    {loadMore && <button type="button" className="button secondary" disabled={loadingMore} onClick={loadMore}>
      {loadingMore ? 'Loading…' : 'Load older comments'}
    </button>}
  </section>;
}
