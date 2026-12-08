import { LoaderCircle, Newspaper } from 'lucide-react';
import { useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';

export function Brand() {
  return <Link to="/" className="brand"><span className="brand-icon"><Newspaper size={19} aria-hidden /></span><span>News<span className="brand-accent">Agent</span></span></Link>;
}

export function Avatar({ name, url, large = false }: { name: string; url?: string | null; large?: boolean }) {
  const [failedUrl, setFailedUrl] = useState<string>();
  const initials = name.trim().split(/[\s_-]+/).slice(0, 2).map(word => Array.from(word)[0]).join('').toUpperCase() || 'N';
  return <span className={large ? 'avatar avatar-large' : 'avatar'} aria-hidden>
    {url && failedUrl !== url ? <img src={url} alt="" referrerPolicy="no-referrer" onError={() => setFailedUrl(url)} /> : initials}
  </span>;
}

export function Status({ children, error = false }: { children?: ReactNode; error?: boolean }) {
  if (!children) return null;
  return <p className={error ? 'status status-error' : 'status'} role={error ? 'alert' : 'status'}>{children}</p>;
}

export function Loading({ children = 'Loading…' }: { children?: ReactNode }) {
  return <p className="loading" role="status"><LoaderCircle aria-hidden size={18} /> {children}</p>;
}

export function Retry({ message, retry }: { message: string; retry: () => void }) {
  return <div className="surface empty"><Status error>{message}</Status><button className="button secondary" onClick={retry}>Try again</button></div>;
}

export function BackToFeed() {
  return <Link className="back-link" to="/feed">Back to feed</Link>;
}

export function StoryImage({ src, eager = false }: { src: string; eager?: boolean }) {
  const fallback = '/assets/default-news.png';
  const [failed, setFailed] = useState<string>();
  return <img className="story-image" src={failed === src ? fallback : src} alt="" loading={eager ? 'eager' : 'lazy'} referrerPolicy="no-referrer"
    onError={() => { if (src !== fallback) setFailed(src); }} />;
}
