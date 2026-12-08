# Morrow

Morrow turns a reader's interests into a daily news briefing with source links. Readers can follow their own topics, see briefings shared by accepted friends, and discuss stories in live comment threads.

![Morrow sign-in screen from the running React app](docs/newsagent-preview.png)

## Features

- **Personalized briefings.** Describe the news you want to follow in plain language. The app queues a first briefing after onboarding, then generates a new one at midnight in your time zone. Older briefings remain in the home feed.
- **Shared feeds.** Find people by username and send friend requests. Once accepted, each reader can see the other's briefings, with the owner shown on each card.
- **Article details and discussions.** Open a briefing to read the digest and follow its original sources. Owners and current friends can comment and reply to any depth. Comments update live through server-sent events.
- **Accounts and settings.** Register with a username and verify your email, or sign in through Google when configured. Update your interests and time zone in Settings.

## Run locally

Docker Compose starts the React frontend, Nginx gateway, FastAPI services, background workers, PostgreSQL, Neo4j, Redis, and Mailpit. It also applies the database migrations. You need Docker Desktop in Linux container mode or Docker Engine with the Compose plugin, plus internet access for the first build.

### 1. Configure generation keys

To generate briefings, copy [`backend/.env.example`](backend/.env.example) to `backend/.env` and fill in the values below. Preserve your existing keys if that file already exists. This file goes in `backend/`, even though the Compose command runs from `news-feed-system/`.

```dotenv
GROQ_API_KEY=your_groq_key
TAVILY_API_KEY=your_tavily_key
YOUTUBE_API_KEY=your_youtube_data_api_key
```

Groq powers the language-model calls and Tavily supplies article results. YouTube Data API v3 is optional and adds video research when usable transcripts are available. Compose passes these keys only to the Agent Service. Keep the environment file out of Git.

You can skip this step to try email registration and [read a sample feed and article over the API](news-feed-system/README.md#run-locally-with-sample-data).

### 2. Start the stack

Run from the repository root.

```bash
cd news-feed-system
docker compose up -d --build --wait
```

| Open | Purpose |
| --- | --- |
| [Morrow](http://localhost:8080/register) | Create an account or sign in. |
| [Mailpit](http://localhost:8025) | Copy the local six-digit verification code. |
| [Feed API docs](http://localhost:8080/docs) | Explore feed, article, and comment endpoints. |

After verification, enter your interests and choose a time zone to queue your first briefing. To try the social flow, create a second account in a private browser window, send a friend request from Settings, and accept it in the other account. Open the same shared briefing in both windows to see comments update.

Google sign-in and real email delivery are optional for local setup. Configure them in `news-feed-system/.env`. The [service guide](news-feed-system/README.md#local-setup) covers the SMTP settings and [Google callback URL](news-feed-system/README.md#google-sign-in).

### 3. Check or stop the stack

Run these commands from `news-feed-system/`.

```bash
docker compose ps
docker compose logs --tail=100 auth-service agent-service scheduler generation-worker fanout-worker
docker compose down
```

The migration container exits with code `0` after applying the schema. `docker compose down` keeps the PostgreSQL and Neo4j volumes. After changing environment variables, use the startup command again to apply them.

If Docker reports a TLS handshake timeout while downloading an image, pull the image named in the error and retry the build. [Example recovery command](news-feed-system/README.md#docker-download-timeout)

## Architecture

```mermaid
flowchart TB
    Browser["React + TypeScript"] -->|"API requests and live comments"| Gateway["Nginx gateway"]

    subgraph Stack["Morrow · Docker Compose"]
        Gateway --> Auth["Auth Service"]
        Gateway --> Social["Social Service"]
        Gateway --> Feed["Feed Service"]

        Auth -->|"Accounts, plans, and first job"| Postgres[("PostgreSQL")]
        Social -->|"Friendships and requests"| Neo4j[("Neo4j")]
        Feed -->|"Validate session"| Auth
        Feed -->|"Check friendship"| Social
        Feed -->|"Posts, deliveries, and comments"| Postgres
        Feed <-->|"Feed cache and comment notifications"| Redis[("Redis")]

        Auth -->|"Plan on onboarding or interest change"| Agent["Agent Service · LangGraph"]
        Scheduler["Midnight scheduler"] -->|"Save daily job"| Postgres
        Auth -.->|"Signal first job"| Redis
        Scheduler -.->|"Signal daily job"| Redis
        Redis -.->|"Wake generation worker"| Generation["Generation worker"]
        Generation <-->|"Claim jobs and publish briefings"| Postgres
        Generation -->|"Run daily workflow with saved plan"| Agent
        Postgres -->|"Publication outbox"| Fanout["Fanout worker"]
        Fanout -->|"Read friends and relationship changes"| Social
        Fanout -->|"Write feed deliveries"| Postgres
        Fanout -->|"Refresh feed caches"| Redis
    end

    Agent --> Providers["Groq · Tavily · YouTube"]
```

| Component | Responsibility |
| --- | --- |
| React and Nginx | The TypeScript frontend and public `/api/v1` routes share one browser origin. Nginx routes requests to the internal APIs and forwards the live comment stream. |
| Auth service | Email verification, password and Google sign-in, sessions, profiles, preferences, and saved search plans. Passwords use Argon2id, and browser sessions use HttpOnly cookies. |
| Social service | Username lookup and friend request operations. Neo4j stores accepted friendships. |
| Feed service | Cursor-paginated feeds, article details, source links, and comment threads. The service checks ownership or current friendship before serving private content, including cached articles. |
| Agent service | Runs the LangGraph planner and daily generation workflow behind an internal API. Only this service receives the research and model provider credentials. |
| PostgreSQL | Durable storage for accounts, search plans, generation jobs, articles, comments, feed deliveries, and publication events. |
| Redis | Caches recent feed IDs and article content, signals background work through Streams, and carries live comment notifications. Feed reads can fall back to PostgreSQL when the cache is unavailable. |
| Background workers | The scheduler queues due jobs, the generation worker calls the Agent Service and publishes briefings, and the fanout worker creates feed deliveries for the owner and accepted friends. |

### How the agents build a briefing

1. **Planner.** On onboarding or when interests change, convert the reader's description into structured Tavily and YouTube queries and save the plan. Onboarding queues the first briefing. A revised plan takes effect at the next scheduled run.
2. **Researcher.** Reuse the saved plan to collect web articles and eligible YouTube transcripts. The first run looks back 24 hours. Later runs cover the previous calendar day in the reader's time zone.
3. **Writer.** Turn the research into a digest with citations to the underlying sources.
4. **Verifier.** Check claims against the cited evidence and request a rewrite when the digest fails its checks. Only content that passes verification is eligible for publication.

Generation jobs and retries are tracked in PostgreSQL. Redis Streams wake the generation worker, and the worker polls PostgreSQL to recover missed signals. Previously published briefings remain readable if a new generation job fails.

### How shared feeds and comments work

1. **Publish and distribute.** The generation worker saves the briefing, sources, and publication event in one PostgreSQL transaction. The fanout worker writes a delivery for each accepted friend that points to the original briefing. When a friendship is accepted, the worker backfills recent briefings in both directions and refreshes the affected feed caches.
2. **Read with current permissions.** The Feed Service validates the session through Auth and checks current friendships through Social. It batch-loads feed cards from cached post IDs or PostgreSQL and returns them newest first with a cursor. Removing a friend revokes their access even while a cached entry exists.
3. **Update discussions live.** The Feed Service checks the same permissions before reading or adding comments. Comments and replies are stored in PostgreSQL. Redis carries change notifications, and the Feed Service forwards them to open article pages over server-sent events so the browser can refresh the thread.

## Project layout

| Path | Contents |
| --- | --- |
| [`news-feed-system/frontend/`](news-feed-system/frontend/) | React pages, API client, friends UI, and live comments. |
| [`news-feed-system/accounts/`](news-feed-system/accounts/) | Auth, preferences, saved plans, and scheduler. |
| [`news-feed-system/services/social-service/`](news-feed-system/services/social-service/) | Social API and Neo4j queries. |
| [`news-feed-system/feed_service/`](news-feed-system/feed_service/) | Feed API, generation worker, and read cache. |
| [`news-feed-system/workers/fanout/`](news-feed-system/workers/fanout/) | Feed delivery worker. |
| [`backend/src/`](backend/src/) | LangGraph workflow, provider integrations, and internal Agent Service. |
| [`news-feed-system/sql/`](news-feed-system/sql/) | PostgreSQL schema, migrations, and sample data. |
