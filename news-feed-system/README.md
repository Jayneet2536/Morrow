# NewsAgent Social News App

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

Google uses authorization code flow with PKCE, state, and a verified ID token. Both methods create a NewsAgent session. To use Google on an existing password account, sign in with the password first and choose **Link Google account** in Settings. The verified email addresses must match.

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

## Load-test the local feed

Open Docker Desktop. From `news-feed-system`, start the app with `docker compose up -d --build --wait`. Sign in with a local password account and make sure its home feed contains at least one briefing. For a new account, register, get the verification code from `http://localhost:8025`, and finish onboarding first.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\load-tests\run.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\load-tests\run.ps1 -Users 10 -Duration 30s
```

The launcher prompts for your NewsAgent credentials and runs k6 in Docker. Start with one simulated reader, then try ten. The summary shows requests per second, failures, and response times for feed and article reads. While it runs, use `docker compose stats` in a second terminal to watch CPU and memory.

To benchmark locally before deployment, run the distinct-account test from `news-feed-system`.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\load-tests\run-local-scale.ps1 -Readers 1000 -Label baseline
```

The script creates 1,000 temporary local accounts with five published stories each. Each reader starts one feed-to-article journey at the beginning of the run. k6 checks how many journeys succeeded within two minutes, the HTTP failure rate, and the p95 for each endpoint. The script saves a timestamped summary file and removes the seeded accounts and stories. After making a change, use the same reader count with `-Label after` and compare both reports. The dataset exercises personal feeds.

Add `-WarmCache` to prepopulate and verify the Redis entries for all benchmark feeds and articles before the readers start. Run with and without the switch at the same reader count to measure the effect of a warm cache. The benchmark cleans up the temporary cache keys along with its database fixtures.

`FEED_AUTH_CONCURRENCY` sets the Feed Service's concurrent internal auth calls and matching aiohttp connection limit. The local Compose default is 16. Restart the Feed Service through Compose when changing the setting.

In a local burst test with 1,000 distinct reader accounts, prewarmed Redis, and a 16-slot auth limit, switching the internal auth client from HTTPX to aiohttp reduced the p95 time to load a feed and open an article from 53.24 s to 37.76 s (29%). Feed p95 went from 29.63 s to 26.21 s, article p95 from 28.88 s to 24.13 s, and throughput from 36.72 to 51.81 requests/sec. Both runs completed all 1,000 journeys with zero HTTP failures. Both runs exceeded the 500 ms per-endpoint target. The test exercised reads of seeded posts on a local stack.

On December 4, 2026, both distinct-account runs completed all 1,000 journeys with zero HTTP failures. After moving internal auth requests to asynchronous I/O and removing the extra session-details query, feed p95 went from 38.49 s to 30.16 s, article p95 went from 25.18 s to 29.92 s, and throughput went from 39.56 to 37.65 requests/sec. Both runs missed the 500 ms per-endpoint target.

To profile a local run, enable timing on the Feed Service, run the smaller benchmark, then collect the per-request timings.

```powershell
$env:FEED_PROFILE_REQUESTS = '1'
docker compose up -d --build --wait gateway
powershell -NoProfile -ExecutionPolicy Bypass -File .\load-tests\run-local-scale.ps1 -Readers 100 -Label timing
docker compose logs --since 5m --timestamps feed-service auth-service | Select-String 'FEED_PROFILE|LOOP_PROFILE'
Remove-Item Env:FEED_PROFILE_REQUESTS
docker compose up -d --wait gateway
```

Each profile line covers one feed or article request. It includes the app's response-header time, auth slot wait, auth and social HTTP round trips, database slot wait, connection checkout, and total SQL execution time. A field appears when the request uses that step. Checkout includes dispatch to a worker thread. k6 separately measures the request through the gateway.

When both services have profiling enabled, `auth_upstream_*` fields break down the same auth round trip into Auth Service processing time, time before the validation worker starts, connection checkout, SQL, and JWT verification. Those fields are nested within `auth_service_ms`. The internal response carries the timings back to the Feed Service for logging.

`auth_http_*` fields capture client preparation, waiting before a connection or send event, connection setup or pool wait, and receiving response data. Reused connections have no setup measurement. With both services on the same local Docker host, `auth_before_handler_ms` spans the client sending the request headers to entering Auth middleware when those events occur in that order. `auth_after_handler_ms` spans the response becoming ready in Auth to the Feed client observing the headers. These intervals can include process scheduling delays. `LOOP_PROFILE` logs event-loop delays of at least 25 ms in either service.

For a local concurrency test, the launcher accepts up to 1,000 readers. The run uses one account and starts readers together. Save the summary so you can repeat the same comparison after a change.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\load-tests\run.ps1 -Users 1000 -Duration 15s 2>&1 |
    Tee-Object -FilePath .\k6-local-1000.txt
```

For a deployed benchmark, run k6 from a separate machine and set `NEWS_TEST_BASE_URL` to the HTTPS origin of your test deployment. Set `NEWS_TEST_TOKEN_FILE` to a private JSON array of bearer tokens, one valid session per simulated reader. Seed the test accounts with published stories before running `k6 run --vus 1000 --duration 5m ./load-tests/feed.js`. Use the same dataset, load generator, duration, and server sizes for before-and-after runs. Record the feed and article p95, HTTP failures, requests per second, and server utilization. Keep the session file outside the repository.

### Local 1,000-reader experiment

Each run started 1,000 readers together for 15 seconds with one shared test account and 24 seeded stories. The load generator and app shared the laptop. k6 also allowed up to 30 seconds for in-flight iterations after the 15-second load period.

| Configuration | Feed p95 | Article p95 | HTTP failures | Requests/sec |
| --- | ---: | ---: | ---: | ---: |
| Baseline | 31.75 s | 3.57 s | 901 / 1,101 | 30.05 |
| Internal HTTP pooling | 33.75 s | 4.53 s | 894 / 1,112 | 27.99 |
| Internal HTTP and PostgreSQL pooling | 42.71 s | 29.48 s | 0 / 1,043 | 23.10 |

PostgreSQL refused connections during the HTTP-only run. With both pools active, all recorded HTTP responses succeeded, and k6 interrupted all 1,000 reader iterations when its grace period ended. The workload still missed both latency targets. The article samples represent the readers who advanced far enough to make an article request.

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

PostgreSQL stores owner and comment author names alongside their IDs for attribution. The generation worker writes the owner's delivery and publication event in the same transaction as the post and its sources. The fanout worker projects new posts to current friends, backfills the latest 30 posts in each direction on acceptance, and removes deliveries when a friendship ends. Redis Streams wake the worker, and both event stores are polled for recovery. The original research UI remains available through the root Compose setup.

## Friends

In **Settings**, search for a verified account by the start of its username and send a friend request. You can accept or ignore incoming requests, cancel outgoing requests, and remove accepted friends. Settings shows the live incoming request count. A friend's username appears in their feed card and article title.

Accounts and unique usernames are owned by PostgreSQL. The Social Service provisions Neo4j user nodes by their stable account IDs on first use of the friends feature, then stores directed requests and accepted friendships. Neo4j events are recorded in the same transaction as acceptance or removal, and the fanout worker acknowledges them after projection to PostgreSQL.

- `services/social-service` contains the Social API and its Neo4j queries.
- `workers/fanout` contains the worker that writes and revokes feed deliveries.
- `shared` contains internal HTTP and Redis signaling helpers.
- `infrastructure/nginx` contains the public gateway configuration. Neo4j, worker endpoints, and internal service endpoints use the Compose network.
