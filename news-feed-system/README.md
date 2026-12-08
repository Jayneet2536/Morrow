# Morrow Social News App

Docker Compose starts the React frontend, Nginx gateway, FastAPI auth, social, feed and agent services, scheduler, generation and fanout workers, PostgreSQL, Neo4j, Redis, and Mailpit. PostgreSQL and Neo4j use named volumes. Compose initializes the schema and applies migrations on startup.

## Local setup

1. Start Docker Desktop in Linux container mode, or use Docker Engine with Docker Compose. Run the steps from `news-feed-system/` in the cloned repository.
2. For real feed generation, copy [`../backend/.env.example`](../backend/.env.example) to `../backend/.env` and fill in `GROQ_API_KEY` and `TAVILY_API_KEY`. Add `YOUTUBE_API_KEY` to include YouTube research. Keep any existing keys if you already have this file. Only the Agent Service receives it. You can skip this step for registration and the sample feed API.
3. Build and start the full stack.

   ```bash
   docker compose up -d --build --wait
   ```

4. Open [registration](http://localhost:8080/register) and create an account. Retrieve the six-digit verification code from [Mailpit](http://localhost:8025) and enter it within ten minutes. Password login accepts a username or email.
5. On `/onboarding`, enter your interests and choose a time zone. Submit to save a plan and queue the first briefing. From `/feed`, open an article to see its sources and comments. In `/settings`, change your preferences or add a friend. A second account in a private browser window can accept the request and test shared feeds and live comments.

```bash
docker compose ps
docker compose logs --tail=100 auth-service agent-service generation-worker
docker compose down
```

Use `ps` to check the services and `logs` if registration or generation fails. The `migrate` container normally exits with code `0` when it finishes. `down` stops the stack and keeps your data volumes. Use the startup command again after changing environment variables or reopening Docker Desktop.

For real email, set `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, and the SMTP authentication settings in this folder's `.env`. Set `SMTP_STARTTLS=true` for a STARTTLS server. `MAILPIT_PORT` controls the development mailbox port.

### Docker download timeout

The first build downloads its base images and dependencies. If Docker reports `TLS handshake timeout` while fetching `python:3.13-slim`, pull the image separately, then retry from `news-feed-system/`.

```bash
docker pull python:3.13-slim
docker compose up -d --build --wait
```

If another image times out, pull the image named in the error. If pulls keep timing out, check Docker Desktop's connection to the registry. Docker reuses successful downloads and cached build steps when you retry.

### Google sign-in

Create a Google OAuth **Web application** client with the authorized redirect URI `http://localhost:8080/api/v1/auth/google/callback`. Put `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` in this folder's `.env` and rerun Compose. For another hostname or port, set `PUBLIC_ORIGIN` and register the matching callback. Use an HTTPS origin when deploying publicly. [Google OpenID Connect setup](https://developers.google.com/identity/openid-connect/openid-connect)

Google uses authorization code flow with PKCE, state, and a verified ID token. Both methods create a Morrow session. To use Google on an existing password account, sign in with the password first and choose **Link Google account** in Settings. The verified email addresses must match.

### Account API

| Endpoint | Input or result |
| --- | --- |
| `POST /api/v1/auth/register` | `username`, `email`, `password`. Returns `201` and sends a code. |
| `POST /api/v1/auth/verify-email` | `email`, `code`. Returns a session. |
| `POST /api/v1/auth/resend-verification` | `email`. Requests a fresh code. |
| `POST /api/v1/auth/login` | `identifier` (username or email), `password`. Returns a session. |
| `GET /api/v1/auth/google` | Starts Google sign-in. Google returns to `/api/v1/auth/google/callback`. |
| `POST /api/v1/auth/google/link` | Starts explicit linking and returns the Google authorization URL. |
| `GET /api/v1/auth/session`, `POST /api/v1/auth/logout` | Read or revoke the current session. |
| `POST /api/v1/onboarding` | `description` and optional IANA `timezone`. Returns `202` with `job_id`. |
| `GET /api/v1/preferences`, `PATCH /api/v1/preferences` | Read or change `description` and `timezone`. |
| `GET /api/v1/generation/{job_id}` | Read your job status and published post ID when ready. |

Passwords use Argon2id. Password login and email verification return a one-hour JWT for `Authorization: Bearer ...`. Browser flows use an HttpOnly session cookie. Google sign-in sets that cookie on the callback. The signing secret is generated in PostgreSQL by default and can be supplied separately as `AUTH_JWT_SECRET`.

### Feed schedule

The first run uses the previous 24 hours. Daily jobs run at midnight in the account's time zone, defaulting to `Asia/Kolkata`, and research the preceding local calendar day. The Planner only runs on onboarding and changes to the interest description. Settings save new plans for the next midnight while published posts remain readable. The daily graph reuses the Researcher, Writer, and Verifier and publishes one verified digest per run. Job state, retries, and idempotency are durable in PostgreSQL. Redis Streams notify the worker of new jobs, with PostgreSQL polling to recover missed signals.

## Run locally with sample data

From `news-feed-system`, run these commands in PowerShell.

```powershell
$env:FEED_DEMO_TOKEN = [guid]::NewGuid().ToString('N')
docker compose up -d --build --wait
docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U news_feed -d news_feed -f /demo.sql

$headers = @{ Authorization = "Bearer $env:FEED_DEMO_TOKEN" }
$page = Invoke-RestMethod http://localhost:8080/api/v1/feed -Headers $headers
$page.items
Invoke-RestMethod "http://localhost:8080/api/v1/news/$($page.items[0].id)" -Headers $headers
```

The sample includes an article, its source, and a comment. The demo token enables a single local identity and is disabled when unset. Set `FEED_PORT` to use a different host port. Open `http://localhost:8080/docs` for OpenAPI documentation.

## API

| Endpoint | Response |
| --- | --- |
| `GET /api/v1/feed?limit=20&cursor=…` | Newest-first `items` and `next_cursor`. Each card includes the post ID, headline, image, publication time, and owner attribution. The limit ranges from 1 to 100. |
| `GET /api/v1/news/{post_id}?comments_cursor=…` | Article detail and up to 20 newest top-level comments. Use `next_comments_cursor` to read older comments. |
| `GET /api/v1/news/{post_id}/comments/{comment_id}/replies?cursor=…` | Lists direct replies to a comment or reply, with a cursor for older replies. |
| `POST /api/v1/news/{post_id}/comments` | Adds text of up to 2,000 characters. Pass a `parent_id` to reply to a comment on the same post. |
| `DELETE /api/v1/news/{post_id}/comments/{comment_id}` | Removes your comment. If it has replies, a placeholder keeps the replies visible. |

Use the card's `id` on click to request its article. Pass pagination cursors back as URL-encoded query parameter values. A null cursor marks the end. Cards with a missing or invalid image URL use `/assets/default-news.png`, which also works as a browser fallback if an external image fails to load.

Feed and article endpoints accept a browser session or a bearer token. Article requests for a missing or inaccessible post return `404`. Feed cards require a delivery and either ownership or a current accepted friendship. Direct detail access relies on ownership or current friendship and works before fanout finishes.

After a publication is committed and its feed deliveries are projected, the fanout worker warms the shared article and summary caches and refreshes the recipients' first-page indexes. The first page can read up to 101 recent IDs from each recipient's Redis sorted set and fetch their cards in a batch. Older cursor pages and cache misses use PostgreSQL. The feed index expires after two minutes. Article content and summaries expire after 30 minutes. After a friendship change, the worker refreshes the affected feed indexes. Every feed and article request still applies current visibility checks. Comments are read from PostgreSQL.

Browser sessions can read and write comments on their own posts and posts shared by current friends. Each post has its own comment thread, and the same live friendship check gates reads and writes.
Comment authors who are not yet in your friends list can receive a friend request directly from the thread.
Open article pages receive live comment and reply updates over an authenticated event stream. Redis carries update signals, and the browser rechecks the article periodically if the connection drops.

## Service integration

- Compose points `AUTH_SESSION_URL` to the Auth/User service's internal session endpoint. It validates the forwarded bearer token or browser cookie and returns the caller's user ID, username, and display name. A rejected token returns `401` to the caller. An unavailable validation service returns `503`.
- Compose runs the Social Service and a private Neo4j database. The Feed Service checks accepted friendships live before returning private posts. If Neo4j cannot confirm access, only owners can read their posts.
- A publisher can use the schema in `sql/001_feed.sql` to persist the verified post, sources, and owner delivery in one transaction. Fanout can insert additional deliveries with the post's `published_at`. The recipient/post primary key supports idempotent insertion.

PostgreSQL stores owner and comment author names alongside their IDs for attribution. The generation worker writes the owner's delivery and publication event in the same transaction as the post and its sources. The fanout worker projects new posts to current friends, backfills the latest 30 posts in each direction on acceptance, and removes deliveries when a friendship ends. Redis Streams wake the worker, and both event stores are polled for recovery.

## Friends

In **Settings**, search for a verified account by the start of its username and send a friend request. You can accept or ignore incoming requests, cancel outgoing requests, and remove accepted friends. Settings shows the live incoming request count. A friend's username appears in their feed card and article title.

Accounts and unique usernames are owned by PostgreSQL. The Social Service provisions Neo4j user nodes by their stable account IDs on first use of the friends feature, then stores directed requests and accepted friendships. Neo4j events are recorded in the same transaction as acceptance or removal, and the fanout worker acknowledges them after projection to PostgreSQL.

- `services/social-service` contains the Social API and its Neo4j queries.
- `workers/fanout` contains the worker that writes and revokes feed deliveries.
- `shared` contains internal HTTP and Redis signaling helpers.
- `infrastructure/nginx` contains the public gateway configuration. Neo4j, worker endpoints, and internal service endpoints use the Compose network.
