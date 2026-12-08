import { useEffect } from 'react';
import { useQueryClient, type QueryClient } from '@tanstack/react-query';

export async function refreshCommentThread(client: QueryClient, postId: string) {
  await Promise.all([
    client.invalidateQueries({ queryKey: ['news', postId] }),
    client.invalidateQueries({ queryKey: ['comments', postId] }),
  ]);
}

export function useLiveComments(postId: string) {
  const client = useQueryClient();
  useEffect(() => {
    const stream = new EventSource(`/api/v1/news/${encodeURIComponent(postId)}/comments/events`);
    let connected = false;
    let refreshTimer: number | undefined;

    function refresh() {
      if (refreshTimer !== undefined) return;
      refreshTimer = window.setTimeout(() => {
        refreshTimer = undefined;
        void refreshCommentThread(client, postId);
      }, 80);
    }

    stream.addEventListener('ready', () => {
      connected = true;
      refresh();
    });
    stream.addEventListener('comments-changed', refresh);
    stream.addEventListener('access-revoked', () => {
      connected = false;
      stream.close();
      refresh();
    });
    stream.onerror = () => {
      connected = false;
      if (stream.readyState === EventSource.CLOSED) refresh();
    };
    const fallback = window.setInterval(() => {
      if (!connected) refresh();
    }, 10_000);

    return () => {
      stream.close();
      window.clearInterval(fallback);
      window.clearTimeout(refreshTimer);
    };
  }, [client, postId]);
}
