# Design Document: WISH TRAIL

## Overview

WISH TRAIL is a Python-backed web application that guides a user through an interactive, Ouija-board-themed journey of personal ambition — from wish discovery through path selection, commitment, milestone tracking, and multi-session continuity. The architecture is a server-rendered Flask monolith with targeted vanilla-JavaScript enhancements, a SQLite (local) / Neon PostgreSQL (production) database accessed via SQLAlchemy, and Google's Gemini API (free tier, no credit card) accessed entirely server-side. Session identity is established by a high-entropy token delivered once to the user as a fragment-based recovery link; the server never logs or echoes that token in plaintext. All application state transitions and journey lifecycle decisions are owned by the server; the AI layer is advisory only and never writes to the database directly. Every service in the stack operates at zero monetary cost with no credit card required.

---

## Recommended Stack

| Layer | Choice | Rationale |
|---|---|---|
| **Backend framework** | Flask 3.x (Python) | Lightweight, well-understood; no build pipeline; server-side rendering keeps JS minimal. |
| **Templating** | Jinja2 (bundled with Flask) | Natural fit with Flask; supports template inheritance; no build step. |
| **Database (local dev)** | SQLite via SQLAlchemy 2.x | Zero-configuration; single file; sufficient for local development. |
| **Database (production)** | Neon PostgreSQL (free tier) | No credit card required; no time-based expiry on the free plan; 1 GB storage; standard Postgres connection string; SQLAlchemy connects without changes. Render's free Postgres is eliminated — it expires 30 days after creation. |
| **ORM** | SQLAlchemy 2.x (Core + ORM) | Mature; same API across SQLite and Postgres; supports atomic transactions. |
| **Migrations** | Flask-Migrate (Alembic) | Declarative migration history; safe schema evolution. |
| **Session management** | Custom token table (not Flask sessions) | Server-side session records with 90-day expiry and full isolation. |
| **AI provider** | Google Gemini API — `gemini-3.8-flash` (free tier) | No credit card required; capable model for wish/path/plan generation; JSON output supported. Rate limits are project-specific (check AI Studio). **Free-tier data terms**: Google may use prompts for model improvement and human review; do not send sensitive personal data. No paid fallback — if quota is exhausted, show a graceful in-app message. |
| **AI SDK** | `google-generativeai` (official Python SDK, open-source) | Maintained by Google; handles auth, retries, and JSON mode; avoids raw httpx wiring for AI calls. |
| **HTTP client** | `httpx` (sync) | Used for non-AI HTTP calls; supports timeout and retry. |
| **Frontend interaction** | Vanilla JS (ES2020, no bundler) | Zero toolchain; sufficient for Ouija component and partial updates. |
| **CSS** | Custom CSS with CSS custom properties | Atmospheric theming; no build step. |
| **Rate limiting** | Flask-Limiter (in-memory backend) | Protects AI endpoints; in-memory is sufficient for single-process Render deployment. |
| **Input sanitization** | Bleach + Jinja2 auto-escape | XSS prevention. |
| **Hosting** | Render free tier (web service) | No credit card required; free subdomain (`*.onrender.com`); Python/Gunicorn support. Cold starts (~50s) after 15 min inactivity are a known limitation — see Hackathon Limitations section. |
| **Process manager** | Gunicorn (1 worker for SQLite dev; 2 workers for Neon prod) | Production WSGI server; Render Procfile config. |
| **Testing** | pytest + Hypothesis | Unit/integration and property-based tests; free and open-source. |

---

## Architecture

```mermaid
graph TD
    subgraph Browser
        UI[Jinja2-rendered HTML]
        OuijaJS[ouija.js - letter selection component]
        StateJS[app.js - state transitions, partial updates]
    end

    subgraph Flask Application
        Routes[Route Handlers<br/>blueprints/]
        StateEngine[AppStateEngine<br/>state_machine.py]
        SessionSvc[SessionService<br/>session_service.py]
        JourneySvc[JourneyService<br/>journey_service.py]
        AISvc[AIService<br/>ai_service.py]
        QuotaGuard[QuotaGuard<br/>ai_quota.py]
        PromptMgr[PromptManager<br/>prompts/]
        Sanitizer[InputValidator<br/>validators.py]
        RateLimiter[Flask-Limiter]
    end

    subgraph Persistence
        SQLite[(SQLite — local dev)]
        Neon[(Neon PostgreSQL — production)]
        Migrations[Alembic Migrations]
    end

    subgraph External
        Gemini[Google Gemini API<br/>gemini-3.8-flash<br/>free tier]
    end

    Browser -->|HTTPS POST/GET| Routes
    Routes --> StateEngine
    Routes --> SessionSvc
    Routes --> JourneySvc
    Routes --> Sanitizer
    Routes --> RateLimiter
    StateEngine --> JourneySvc
    JourneySvc --> AISvc
    AISvc --> QuotaGuard
    AISvc --> PromptMgr
    JourneySvc --> SQLite
    JourneySvc --> Neon
    SessionSvc --> SQLite
    SessionSvc --> Neon
    QuotaGuard -->|if quota available| Gemini
    Migrations --> SQLite
    Migrations --> Neon
```

---

## Application Directory Structure

```
wish-trail/
├── app/
│   ├── __init__.py              # Flask app factory, extension registration
│   ├── config.py                # Config classes (Development, Production)
│   ├── extensions.py            # SQLAlchemy, Migrate, Limiter instances
│   │
│   ├── models/
│   │   ├── __init__.py
│   │   ├── session.py           # UserSession model
│   │   ├── journey.py           # Journey, WishRevision models
│   │   ├── path.py              # Path model
│   │   └── milestone.py         # Milestone, ProgressNote, Blocker models
│   │
│   ├── services/
│   │   ├── session_service.py   # Token generation, session lookup, expiry
│   │   ├── journey_service.py   # Journey lifecycle, wish revisions, milestone ops
│   │   ├── ai_service.py        # LLM calls, structured output parsing, retry, fallback
│   │   └── state_machine.py     # AppState enum + valid transition table
│   │
│   ├── prompts/
│   │   ├── wish_discovery.jinja2
│   │   ├── path_generation.jinja2
│   │   ├── milestone_generation.jinja2
│   │   ├── journey_coaching.jinja2
│   │   └── sufficiency_check.jinja2
│   │
│   ├── validators.py            # Pydantic or manual field validators; XSS sanitization
│   │
│   ├── blueprints/
│   │   ├── landing.py           # GET / → LANDING, INVITATION states
│   │   ├── wish.py              # WISH_DISCOVERY routes
│   │   ├── paths.py             # PATH_DISCOVERY routes
│   │   ├── commitment.py        # COMMITMENT routes
│   │   └── journey.py           # JOURNEY + RETURNING routes
│   │
│   ├── templates/
│   │   ├── base.html            # Layout, shared head, atmospheric CSS vars
│   │   ├── landing.html
│   │   ├── invitation.html      # Ouija alias entry
│   │   ├── wish_discovery.html
│   │   ├── path_discovery.html
│   │   ├── commitment.html
│   │   ├── journey.html
│   │   ├── returning.html
│   │   └── partials/            # HTMX-style fragments rendered server-side
│   │       ├── _dialogue_turn.html
│   │       ├── _path_card.html
│   │       ├── _milestone_list.html
│   │       └── _wish_history.html
│   │
│   └── static/
│       ├── css/
│       │   ├── main.css         # Global styles, CSS custom properties for theming
│       │   ├── ouija.css        # Ouija board component styles
│       │   └── journey.css      # Journey view styles
│       └── js/
│           ├── ouija.js         # Self-contained Ouija letter-selection component
│           └── app.js           # Partial page updates, loading indicators, state hints
│
├── migrations/                  # Alembic migration versions
├── tests/
│   ├── unit/
│   │   ├── test_state_machine.py
│   │   ├── test_session_service.py
│   │   ├── test_journey_service.py
│   │   └── test_ai_service.py
│   ├── integration/
│   │   ├── test_routes.py
│   │   └── test_db_operations.py
│   └── property/
│       ├── test_token_properties.py
│       └── test_journey_properties.py
│
├── .env.example                 # Documents all required env vars, no secrets
├── Procfile                     # web: gunicorn "app:create_app()"
├── requirements.txt
└── README.md
```

---

## Components and Interfaces

### `app/__init__.py` — App Factory
Creates the Flask application, registers all blueprints and extensions, and sets up error handlers. Returns a configured `Flask` instance.

### `models/session.py` — UserSession
Represents a named user session. Stores the hashed session token (never the raw token), alias, creation timestamp, last-seen timestamp, and expiry date. Provides a `verify_token(raw_token)` method that compares against the stored hash.

### `models/journey.py` — Journey + WishRevision
`Journey` tracks state (`WISH_DISCOVERY`, `PATH_DISCOVERY`, `COMMITMENT`, `JOURNEY`, `COMPLETED`, `ARCHIVED`), the original wish text (write-once column), the current active wish text, and a foreign key to `UserSession`. `WishRevision` is an append-only log of each wish wording with a timestamp and reason.

### `models/path.py` — Path
Each AI-generated path belongs to a `Journey`. Stores title, description, acceptance status (`PENDING`, `ACCEPTED`, `REJECTED`), and generation batch number (to enforce the 6-candidate soft cap).

### `models/milestone.py` — Milestone, ProgressNote, Blocker
`Milestone` has title, description, order index, completion status, and a dependency list (array of milestone IDs). `ProgressNote` is an append-only log entry linked to a milestone. `Blocker` records an unresolved obstacle, linked to a milestone, with a resolved flag.

### `services/session_service.py` — SessionService
Generates cryptographically secure tokens (≥128 bits / 32 hex chars via `secrets.token_hex(32)`), stores the SHA-256 hash in the database, enforces 90-day expiry, and resolves an incoming raw token to a `UserSession`. Never logs raw tokens.

### `services/journey_service.py` — JourneyService
Owns all journey lifecycle operations: creating journeys, persisting wish revisions (never overwriting the original wish column), switching active journey, recording milestones and progress notes, confirming AI-proposed changes before writing them, and enforcing the one-active-at-a-time constraint.

### `services/ai_service.py` — AIService
Makes all outbound LLM calls via the `google-generativeai` SDK. Manages the discovery dialogue turn counter, parses structured JSON responses, retries on transient failures (up to 3 attempts with exponential backoff). Before each call, consults `QuotaGuard` to check whether the per-window AI call budget has been reached. If the budget is exhausted, raises `QuotaExhaustedError` instead of calling the API; the route handler returns a user-facing message explaining that the feature is temporarily unavailable. Never writes to the database; returns Python data structures to the caller.

### `services/ai_quota.py` — QuotaGuard

Tracks AI API call counts in a per-session or per-time-window counter stored in the database. Enforced before every outbound Gemini call. Configurable via environment variables (`AI_CALLS_PER_SESSION_MAX`, `AI_CALLS_PER_HOUR_MAX`). When a limit is reached, raises `QuotaExhaustedError` with a user-facing message. This protects the free API quota from exhaustion by a single user or a runaway session. The guard is intentionally separate from Flask-Limiter (which protects endpoints) to allow per-session tracking.

### `services/state_machine.py` — AppStateEngine
Defines the valid application state transitions as a directed graph. Any attempt to navigate to an invalid next state raises a `StateTransitionError`. The application state is stored in the `Journey` model, not in HTTP session cookies.

### `blueprints/` — Route Handlers
Each blueprint maps URL routes to handler functions. Handlers are thin: they validate input, resolve the session, delegate to services, and render a template or return a JSON fragment. They do not contain business logic.

### `prompts/` — Prompt Templates
Jinja2-templated prompt files. Separating prompts from Python code makes them reviewable, testable, and adjustable without touching application logic. Each prompt template receives a typed context dict defined in `ai_service.py`.

### `validators.py` — InputValidator
Validates and sanitizes all incoming user text before it reaches the service layer. Enforces field length limits, character constraints, and uses Bleach for any HTML content. Returns clean values or raises `ValidationError`.

### `static/js/ouija.js` — Ouija Component
A self-contained, framework-free JavaScript class that renders an interactive Ouija-board letter grid inside any container element. Exposes a clean API: `OuijaBoard(containerEl, onSelectCallback)`. Handles keyboard navigation (arrow keys + Enter/Space), mouse/touch selection, prefers-reduced-motion (skips animation), and ARIA roles for screen readers. Has no dependencies on `app.js` or any other module — designed for reuse.

### `static/js/app.js` — Application Shell
Thin glue layer. Handles partial page updates by posting forms via `fetch` and replacing designated DOM regions with server-rendered HTML fragments. Manages loading indicators for AI calls that exceed 1 second. Does not maintain application state.

---

## Data Models

### Entities

**UserSession**
| Column | Type | Notes |
|---|---|---|
| id | UUID PK | |
| alias | VARCHAR(64) | Display name chosen via Ouija component |
| token_hash | CHAR(64) | SHA-256 of raw token; never the raw token |
| created_at | TIMESTAMP | |
| last_seen_at | TIMESTAMP | Updated on each request |
| expires_at | TIMESTAMP | created_at + 90 days |

**Journey**
| Column | Type | Notes |
|---|---|---|
| id | UUID PK | |
| session_id | UUID FK → UserSession | |
| status | ENUM | `WISH_DISCOVERY`, `PATH_DISCOVERY`, `COMMITMENT`, `JOURNEY`, `COMPLETED`, `ARCHIVED` |
| original_wish | TEXT | Write-once; never updated after first set |
| current_wish | TEXT | May be revised; points to latest WishRevision |
| active_path_id | UUID FK → Path nullable | Set on commitment |
| discovery_turn_count | INTEGER | AI dialogue turns used; budget is 6 |
| created_at | TIMESTAMP | |
| updated_at | TIMESTAMP | |

**WishRevision**
| Column | Type | Notes |
|---|---|---|
| id | UUID PK | |
| journey_id | UUID FK → Journey | |
| wish_text | TEXT | The wording at this revision |
| revision_reason | TEXT | User-supplied or system reason |
| created_at | TIMESTAMP | Append-only |

**Path**
| Column | Type | Notes |
|---|---|---|
| id | UUID PK | |
| journey_id | UUID FK → Journey | |
| title | VARCHAR(200) | |
| description | TEXT | |
| status | ENUM | `PENDING`, `ACCEPTED`, `REJECTED` |
| generation_batch | INTEGER | Increments with each generation round |
| created_at | TIMESTAMP | |

**Milestone**
| Column | Type | Notes |
|---|---|---|
| id | UUID PK | |
| journey_id | UUID FK → Journey | |
| title | VARCHAR(200) | |
| description | TEXT | |
| order_index | INTEGER | Display order |
| depends_on | JSON | Array of Milestone UUIDs |
| completed | BOOLEAN | |
| completed_at | TIMESTAMP nullable | |
| created_at | TIMESTAMP | |

**ProgressNote**
| Column | Type | Notes |
|---|---|---|
| id | UUID PK | |
| milestone_id | UUID FK → Milestone | |
| note_text | TEXT | |
| created_at | TIMESTAMP | Append-only |

**Blocker**
| Column | Type | Notes |
|---|---|---|
| id | UUID PK | |
| milestone_id | UUID FK → Milestone | |
| description | TEXT | |
| resolved | BOOLEAN | |
| resolved_at | TIMESTAMP nullable | |
| created_at | TIMESTAMP | |

### Entity Relationship Diagram

```mermaid
erDiagram
    UserSession {
        uuid id PK
        string alias
        char token_hash
        timestamp created_at
        timestamp last_seen_at
        timestamp expires_at
    }

    Journey {
        uuid id PK
        uuid session_id FK
        enum status
        text original_wish
        text current_wish
        uuid active_path_id FK
        int discovery_turn_count
        timestamp created_at
        timestamp updated_at
    }

    WishRevision {
        uuid id PK
        uuid journey_id FK
        text wish_text
        text revision_reason
        timestamp created_at
    }

    Path {
        uuid id PK
        uuid journey_id FK
        string title
        text description
        enum status
        int generation_batch
        timestamp created_at
    }

    Milestone {
        uuid id PK
        uuid journey_id FK
        string title
        text description
        int order_index
        json depends_on
        boolean completed
        timestamp completed_at
        timestamp created_at
    }

    ProgressNote {
        uuid id PK
        uuid milestone_id FK
        text note_text
        timestamp created_at
    }

    Blocker {
        uuid id PK
        uuid milestone_id FK
        text description
        boolean resolved
        timestamp resolved_at
        timestamp created_at
    }

    UserSession ||--o{ Journey : "has"
    Journey ||--o{ WishRevision : "logs"
    Journey ||--o{ Path : "generates"
    Journey |o--o| Path : "active_path"
    Journey ||--o{ Milestone : "contains"
    Milestone ||--o{ ProgressNote : "logs"
    Milestone ||--o{ Blocker : "tracks"
```

---

## Main Application and API Flows

### 1. New User Full Journey

```mermaid
sequenceDiagram
    participant B as Browser
    participant R as Route Handler
    participant SS as SessionService
    participant JS as JourneyService
    participant AI as AIService
    participant DB as Database

    B->>R: GET /
    R-->>B: Render LANDING (static fallback if AI unavailable)

    B->>R: POST /invitation (alias via Ouija component)
    R->>SS: create_session(alias)
    SS->>SS: token = secrets.token_hex(32)
    SS->>DB: INSERT UserSession(token_hash=sha256(token))
    SS-->>R: session_id, raw_token
    R-->>B: Render INVITATION with recovery link as URL fragment (#token)<br/>Warn user: this link is a secret; copy it now

    B->>R: POST /wish/start
    R->>JS: create_journey(session_id)
    JS->>DB: INSERT Journey(status=WISH_DISCOVERY)
    R-->>B: Render WISH_DISCOVERY

    loop Discovery Dialogue (up to 6 AI turns)
        B->>R: POST /wish/turn (user_message)
        R->>JS: record_discovery_turn(journey_id, user_message)
        JS->>AI: wish_discovery_turn(conversation_history)
        AI-->>JS: {ai_response, sufficiency_score}
        JS->>DB: UPDATE discovery_turn_count
        R-->>B: Render dialogue fragment + sufficiency indicator
    end

    B->>R: POST /wish/confirm (final_wish_text)
    R->>JS: confirm_wish(journey_id, wish_text)
    JS->>DB: SET original_wish (once); INSERT WishRevision
    JS->>DB: UPDATE status=PATH_DISCOVERY
    R-->>B: Render PATH_DISCOVERY

    B->>R: POST /paths/generate
    R->>JS: generate_paths(journey_id)
    JS->>AI: generate_paths(wish, context)
    AI-->>JS: [{title, description}, ...]  (2-3 paths)
    JS->>DB: INSERT Path records (status=PENDING)
    R-->>B: Render path cards

    B->>R: POST /paths/accept (path_id)
    R->>JS: accept_path(journey_id, path_id)
    JS->>DB: UPDATE Path(status=ACCEPTED); UPDATE Journey(active_path_id)
    JS->>DB: UPDATE status=COMMITMENT
    R-->>B: Render COMMITMENT

    B->>R: POST /commitment/confirm
    R->>JS: generate_milestones(journey_id)
    JS->>AI: generate_milestones(wish, path)
    AI-->>JS: [{title, description, order_index, depends_on}, ...]
    R-->>B: Render proposed milestones for user confirmation

    B->>R: POST /commitment/accept-milestones
    R->>JS: confirm_milestones(journey_id, milestone_data)
    JS->>DB: INSERT Milestone records; UPDATE status=JOURNEY
    R-->>B: Render JOURNEY view
```

### 2. Returning User (Session Recovery)

```mermaid
sequenceDiagram
    participant B as Browser
    participant R as Route Handler
    participant SS as SessionService
    participant JS as JourneyService
    participant DB as Database

    Note over B: User opens recovery link<br/>URL: /return#<raw_token>
    B->>R: GET /return
    R-->>B: Render recovery page (JS extracts fragment)
    B->>B: JS reads window.location.hash → raw_token
    B->>R: POST /return/verify (body: {token: raw_token})
    Note over R,B: Token travels in POST body, not URL path or query string
    R->>SS: resolve_session(raw_token)
    SS->>DB: SELECT WHERE token_hash = sha256(raw_token) AND expires_at > now()
    DB-->>SS: UserSession
    SS-->>R: session (or None → 401)
    R->>JS: get_contextual_reentry(session_id)
    JS->>DB: SELECT active journey, last milestone, latest progress note, unresolved blockers
    DB-->>JS: reentry context
    JS-->>R: {journey, last_milestone, latest_note, blocker}
    R-->>B: Render RETURNING view with contextual summary
```

### 3. AI Call Lifecycle

```mermaid
sequenceDiagram
    participant SVC as JourneyService
    participant AI as AIService
    participant PM as PromptManager
    participant OAI as OpenAI
    participant ANT as Anthropic

    SVC->>AI: call(prompt_name, context_dict)
    AI->>PM: render(prompt_name, context_dict)
    PM-->>AI: rendered prompt string
    AI->>OAI: POST /chat/completions (response_format=json_object, timeout=15s)
    
    alt Success
        OAI-->>AI: structured JSON response
        AI->>AI: validate response schema
        AI-->>SVC: parsed Python dict
    else Transient error (429, 503, timeout) — retry up to 3x
        OAI-->>AI: error
        AI->>AI: wait (exponential backoff: 1s, 2s, 4s)
        AI->>OAI: retry POST
        OAI-->>AI: structured JSON response
        AI-->>SVC: parsed Python dict
    else Provider failure after retries
        AI->>ANT: POST /messages (fallback)
        ANT-->>AI: structured JSON response
        AI-->>SVC: parsed Python dict
    else Total failure
        AI-->>SVC: raise AIUnavailableError
        SVC-->>SVC: caller uses static fallback content
    end
```

### 4. AI-Proposed Structural Change (Confirmation Flow)

```mermaid
sequenceDiagram
    participant B as Browser
    participant R as Route Handler
    participant JS as JourneyService
    participant AI as AIService
    participant DB as Database

    B->>R: POST /journey/coach (user_message)
    R->>AI: journey_coaching_turn(context)
    AI-->>R: {response_text, proposed_changes: [{type, data}]}
    Note over R: AI response is NEVER written to DB here
    R-->>B: Render coaching response + proposed changes UI

    B->>R: POST /journey/confirm-change (change_id, accepted: true)
    R->>JS: apply_confirmed_change(journey_id, change)
    JS->>DB: INSERT/UPDATE only after explicit user confirmation
    R-->>B: Render updated journey state
```

---

## AI Integration Design

### Provider Choice

**Google Gemini API — `gemini-3.8-flash` (free tier, no credit card required)**

This is the sole AI provider. There is no paid fallback. The integration is designed to be replaceable: all provider-specific code lives in `ai_service.py`; the rest of the application calls only `AIService` methods and is unaware of the provider.

Key free-tier facts (verified November 2026):
- No credit card required to create an API key in Google AI Studio
- Free models: `gemini-3.8-flash` (primary), `gemini-3.5-flash-lite` (lower cost, simpler tasks)
- Rate limits are project-specific; check the AI Studio dashboard for active RPM, TPM, and RPD values before deploying
- **Data terms**: On the free tier, Google's terms state that human reviewers may read and annotate API inputs and outputs, and that content may be used to improve Google products. Prompt templates must not include user-identifying information. Users should be informed via the privacy notice that AI processing uses Google's infrastructure.

### SDK

Use the official `google-generativeai` Python SDK (open-source). Configure JSON output mode via `generation_config={"response_mime_type": "application/json"}`.

### Prompt Management

All prompts live in `app/prompts/` as Jinja2 templates. Each template is paired with a typed context `TypedDict` in `ai_service.py`. Prompts are version-controlled. No dynamic prompt construction outside the template engine.

### Structured Output Contracts

Each AI interaction type has a defined response schema validated in `ai_service.py` before the parsed result is returned to the service layer.

**WishDiscoveryTurn**
```python
{
  "ai_response": str,          # Narrative/dialogue text for display
  "sufficiency_score": int,    # 0-100; ≥70 means AI considers wish well-defined
  "ready_to_proceed": bool
}
```

**PathGeneration**
```python
{
  "paths": [
    {
      "title": str,
      "description": str,
      "why_distinct": str
    }
  ]  # Length: 2 or 3 only
}
```

**MilestoneGeneration**
```python
{
  "milestones": [
    {
      "title": str,
      "description": str,
      "order_index": int,
      "depends_on": [int]
    }
  ]
}
```

**JourneyCoaching**
```python
{
  "response_text": str,
  "proposed_changes": [
    {
      "type": "ADD_MILESTONE" | "COMPLETE_MILESTONE" | "REVISE_WISH" | "ADD_BLOCKER",
      "data": dict
    }
  ]
}
```

### Quota Protection

Before every API call, `QuotaGuard` checks:
1. Per-session call count (configurable via `AI_CALLS_PER_SESSION_MAX`, default 50)
2. Per-hour call count across all sessions (configurable via `AI_CALLS_PER_HOUR_MAX`, default 20)

If either limit is reached, `AIService` raises `QuotaExhaustedError`. Route handlers catch this and render a graceful message: "The spirits need to rest. Please try again in a little while." No payment is suggested or required.

### Retry Logic

- Up to 3 attempts per call with exponential backoff: 1 s, 2 s, 4 s
- Retry on: HTTP 429 (rate limit), 503 (unavailable), connection timeout, JSON parse error
- Do not retry on: 400 (bad request), 403 (auth/permission failure)
- After 3 failures: raise `AIUnavailableError`; route handler returns a user-facing error without losing any journey data

### Fallback Behavior

There is no paid fallback provider. When AI is unavailable or quota is exhausted:
- LANDING and INVITATION: fully static fallback content renders without any AI call
- WISH_DISCOVERY: "The spirits are quiet right now. Your words have been saved — try again in a moment." Journey record and all user text are already persisted; no data is lost.
- PATH_DISCOVERY and milestone generation: offer a retry button; if repeated failure, display a holding message and allow the user to return later. Session state is preserved.

---

## Session and Security Design

### Token Generation

```python
import secrets, hashlib

raw_token = secrets.token_hex(32)   # 256 bits of entropy; satisfies ≥128-bit requirement
token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
# Store token_hash in DB; never store raw_token
```

### Recovery Link Mechanism

The recovery link uses a URL fragment to keep the secret out of server logs and HTTP `Referer` headers:

```
https://wish-trail.onrender.com/return#<raw_token>
```

- The fragment (`#<raw_token>`) is **never sent to the server** by the browser in HTTP requests.
- The `/return` page loads a minimal HTML page with inline JavaScript that reads `window.location.hash`, strips the `#`, and **POSTs the token in the request body** to `/return/verify`.
- Server logs record only `POST /return/verify` — no token value ever appears in a log line.
- The recovery link is displayed to the user **once** with a clear warning: "This link is your only way back. It is a secret — treat it like a password. Copy it now."
- The link is presented in a copyable `<input readonly>` element, not as a clickable anchor, to prevent accidental navigation that could expose it via `Referer`.

### Session Isolation

- Every database query that accesses journey data includes a `WHERE journey.session_id = :session_id` clause.
- `JourneyService` accepts a `session_id` parameter on every method and validates ownership before any read or write.
- Cross-session access returns a 404 (not a 403) to avoid information leakage about record existence.

### Log Hygiene

- Raw tokens are never passed to any logging call.
- Request logging middleware is configured to redact the `Authorization` header and any field named `token`.
- The `POST /return/verify` handler extracts the token from the body in the first line, hashes it immediately, and discards the raw value before any further processing.

### Rate Limiting

- `POST /wish/turn`: 10 requests per minute per IP (protects AI endpoint).
- `POST /paths/generate`: 5 requests per minute per IP.
- `POST /return/verify`: 20 requests per minute per IP (brute-force protection).
- All other AI-touching routes: 20 requests per minute per IP.
- Flask-Limiter with in-memory storage for single-process Railway deployment; Redis backend available as upgrade if horizontal scaling is needed.

### XSS Protection

- Jinja2 auto-escapes all template variables by default.
- User-supplied text that reaches the database is stripped of HTML tags via Bleach before storage.
- `Content-Security-Policy` header restricts script sources to `'self'`.
- No `eval` or `innerHTML` assignment in JavaScript; DOM updates use `textContent` or `insertAdjacentHTML` with server-escaped fragments.

---

## Deployment Architecture

### Hosting: Render Free Tier

Render provides a free Python web service with no credit card required. The application is accessible on a free `*.onrender.com` subdomain. No purchased domain is required.

**Known limitations (see Hackathon Limitations section):**
- Free web services spin down after 15 minutes of inactivity
- Cold start on first request after sleep: approximately 50–60 seconds
- Free bandwidth: 5 GB/month (sufficient for hackathon traffic)
- Render's free PostgreSQL is NOT used — it expires 30 days after creation and would delete all user data

### Database: Neon Free Tier

Neon provides a persistent PostgreSQL database with no credit card required and no time-based expiry on the free plan.

- 1 GB storage per project (sufficient for hackathon scale)
- 100 CU-hours of compute per month
- Compute scales to zero after 5 minutes of inactivity; resumes in ~300ms on next query (this is the DB side of a cold start, separate from Render's web service sleep)
- Connection string is standard `postgresql://`; SQLAlchemy connects without changes
- Migrations run via `flask db upgrade` in the Render release command

### Environment Variables

| Variable | Purpose |
|---|---|
| `FLASK_SECRET_KEY` | Flask cookie signing (flash messages only) |
| `DATABASE_URL` | Neon PostgreSQL connection string |
| `GEMINI_API_KEY` | Google Gemini API key (from AI Studio, no credit card) |
| `FLASK_ENV` | `production` or `development` |
| `AI_CALLS_PER_SESSION_MAX` | Per-session AI call budget (default: 50) |
| `AI_CALLS_PER_HOUR_MAX` | Per-hour AI call budget across all sessions (default: 20) |

All variables are set in Render's dashboard. The `.env.example` file documents keys without values. No secrets are hardcoded.

### Process Model

```
# Procfile
web: gunicorn --workers 2 --bind 0.0.0.0:$PORT "app:create_app()"
```

Two workers are safe with Neon PostgreSQL (which handles concurrent connections). Single worker for local SQLite development.

### Static Assets

Served by Gunicorn via Flask's built-in static file handling. No CDN required at hackathon scale.

---

## Zero-Cost Service Summary

All services in this architecture operate at zero monetary cost with no credit card required. This table summarises each service, its free allowance, material restrictions, and card requirement.

| Service | Role | Free Allowance | Key Restrictions | Credit Card Required? |
|---|---|---|---|---|
| **Google Gemini API** (`gemini-3.8-flash`) | AI provider | Project-specific; check AI Studio for RPM/TPM/RPD | Free-tier prompts may be read by human reviewers and used for model improvement; do not send personal data | No |
| **Neon** | Production PostgreSQL | 1 GB storage, 100 CU-hours/month, no expiry | Compute pauses after 5 min idle (resumes in ~300ms); no SLA on free tier | No |
| **Render** | Web hosting | 1 web service, 5 GB/month bandwidth | Spins down after 15 min idle (50–60s cold start); free Postgres NOT used (30-day expiry) | No |
| **SQLite** | Local development DB | Unlimited (local file) | Not used in production; no persistence across deployments | No |
| **Flask, SQLAlchemy, Jinja2, Gunicorn, Bleach, Flask-Limiter, Hypothesis, pytest** | Application stack | Open-source, free | No restrictions | No |

**Important caveats:**
- Free tier terms can change without notice. If any provider changes their free tier in ways that add cost, the architecture must be migrated to an equivalent zero-cost alternative.
- Google Gemini free-tier rate limits are not guaranteed and may vary. Always verify active limits in AI Studio before deployment.
- Neon's free plan does not include backups. For a production application beyond the hackathon, backups would need to be added (e.g., via a scheduled pg_dump to a free storage service).

---

## Hackathon Demonstration Limitations

These limitations are inherent to the zero-cost architecture and should be communicated to judges.

| Limitation | Cause | Impact | Mitigation |
|---|---|---|---|
| **Cold start delay (~50–60 seconds)** | Render free tier spins down after 15 min inactivity | First judge visit after idle period shows a slow initial load | Add a `/health` ping endpoint; use a free cron service (e.g., cron-job.org) to ping every 14 minutes during the demo window to keep the service warm |
| **AI rate limits** | Gemini free tier has per-project RPM/RPD limits | Concurrent judges may hit rate limits | QuotaGuard and retry logic handle this gracefully; users see a friendly wait message |
| **AI data privacy** | Gemini free tier: human reviewers may read prompts | Personal or sensitive user data should not be submitted | Privacy notice must inform users; prompt templates must not embed user-identifying data |
| **No database backups** | Neon free tier does not include automated backups | Data loss risk if Neon experiences an incident | Acceptable for hackathon; document the limitation; for post-hackathon use, add scheduled pg_dump |
| **1 GB database storage** | Neon free plan limit | Sufficient for hackathon; could fill with heavy testing | Monitor storage in Neon dashboard; prune test data before demo |
| **No custom domain** | Purchased domain not in budget | Application runs on `*.onrender.com` subdomain | Acceptable for hackathon judges; no impact on functionality |
| **Free tier availability not guaranteed** | Both Render and Neon can change their free tier terms | Architecture could become non-zero-cost | Architecture is portable; provider can be swapped by changing `DATABASE_URL` and deployment target |

---

## Correctness Properties

The following invariants must hold at all times and are enforced by the service layer.

### Property 1: Wish Immutability

`Journey.original_wish` is set exactly once (when the user confirms their wish at the end of WISH_DISCOVERY) and is never overwritten by any subsequent operation, including AI-proposed revisions.

For any journey `j` and any sequence of operations `ops` applied after wish confirmation:
- `j.original_wish` after `ops` equals `j.original_wish` before `ops`

### Property 2: One Active Journey Per Session

For any `UserSession`, at most one `Journey` with status not in `{COMPLETED, ARCHIVED}` exists at any point in time.

For any session `s` and any point in time `t`:
- `count(journeys where session_id = s.id and status not in {COMPLETED, ARCHIVED}) ≤ 1`

### Property 3: Path Cap Enforcement

The total number of `Path` records in `PENDING` or `ACCEPTED` status for a single `Journey` never exceeds 6.

For any journey `j`:
- `count(paths where journey_id = j.id and status in {PENDING, ACCEPTED}) ≤ 6`

### Property 4: State Machine Validity

Every `Journey.status` transition follows the defined directed graph; no journey can skip states or move backwards except via explicit revision restart.

For any journey `j` and any attempted transition from state `s` to state `t`:
- If `(s, t)` is not in the valid transition graph, the transition is rejected with `StateTransitionError`

### Property 5: AI Write Gate

No `INSERT` or `UPDATE` that originates from an AI response is committed to the database without a subsequent explicit confirmation action from the user (a distinct HTTP POST with `accepted: true`).

For any AI-proposed change `c`:
- `c` is persisted if and only if a confirmation request for `c` has been received and verified

### Property 6: Token Hash Isolation

The raw session token is never stored in the database, never written to any log, and never included in any HTTP response after the one-time delivery at session creation.

For any `UserSession` record in the database:
- `session.token_hash = sha256(raw_token)` and `raw_token` does not appear in any database column, log line, or HTTP response body

### Property 7: Wish Revision Append-Only

`WishRevision` records are only inserted, never updated or deleted. The revision history is the authoritative record of all wish wordings.

For any journey `j` and any revision `r` already persisted:
- `r.wish_text` and `r.created_at` are immutable after insertion

### Property 8: Milestone Dependency Acyclicity

The `depends_on` graph for milestones within a journey is a directed acyclic graph (DAG).

For any journey `j` and its milestone set `M`:
- The directed graph `G = (M, {(a, b) | b in a.depends_on})` contains no cycles

### Property 9: Session Expiry Enforcement

Any request that resolves a session must verify `expires_at > now()`; expired sessions are treated as non-existent.

For any session lookup with raw token `t` at time `now`:
- If `session.expires_at ≤ now`, the lookup returns None (session not found)

### Property 10: Cross-Session Isolation

Every query against `Journey`, `Path`, `Milestone`, `ProgressNote`, or `Blocker` includes a filter on `session_id`; no record from one session is readable by another.

For any two distinct sessions `s1` and `s2`, and any resource `r` belonging to `s1`:
- A request authenticated as `s2` cannot read or modify `r`

---

## Error Handling

### `AIUnavailableError`
**Condition**: All retry attempts against OpenAI fail and the Anthropic fallback also fails.
**Response**: Return a user-facing message explaining the spirits are unavailable. All data written before the AI call is already committed and safe.
**Recovery**: User may retry the action; the journey state does not advance and is not corrupted.

### `StateTransitionError`
**Condition**: A route handler attempts to move a journey to a state not reachable from the current state.
**Response**: Return HTTP 409 with a message. Log the attempted transition (without sensitive data) for debugging.
**Recovery**: Client is redirected to the current valid state view.

### `ValidationError`
**Condition**: User input fails length, character, or schema validation in `validators.py`.
**Response**: Return HTTP 422 with field-level error messages rendered in the form. No partial writes occur.
**Recovery**: User corrects input and resubmits; no state change has occurred.

### Session Not Found / Expired
**Condition**: `POST /return/verify` resolves to no session or an expired one.
**Response**: Return HTTP 404 (not 403, to avoid confirming record existence). Display a neutral message.
**Recovery**: User is directed to create a new session. Old data cannot be recovered by design.

### Database Transaction Failure
**Condition**: A commit fails mid-operation (e.g., connection drop, constraint violation).
**Response**: SQLAlchemy rolls back the transaction automatically. Route handler catches the exception and returns HTTP 500 with a safe error message.
**Recovery**: No partial data is written. User may retry; the operation is idempotent where possible.

### Path Quality Rejection
**Condition**: Generated paths fail the semantic distinctness check (simple similarity threshold in `journey_service.py`).
**Response**: The batch is discarded; user is informed that better options are being sought. A new generation attempt is triggered automatically (counts toward the 6-candidate cap).
**Recovery**: If the cap is reached, the user is prompted to revise their wish and restart path discovery.

---

## Testing Strategy

See the full [Testing Approach](#testing-approach) section below for detail. Summary:

- **Unit tests** (pytest): service logic, state machine transitions, token generation, AI response parsing.
- **Integration tests** (pytest + Flask test client): full HTTP request/response cycles with an in-memory SQLite database.
- **Property-based tests** (Hypothesis): token uniqueness/entropy invariants, wish immutability across arbitrary revision sequences, one-active-journey constraint across arbitrary multi-journey sessions, path cap enforcement.
- AI calls are mocked in all automated tests; no real API keys are required to run the test suite.

---

## Testing Approach

### Unit Tests (`tests/unit/`)

- **`test_state_machine.py`**: Verify every valid and invalid state transition. Confirm `StateTransitionError` is raised for disallowed moves.
- **`test_session_service.py`**: Token generation length and entropy; token hashing correctness; expiry calculation; resolution of valid and expired tokens.
- **`test_journey_service.py`**: Original wish immutability (write-once column); wish revision append-only log; one-active-journey constraint; path cap enforcement (6 candidates); AI change confirmation gate (changes not written without explicit confirm).
- **`test_ai_service.py`**: Structured output parsing for each schema; retry logic (mocked HTTP responses); fallback provider invocation; `AIUnavailableError` propagation.

### Integration Tests (`tests/integration/`)

- **`test_routes.py`**: Full request/response cycle for each route using Flask's test client with an in-memory SQLite database. Verifies correct template rendering, redirect chains, and HTTP status codes.
- **`test_db_operations.py`**: Atomic transaction rollback on failure; concurrent session isolation; migration forward/backward.

### Property-Based Tests (`tests/property/`) via Hypothesis

Property-based testing is particularly valuable for the following invariants:

**Token Properties (`test_token_properties.py`)**
- For any generated token, `sha256(token)` always resolves back to the same session (uniqueness and determinism).
- For any two independently generated tokens, they are never equal (collision resistance — probabilistic, verifiable across large samples).
- Token length is always exactly 64 hex characters (32 bytes).

**Journey Properties (`test_journey_properties.py`)**
- For any sequence of wish revision operations, `original_wish` is always equal to the first wish text ever set.
- For any session with N journeys, at most one journey is in a non-`COMPLETED`/non-`ARCHIVED` status at any point in time.
- For any journey, the count of `PENDING` + `ACCEPTED` paths never exceeds 6 across all generation batches.
- For any sequence of valid state transitions drawn from the allowed transition graph, the journey always ends in `COMPLETED` or `ARCHIVED` (no orphaned states).
- For any AI-proposed change, no database write occurs unless a subsequent confirmation action is recorded.

**Ouija Component Properties**
- For any sequence of keyboard input events on the Ouija component, the final selected string contains only characters from the grid (no injection).
- For any alias string of 1–64 characters, the component's output equals the input string (round-trip fidelity).

### What to Mock in Tests

- `AIService` is mocked in all unit and integration tests; no real LLM calls in the test suite.
- Database uses an in-memory SQLite instance created fresh per test function.
- `secrets.token_hex` is not mocked — real entropy is fast enough and keeps token tests meaningful.

---

## Key Technical Risks and Mitigations

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| **Gemini free quota exhausted or unavailable** | Medium | High | QuotaGuard enforces per-session and per-hour limits before calls are made. On exhaustion: graceful in-app message, no payment required. On provider outage: retry logic + AIUnavailableError path. LANDING/INVITATION work without AI. |
| **Recovery link lost by user** | Medium | High | Display with copy-button UI and strong warning at creation time. There is no server-side recovery path by design (secret must stay secret). Consider a one-time email delivery option as a future enhancement. |
| **SQLite write contention in development** | Low | Low | Use single Gunicorn worker locally; document this in README. Production uses PostgreSQL with connection pooling. |
| **Gemini returns malformed JSON** | Medium | Medium | `ai_service.py` validates against schema; retries on parse failure (up to 3x); after repeated failure surfaces friendly error without data loss. |
| **Token brute-force attack** | Low | High | 256-bit entropy makes brute force computationally infeasible; rate limiting on `/return/verify` (20 req/min/IP) as defense-in-depth. |
| **Fragment-based token intercepted by browser extension or clipboard** | Low | Medium | Token never travels over the network after creation; risk is client-side only. User education via warning message. No server-side mitigation is possible — this is inherent to the fragment approach. |
| **Path generation quality degrades** | Medium | Medium | `PathGeneration` schema includes `why_distinct` field; route handler rejects batches where paths are semantically near-identical (simple string similarity check); user can reject and regenerate up to the 6-candidate cap. |
| **Render cold start delay** | High | Medium | Service pings every 14 min via cron-job.org (free) during demo window. First-ever cold start is unavoidable but only happens once per idle period. Judges should be informed of this behavior. |
| **Milestone dependency cycles** | Low | High | `JourneyService.confirm_milestones()` validates the `depends_on` graph for cycles (topological sort) before writing; rejects cycles with a user-visible error. |
| **XSS via AI-generated content** | Low | High | All AI response text is treated as untrusted user input: escaped in Jinja2 templates, sanitized via Bleach before storage, and never injected via `innerHTML`. |
| **Neon free tier compute pause** | Low | Low | Neon scales to zero after 5 min; resumes in ~300ms. This is much faster than Render's cold start and unlikely to be user-visible. Connection pool in SQLAlchemy handles reconnection transparently. |
| **Gemini free-tier data terms** | Medium | Medium | Prompt templates must not embed user-identifying data. Privacy notice must inform users that AI processing uses Google's infrastructure on their standard free-tier terms. For post-hackathon use, migrate to paid tier or a provider with stronger data protections. |
