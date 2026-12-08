export type Session = {
  user_id: string;
  username: string;
  display_name: string | null;
  email: string;
  avatar_url: string | null;
  google_linked: boolean;
  onboarding_required: boolean;
  first_generation_job_id: string | null;
};

export type Preferences = {
  description: string;
  timezone: string;
  next_run_at: string;
  pending_plan_at: string | null;
};

export type Generation = {
  id: string;
  status: 'PENDING' | 'RUNNING' | 'COMPLETED' | 'FAILED';
  published_post_id: string | null;
};

export type FeedCard = {
  id: string;
  headline: string;
  image_url: string;
  image_attribution: string | null;
  owner_id: string;
  owner_name: string;
  is_owner: boolean;
  published_at: string;
};

export type FeedPage = { items: FeedCard[]; next_cursor: string | null };

export type Comment = {
  id: string;
  parent_id: string | null;
  author_id: string | null;
  author_name: string;
  body: string;
  created_at: string;
  deleted: boolean;
  has_replies: boolean;
};

export type CommentPage = { items: Comment[]; next_cursor: string | null };

export type NewsDetail = FeedCard & {
  body_markdown: string;
  sources: { title: string; url: string; source_type: 'article' | 'youtube'; publisher: string | null }[];
  comments: Comment[];
  next_comments_cursor: string | null;
};

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function api<T>(path: string, options: { method?: string; body?: object; signal?: AbortSignal } = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch('/api/v1/' + path, {
      method: options.method,
      headers: options.body ? { 'Content-Type': 'application/json' } : undefined,
      body: options.body ? JSON.stringify(options.body) : undefined,
      signal: options.signal,
      credentials: 'same-origin',
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error;
    throw new ApiError(0, 'Could not connect. Check your connection and try again.');
  }
  if (response.status === 204) return undefined as T;
  const result = response.headers.get('content-type')?.includes('application/json') ? await response.json() : undefined;
  if (!response.ok) {
    const detail = result?.detail;
    const message = typeof detail === 'string' ? detail : detail?.[0]?.msg;
    throw new ApiError(response.status, message || (response.status === 429 ? 'Too many attempts. Try again in a minute.' : 'The request failed. Try again.'));
  }
  return result as T;
}

export function withCursor(path: string, field: string, cursor: string | null) {
  return cursor ? `${path}?${new URLSearchParams({ [field]: cursor })}` : path;
}

export function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : 'Something went wrong. Try again.';
}

export function formatDate(value: string, options: Intl.DateTimeFormatOptions) {
  return new Intl.DateTimeFormat(undefined, options).format(new Date(value));
}
