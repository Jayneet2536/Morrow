# NewsAgent — Architecture

## System purpose

NewsAgent is a distributed, AI-powered social news-feed application. Every account has a personalized set of news posts based on its saved interests. A user's feed contains posts generated for that user **and** posts belonging to their accepted friends. Feed cards display a headline and image; opening a card shows the full generated article, original source links, and a comments thread visible to the post owner and their currently connected friends.

## Architectural boundaries

```text
                         React + TypeScript frontend
                                    |
                             Nginx API gateway
                                    |
              +---------------------+---------------------+
              |                     |                     |
      Auth / User Service     Social Service        Feed Service
          FastAPI                FastAPI               FastAPI
              |                     |                     |
          PostgreSQL              Neo4j               PostgreSQL
              |                     |                     |
              +---------------------+---------------------+
                                    |
                        Redis (caches + Streams)
                                    |
                    +---------------+---------------+
                    |                               |
            Scheduler / Job Worker              Fanout Worker
                    |                               |
                    v                               v
           Independent Agent Service         Feed deliveries
                    |
          Existing LangGraph workflow
             Researcher -> Writer
                    -> Verifier
                    |
              Tavily + YouTube

    Separate Planner invocation: onboarding / preference edit
              -> save active or pending search plan
```

- **Frontend:** React, TypeScript, Vite, Tailwind CSS, React Router, and TanStack Query.
- **Gateway:** Nginx exposes a single origin and routes requests to internal FastAPI services. Internal databases, workers, and service-only endpoints are not publicly exposed.
- **Auth / User Service:** Owns registration, email OTP verification, Google OAuth, login/session management, profiles, news-interest descriptions, timezones, and stored search plans.
- **Social Service:** Owns user relationships, incoming/outgoing friend requests, request acceptance/rejection, unfriend operations, and friendship lookups. Neo4j is authoritative for accepted friendships.
- **Feed Service:** Owns news posts, source links, feed deliveries, article details, comments, feed pagination, and visibility enforcement.
- **Agent Service:** An independent, separately deployable FastAPI/worker service hosting the **existing** LangGraph news-generation code. It returns verified news to the publishing boundary; it does not manage friendships or feed caches.
- **Scheduler and generation workers:** Create, queue, execute, and track first-time and midnight feed-generation jobs independently from request/response traffic.
- **Fanout workers:** Distribute newly published post IDs to their owners' and accepted friends' feeds after publication.
- **Redis:** Holds short-lived caches, sorted-set feed indexes, rate-limit state, and Redis Streams for asynchronous jobs/events. PostgreSQL remains the durable source of truth for jobs and feeds.
- **PostgreSQL:** Stores user/auth data, preferences/plans, generation jobs, news posts, news sources, feed deliveries, comments, and reliable event/outbox records. Services have clear ownership of their tables or schemas even if they share a PostgreSQL instance locally.

## Existing agent workflow: preserve it

**The existing LangGraph agent workflow is already implemented. Do not recreate or replace the Researcher, Writer, Verifier, their tools, prompts, schemas, or verification/rewrite behavior. Integrate with the existing implementation through a service interface and thin data adapters.**

The **only workflow change** is to detach the existing **Planner node** from the scheduled news-generation graph:

- **Planner (separate invocation):** Runs when a user first describes their desired news during onboarding, and again whenever that description is changed in Settings. It produces and persists the existing structured search plan, including `web_queries` for Tavily and `youtube_queries` for YouTube. It does not perform news research.
- **Daily generation graph:** Starts at the **existing Researcher** with a saved search plan, then runs the **existing Writer and Verifier**, retaining their current verification/rewrite loop. It never calls Planner during routine daily generation.
- **Preference updates:** Save a newly planned search strategy as **pending** so the current feed is unchanged. The new plan becomes active for the next midnight generation in the user's timezone. The initial onboarding plan can be activated immediately for first-time generation.
- **Agent integration:** Scheduling and feed publishing happen **outside** LangGraph. Use adapters at the Agent Service boundary to map the existing workflow's inputs/outputs to durable jobs and news posts; do not change agent internals just to match database or HTTP shapes.
- **News retrieval:** The existing research integration uses Tavily for news articles and YouTube Data API v3 plus `youtube-transcript-api` for eligible video transcripts. Preserve the existing shared Pydantic source schema and structured query schema; normalize source metadata (title, URL, type, content, publication time, image/thumbnail, publisher) at service boundaries.
- **Freshness:** Each generation job passes an explicit publication window for the last daily interval. The researcher/fetching boundary ensures sources belong to that window, rather than inserting a literal date into saved planner queries.
- **Fault isolation:** Agent or external API failures must not stop authentication, social features, already-published feed reading, or comments. Previously published content remains available.

## Publishing and feed delivery

```text
Onboarding or daily schedule
    -> durable generation job -> Redis Stream -> generation worker
    -> independent Agent Service (saved plan -> existing graph)
    -> verified results -> Feed Service persists post(s) + source links
    -> durable outbox / publication event -> fanout worker
    -> owner + accepted friends -> PostgreSQL feed deliveries
    -> Redis feed index update / invalidation
    -> frontend feed request -> hydrated, access-checked cards
```

- **First feed:** After onboarding, enqueue generation immediately and return a job identifier. The UI can show a preparing/status state without holding a long HTTP request open. Existing friends' posts can be displayed while the first personal generation runs.
- **Daily feed:** Schedule generation at **12:00 AM in each user's configured timezone** (default `Asia/Kolkata`), handling stored timestamps in UTC. For scheduled runs, use the preceding local-calendar-day interval, represented as a precise half-open time window. Initial runs use the preceding 24 hours.
- **Jobs:** Persist states such as `PENDING`, `RUNNING`, `COMPLETED`, and `FAILED`; use a stable per-user/per-day identity, bounded retries, and idempotent consumers so restarts do not create duplicate posts or deliveries.
- **Publisher ownership:** Each generated post belongs to the user whose preferences produced it. Friend feed entries reference that post rather than copying the content into separate friend-owned posts.
- **Fanout:** Use Alex Xu's **fanout-on-write** approach initially: when a post is published, write deliveries for the owner and their currently accepted friends. Backfill recent accessible posts when a friendship is accepted; revoke access and invalidate relevant feed caches when it ends.
- **Feed retrieval:** Fetch paginated post IDs, batch-hydrate summary data, verify current visibility, and return newest-first cards with stable cursor pagination. A cache miss falls back to PostgreSQL.
- **News images:** For an article use a relevant, permitted Tavily/source image if available, otherwise a fixed default news image. For a YouTube-sourced item use its permitted video thumbnail if available, otherwise the same default. Feed cards always have a displayable fallback image. Store image URL and source/attribution metadata where applicable.

## Data ownership

| System | Authoritative data |
| --- | --- |
| PostgreSQL — Auth/User | Accounts, verified emails, login identities/sessions, profile fields, interest descriptions, active/pending planner outputs, timezone |
| PostgreSQL — Feed | Generation jobs, generated news posts, source URLs, feed deliveries, per-post comments, outbox events |
| Neo4j — Social | User ID nodes, directed friend requests, accepted mutual friendships |
| Redis | Ephemeral feed ID sorted sets, cached news summaries/details, cached friend lists, optional comment counts, rate limits, job/event Streams |

User IDs remain consistent across PostgreSQL and Neo4j. Registration and social-node creation are coordinated with retry/reconciliation rather than assuming a transaction spans both databases.

## Social visibility and comments

- Users discover other users by username and can send, receive, accept, or reject friend requests. Only **accepted** friendships grant access to each other's posts.
- A post is readable by its **owner or a current accepted friend**. The Feed Service checks authorization for both feed summaries and direct article-detail requests; cache entries do not grant access.
- Each post has its **own** comments thread, even if several users generated articles about the same real-world story. The owner and accepted friends can read and add comments; authors can remove their own comments.
- Friendship removal immediately revokes access to the former friend's private posts and comments, even if a previously cached post ID still exists.

## Caching and asynchronous communication

- **Feed cache:** Redis sorted set `feed:ids:{user_id}` with recent post IDs ordered by publication/delivery time; PostgreSQL `feed_deliveries` is durable.
- **Content cache:** Cache-aside keys such as `news:summary:{post_id}` and `news:detail:{post_id}`; load from PostgreSQL on misses.
- **Social cache:** Short-lived `social:friends:{user_id}` entries invalidated on relationship changes. Sensitive authorization cannot depend solely on potentially stale cached friends.
- **Counter cache:** Optional `news:comments:count:{post_id}`, updated/invalidated with comment changes.
- **Events/jobs:** Redis Streams carry generation, publication, and relationship-change notifications with idempotent consumers; PostgreSQL outbox records bridge transactional writes to eventual event publication.
- **Failure behavior:** If Redis cache access fails, serve safe reads from PostgreSQL. If the Agent Service fails, serve previous posts. If friendship authorization cannot be safely determined, fail closed for private content.

## API and frontend boundaries

**Public API groups** (through Nginx, under `/api/v1`): authentication and email verification; profile/preferences; user lookup; friend requests/friend list; paginated feed; individual news detail and sources; post comments; generation status. Internal job/publishing interfaces are service-to-service only.

**Frontend pages:** landing, register, email verification, login, onboarding (news-interest description), feed, news detail, people search, incoming/outgoing friend requests, friends list, profile, and settings (news preferences and timezone).

**Feed page:** image + headline cards with owner/friend attribution. **Detail page:** image, headline, full generated explanation, source links, and access-controlled comments. **Onboarding/settings:** accept a natural-language description of desired news. No user API-key fields are present.

## Provider configuration and deployment

- **The application owner supplies all LLM, Tavily, and YouTube API keys**, through backend environment configuration. Users never supply provider API keys. Only the Agent Service receives those credentials; none are exposed to the frontend or stored in user profiles.
- Shared provider quotas require bounded concurrent generations and API requests, with controlled retries. A single user's failed job does not block other users.
- Run the frontend, gateway, FastAPI services, workers, PostgreSQL, Neo4j, and Redis as independently started containers/processes under Docker Compose. Use internal networking, persistent database volumes, and health/readiness checks.

## Target repository layout

```text
NewsAgent/
├── frontend/                 # React app: pages, components, features, API client
├── services/
│   ├── auth-service/         # Auth, profiles, preferences, saved plans
│   ├── social-service/       # Neo4j friendships and requests
│   ├── feed-service/         # News persistence, feeds, comments, authorization
│   └── agent-service/        # Existing LangGraph code, minimally adapted
├── workers/
│   ├── scheduler/            # Midnight orchestration
│   ├── generation/           # Async generation-job consumer
│   └── fanout/               # Feed-distribution consumer
├── shared/                   # Shared API/event contracts (not shared business DB access)
├── infrastructure/
│   └── nginx/                # Gateway routes
├── docker-compose.yml
└── AGENTS.md
```

This describes logical service ownership; preserve and connect the actual existing agent implementation rather than recreating it to fit a folder name.
