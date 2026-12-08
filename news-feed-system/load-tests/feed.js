import http from 'k6/http';
import { check, sleep } from 'k6';
import { SharedArray } from 'k6/data';
import exec from 'k6/execution';
import { Counter } from 'k6/metrics';

const origin = (__ENV.NEWS_TEST_BASE_URL || 'http://gateway').replace(/\/+$/, '');
const base = `${origin}/api/v1`;
const readers = Number(__ENV.NEWS_TEST_READERS || 0);
const completedJourneys = new Counter('completed_reader_journeys');
const tokens = __ENV.NEWS_TEST_TOKEN_FILE ? new SharedArray('test sessions', () => {
  const sessions = JSON.parse(open(__ENV.NEWS_TEST_TOKEN_FILE));
  if (!Array.isArray(sessions) || !sessions.length || sessions.some(token => typeof token !== 'string' || !token.trim())) {
    throw new Error('The test session file must contain a nonempty JSON array of bearer tokens.');
  }
  return sessions;
}) : null;

export const options = {
  ...(readers ? { scenarios: { concurrent_readers: {
    executor: 'per-vu-iterations', vus: readers, iterations: 1, maxDuration: '2m', gracefulStop: '0s',
  } } } : {}),
  maxRedirects: 0,
  summaryTrendStats: ['med', 'p(95)', 'p(99)', 'max'],
  thresholds: {
    ...(readers ? { completed_reader_journeys: [`count>=${readers}`] } : {}),
    checks: ['rate>0.99'],
    http_req_failed: ['rate<0.01'],
    'http_req_duration{name:feed}': ['p(95)<500'],
    'http_req_duration{name:article}': ['p(95)<500'],
  },
};

function getFeed(name, headers) {
  return http.get(`${base}/feed`, { headers, tags: { name } });
}

export function setup() {
  const token = tokens ? tokens[0] : __ENV.NEWS_TEST_TOKEN;
  if (!token) throw new Error('Run the PowerShell launcher or provide a test session file.');
  if (tokens && (readers || exec.test.options.vus) > tokens.length) {
    throw new Error('The session file needs one test account token per virtual user.');
  }
  const feed = getFeed('preflight', { Authorization: `Bearer ${token}` });
  if (feed.status !== 200) throw new Error(`Could not read the feed (HTTP ${feed.status}).`);
  if (!feed.json('items').length) throw new Error('Open /feed and wait for this account to have a published briefing.');
}

export default function () {
  const token = tokens ? tokens[exec.vu.idInTest - 1] : __ENV.NEWS_TEST_TOKEN;
  if (!token) exec.test.abort('The session file needs one test account token per virtual user.');
  const headers = { Authorization: `Bearer ${token}` };
  const feed = getFeed('feed', headers);
  const posts = feed.status === 200 ? feed.json('items') : [];
  let articleOpened = false;
  if (check(posts, { 'feed has visible stories': items => items.length > 0 })) {
    const post = posts[Math.floor(Math.random() * posts.length)];
    const article = http.get(`${base}/news/${post.id}`, { headers, tags: { name: 'article' } });
    articleOpened = check(article, { 'article opens': response => response.status === 200 });
  }
  completedJourneys.add(articleOpened ? 1 : 0);
  if (!readers) sleep(1);
}
