# Implementation Plan: WISH TRAIL

## Overview

Full end-to-end implementation of WISH TRAIL — a Python/Flask web application that guides users from wish discovery through path selection, commitment, and ongoing journey tracking. The stack is zero-cost and open-source throughout: Flask + SQLAlchemy + Jinja2 backend, SQLite locally / Neon PostgreSQL in production, Google Gemini API (free tier) for AI, deployed to Render free tier. Tasks are ordered to build incrementally: environment → models → services → routes → frontend → tests → deployment.

## Tasks

- [x] 1. Phase 1 — Project Setup and Python Environment
  - [x] 1.1 Initialise repository structure
    - Create the full directory skeleton: `app/`, `app/models/`, `app/services/`, `app/prompts/`, `app/blueprints/`, `app/templates/partials/`, `app/static/css/`, `app/static/js/`, `tests/unit/`, `tests/integration/`, `tests/property/`, `migrations/`
    - Add `.gitignore` covering Python, venv, and `.env` files
    - Add `README.md` placeholder
    - Add `.env.example` documenting all six env vars with placeholder values and comments: `FLASK_SECRET_KEY`, `DATABASE_URL`, `GEMINI_API_KEY`, `FLASK_ENV`, `AI_CALLS_PER_SESSION_MAX`, `AI_CALLS_PER_HOUR_MAX`
    - _Requirements: Req 20_

  - [x] 1.2 Pin dependencies in requirements.txt
    - Create `requirements.txt` with pinned versions: Flask 3.x, SQLAlchemy 2.x, Flask-Migrate, Flask-Limiter, Bleach, google-generativeai, httpx, Gunicorn, pytest, Hypothesis
    - Add `requirements-dev.txt` for test-only extras if needed
    - Verify `pip install -r requirements.txt` completes without errors in a fresh virtual environment; no package requires payment or a credit card
    - _Requirements: Req 20_

  - [x] 1.3 Implement application configuration
    - Create `app/config.py` with `DevelopmentConfig` (SQLite URI from `app.db`, `DEBUG=True`) and `ProductionConfig` (reads `DATABASE_URL` env var, `DEBUG=False`)
    - Both configs read `FLASK_SECRET_KEY`, `GEMINI_API_KEY`, `AI_CALLS_PER_SESSION_MAX` (default 50), `AI_CALLS_PER_HOUR_MAX` (default 20)
    - All env var reads must have safe defaults; no secret is hardcoded
    - _Requirements: Req 17, Req 20_

- [x] 2. Phase 2 — Flask Application Foundation
  - [x] 2.1 Implement Flask app factory and extensions
    - Implement `app/extensions.py` creating `db`, `migrate`, and `limiter` instances
    - Implement `app/__init__.py` `create_app(config=None)` factory: initialise extensions, register all five blueprints (landing, wish, paths, commitment, journey), add `GET /health` returning `{"status": "ok"}` HTTP 200
    - Verify `flask run` starts without error; `GET /health` returns HTTP 200; no circular import errors
    - _Requirements: Req 12, Req 17_

  - [x] 2.2 Implement input validation
    - Implement `app/validators.py` with `InputValidator` class
    - Methods: `validate_alias(text)` (1–64 chars, strip HTML), `validate_wish_text(text)` (1–5000 chars), `validate_progress_note(text)` (1–1000 chars), `sanitize(text)` (Bleach HTML strip)
    - All raise `ValidationError(field, message)` on failure
    - Unit test: empty alias → `ValidationError`; alias >64 chars → `ValidationError`; alias with `<script>` tag → sanitized; valid alias passes
    - _Requirements: Req 16, Req 10_

- [x] 3. Phase 3 — Database Models
  - [x] 3.1 Implement UserSession model
    - Implement `app/models/session.py` with `UserSession`: `id` (UUID PK), `alias` (VARCHAR 64, not null), `token_hash` (CHAR 64, unique, not null), `created_at` (TIMESTAMP, server default now), `last_seen_at` (TIMESTAMP), `expires_at` (TIMESTAMP, not null)
    - No raw token column anywhere in the model
    - Verify `token_hash` has a unique constraint; no `raw_token` or `token` column exists
    - _Requirements: Req 8, Req 16, Req 18_

  - [x] 3.2 Implement Journey and WishRevision models
    - Implement `app/models/journey.py`
    - `Journey`: `id` (UUID PK), `session_id` (FK → UserSession), `status` (Enum: WISH_DISCOVERY, PATH_DISCOVERY, COMMITMENT, JOURNEY, COMPLETED, ARCHIVED), `original_wish` (TEXT, nullable — set once via service layer), `current_wish` (TEXT, nullable), `active_path_id` (UUID FK → Path, nullable), `discovery_turn_count` (Integer, default 0), `discovery_log` (TEXT, nullable — JSON array), `wish_plan_divergence` (Boolean, default False), `created_at`, `updated_at`
    - `WishRevision`: `id` (UUID PK), `journey_id` (FK → Journey), `wish_text` (TEXT), `revision_reason` (TEXT, nullable), `created_at` (TIMESTAMP, append-only)
    - _Requirements: Req 2, Req 5, Req 6, Req 7, Req 18_

  - [x] 3.3 Implement Path model
    - Implement `app/models/path.py`
    - `Path`: `id` (UUID PK), `journey_id` (FK → Journey), `title` (VARCHAR 200), `description` (TEXT), `requirements_text` (TEXT), `challenges_text` (TEXT), `time_horizon` (VARCHAR 20: "weeks"/"months"/"years"), `status` (Enum: PENDING, ACCEPTED, REJECTED), `generation_batch` (Integer, default 0), `rejection_reason` (TEXT, nullable), `created_at`
    - Verify `status` enum covers exactly PENDING, ACCEPTED, REJECTED; `rejection_reason` is nullable
    - _Requirements: Req 3, Req 18_

  - [x] 3.4 Implement Milestone, ProgressNote, Blocker, and ProgressLog models
    - Implement `app/models/milestone.py`
    - `Milestone`: `id` (UUID PK), `journey_id` (FK → Journey), `title` (VARCHAR 200), `description` (TEXT), `rough_duration` (VARCHAR 100), `order_index` (Integer), `depends_on` (JSON, default []), `completed` (Boolean, default False), `completed_at` (TIMESTAMP, nullable), `created_at`
    - `ProgressNote`: `id` (UUID PK), `milestone_id` (FK → Milestone), `note_text` (TEXT), `created_at` — milestone-scoped completion notes only
    - `Blocker`: `id` (UUID PK), `milestone_id` (FK → Milestone), `description` (TEXT), `resolved` (Boolean, default False), `resolved_at` (TIMESTAMP, nullable), `created_at`
    - `ProgressLog`: `id` (UUID PK), `journey_id` (FK → Journey), `entry_type` (VARCHAR 40: one of MILESTONE_COMPLETE, BLOCKER_REPORTED, BLOCKER_RESOLVED, WISH_REVISED, PATH_CHANGED, PLAN_REVISED, JOURNEY_COMPLETED, JOURNEY_ARCHIVED, COACHING_CHANGE_APPLIED), `entry_data` (TEXT, JSON-serialised detail, nullable), `created_at` — journey-wide event log, distinct from milestone-scoped ProgressNote
    - `depends_on` defaults to empty list; `ProgressNote` has no mutable columns; `Blocker` mutable only via `resolved`/`resolved_at`
    - Verify: all four models import cleanly; `ProgressLog.journey_id` FK → Journey (not Milestone); `ProgressNote.milestone_id` FK → Milestone (not Journey)
    - _Requirements: Req 4, Req 5, Req 18_

  - [x] 3.5 Implement AICallLog, StagedMilestones, and StagedProposal models
    - `AICallLog` in `app/models/ai_call_log.py`: `id` (UUID PK), `session_id` (UUID FK → UserSession), `called_at` (TIMESTAMP, server default now, not null); index on `(session_id, called_at)` and on `called_at` alone
    - `StagedMilestones` in `app/models/staged.py`: `id` (UUID PK), `journey_id` (UUID FK → Journey, unique — one staging record per journey at a time), `milestones_json` (TEXT, JSON-serialised list of milestone dicts), `revision_count` (Integer, default 0), `created_at`, `updated_at` — temporary; deleted when milestones are confirmed or the journey moves past COMMITMENT
    - `StagedProposal` in `app/models/staged.py`: `id` (UUID PK, used as the unguessable proposal identifier), `journey_id` (UUID FK → Journey), `session_id` (UUID FK → UserSession), `change_type` (VARCHAR 40: ADD_MILESTONE, COMPLETE_MILESTONE, REVISE_WISH, ADD_BLOCKER), `change_data` (TEXT, JSON), `created_at`, `consumed` (Boolean, default False) — each proposal is single-use; once confirmed, `consumed` is set to True
    - No PII or prompt content stored in either model
    - Verify: `StagedMilestones.journey_id` has a unique constraint; `StagedProposal.consumed` defaults False; both models import cleanly alongside existing models
    - _Requirements: Req 4, Req 5, Req 9, Req 20_

  - [x] 3.6 Generate and verify initial database migration
    - Run `flask db init` and `flask db migrate -m "initial"` to generate the Alembic migration covering all eleven models (UserSession, Journey, WishRevision, Path, Milestone, ProgressNote, Blocker, ProgressLog, AICallLog, StagedMilestones, StagedProposal)
    - Run `flask db upgrade` against a local SQLite file; verify all eleven tables and their columns exist
    - Verify `flask db downgrade` and `flask db upgrade` round-trip without error; verify that the Journey → Path circular FK (Journey.active_path_id → Path.id while Path.journey_id → Journey.id) is handled in the migration with `use_alter=True` on one side so Alembic does not produce an unresolvable dependency
    - _Requirements: Req 12, Req 18_

- [x] 4. Phase 4 — Session Creation and Secure Recovery
  - [x] 4.1 Implement SessionService
    - Implement `app/services/session_service.py`
    - `create_session(alias)`: generate `secrets.token_hex(32)`, store only `sha256(token).hexdigest()` as `token_hash`, set `expires_at = utcnow + 90 days`, return `(session_id, raw_token)`
    - `resolve_session(raw_token)`: hash input, query by `token_hash` where `expires_at > utcnow`, return `UserSession` or `None`
    - `touch_session(session_id)`: update `last_seen_at`
    - Raw token is never assigned to a local variable after hashing, never logged, never stored
    - Unit test: token is 64 hex chars; `resolve_session` returns None for wrong token; returns None for expired session; returns session for valid token; `last_seen_at` updated by `touch_session`
    - _Requirements: Req 8, Req 16_

  - [x] 4.2 Implement landing blueprint and session recovery routes
    - Implement `app/blueprints/landing.py`: `GET /` renders `landing.html` (static, no AI call); `GET /return` renders a minimal recovery page that loads `static/js/recovery.js` via a normal `<script src="...">` tag — no inline scripts; `POST /return/verify` calls `SessionService.resolve_session()`, returns HTTP 404 on failure, stores `session_id` in a signed server-side Flask session cookie on success, then calls `touch_session(session_id)` and redirects to `GET /journey`
    - Implement `app/static/js/recovery.js`: on `DOMContentLoaded`, read `window.location.hash`, strip the leading `#`, POST `{token: value}` to `/return/verify` as `application/json`; on success (2xx) follow the redirect; on 404 render an in-page "session not found" message without navigating away
    - Rate-limit `POST /return/verify` at 20/min/IP
    - The absence of inline scripts means the CSP header `script-src 'self'` (set in task 13.5) covers this page without any `unsafe-inline` exception
    - Add CSRF protection to `POST /return/verify` (and all other state-changing POST routes) using Flask-WTF's CSRF token or a double-submit cookie; document the chosen approach in a code comment in `app/__init__.py`
    - Integration test: valid token → 302 redirect to `/journey`; invalid token → 404; expired token → 404; verify the recovery page HTML contains zero `<script>` tags with inline content; also verify that `POST /invitation` (task 4.3) sets the Flask session cookie immediately after creating the session — users must not need to use the recovery link to establish a session they just created
    - _Requirements: Req 8, Req 16_

  - [x] 4.3 Implement invitation route and recovery link delivery
    - Implement `POST /invitation` in the landing blueprint: validate alias via `InputValidator.validate_alias()`, call `SessionService.create_session(alias)`, render `invitation_confirm.html` displaying recovery link as `https://<host>/return#<raw_token>` in a `<input type="text" readonly>` with a copy-to-clipboard button and warning text
    - The raw token appears in the `value` attribute of the readonly input as part of the full recovery URL string (e.g. `https://host/return#TOKEN`). This is intentional and is the only place it may appear in any HTTP response. It must not appear in: URL query parameters, HTTP request or response headers, server logs, any other HTML attribute (action, src, href, data-*, name), or any response body other than this one confirmation page. The readonly input is not a submittable field (it has no `name` attribute that would be sent in a form POST).
    - Integration test: `POST /invitation` with valid alias → response contains `#<token>` in a readonly input; token does not appear in any server log
    - _Requirements: Req 1, Req 8, Req 16_

- [x] 5. Phase 5 — Journey Lifecycle and State Machine
  - [x] 5.1 Implement AppStateEngine
    - Implement `app/services/state_machine.py`
    - `AppState` enum: WISH_DISCOVERY, PATH_DISCOVERY, COMMITMENT, JOURNEY, COMPLETED, ARCHIVED
    - Valid transitions (directed): WISH_DISCOVERY → PATH_DISCOVERY, PATH_DISCOVERY → COMMITMENT, COMMITMENT → JOURNEY, JOURNEY → COMPLETED, JOURNEY → ARCHIVED, JOURNEY → PATH_DISCOVERY, JOURNEY → WISH_DISCOVERY
    - `transition(current, next)` raises `StateTransitionError` for any unlisted pair
    - Unit test: all 7 valid transitions succeed; ≥10 invalid transitions (e.g., WISH_DISCOVERY → COMMITMENT, COMPLETED → JOURNEY) raise `StateTransitionError`
    - _Requirements: Req 5, Req 9_

  - [x] 5.2 Implement JourneyService core
    - Implement `app/services/journey_service.py` core methods
    - `create_journey(session_id)`: raise `ActiveJourneyExistsError` if a non-COMPLETED/ARCHIVED journey exists; otherwise insert Journey in WISH_DISCOVERY status
    - `get_active_journey(session_id)`: return active Journey or None
    - `transition_state(journey_id, session_id, new_state)`: validate session ownership (HTTP 404 if mismatch), call AppStateEngine, update `Journey.status` and `updated_at`
    - Unit test: `create_journey` with existing active journey raises `ActiveJourneyExistsError`; with completed journey it succeeds; `transition_state` with wrong `session_id` returns 404
    - _Requirements: Req 5, Req 7, Req 9_

  - [x] 5.3 Implement journey completion and archival
    - Add to `JourneyService`: `complete_journey(journey_id, session_id)` — transition to COMPLETED; insert a `ProgressLog` entry with `entry_type=JOURNEY_COMPLETED`; delete any `StagedMilestones` or unconsumed `StagedProposal` rows for the journey
    - `archive_journey(journey_id, session_id)` — transition to ARCHIVED; insert a `ProgressLog` entry with `entry_type=JOURNEY_ARCHIVED`; delete any `StagedMilestones` or unconsumed `StagedProposal` rows for the journey
    - Neither method deletes any Journey, WishRevision, Path, Milestone, ProgressNote, or Blocker data
    - After either, `create_journey()` becomes available for the session
    - Unit test: after `complete_journey`, status is COMPLETED; a `ProgressLog` row with `entry_type=JOURNEY_COMPLETED` exists; `StagedMilestones` and unconsumed `StagedProposal` rows for the journey are deleted; `create_journey` succeeds for the session; `complete_journey` called twice raises `StateTransitionError`; Journey, WishRevision, Path, Milestone, ProgressNote, Blocker data row counts are unchanged
    - _Requirements: Req 5, Req 7, Req 9_

  - [x] 5.4 Implement journey and wish history retrieval
    - Add to `JourneyService`: `get_journey_history(session_id)` — return all journeys ordered by `created_at` descending, each with `id`, `status`, `original_wish` (truncated to 100 chars), `created_at`, `updated_at`
    - `get_journey_detail(journey_id, session_id)` — return full journey data including WishRevisions (ordered by `created_at`), Paths, Milestones with ProgressNotes and Blockers; enforce session ownership on both methods
    - Integration test: session A's journeys not returned when queried with session B's ID; wish revisions in chronological order
    - _Requirements: Req 6, Req 7_

- [x] 6. Phase 6 — AI Provider Integration
  - [x] 6.1 Create prompt templates
    - Create all five Jinja2 prompt templates in `app/prompts/`:
    - `wish_discovery.jinja2`: receives `conversation_history`, `turn_count`; asks one follow-up question based on gaps
    - `sufficiency_check.jinja2`: receives `wish_summary_fields`; returns sufficiency score
    - `path_generation.jinja2`: receives `wish_summary`; generates 2–3 distinct paths
    - `milestone_generation.jinja2`: receives `wish_summary`, `selected_path`; generates 3–6 milestones
    - `journey_coaching.jinja2`: receives `journey_context`, `blocker_description`; proposes adaptations
    - No template embeds raw user PII; wish context is passed as structured fields
    - Verify each template renders without Jinja2 errors given a minimal context dict
    - _Requirements: Req 9, Req 11, Req 20_

  - [x] 6.2 Implement QuotaGuard
    - Implement `app/services/ai_quota.py`
    - `QuotaGuard.check_and_record(session_id)`: within a single database transaction, count `AICallLog` rows for the session (total) and rows in the last 60 minutes globally; raise `QuotaExhaustedError` if either limit reached; on success insert a new `AICallLog` row and commit — the count and insert must be atomic to prevent race conditions under concurrent requests. Use `SELECT ... FOR UPDATE` or a database-level unique constraint approach appropriate for the target DB (Neon Postgres supports `SELECT FOR UPDATE`; SQLite serialises writes by default)
    - Limits read from config (`AI_CALLS_PER_SESSION_MAX`, `AI_CALLS_PER_HOUR_MAX`)
    - `QuotaExhaustedError` carries a user-facing atmospheric message
    - Unit test: session max=3 → 4th call raises `QuotaExhaustedError`; hour max=2 → 3rd call from any session raises `QuotaExhaustedError`; after 1 hour (mock time) counter resets
    - Add `QuotaGuard.record_attempt(session_id)`: inserts one `AICallLog` row without checking limits; used by AIService to count every actual provider request including retries
    - _Requirements: Req 9, Req 20_

  - [x] 6.3 Implement AIService
    - Implement `app/services/ai_service.py`
    - `AIService.call(prompt_name, context_dict, schema_validator)`:
      1. Call `QuotaGuard.check_and_record(session_id)` exactly once per user-initiated action, before any provider attempt. If `QuotaExhaustedError` is raised, propagate immediately — do not attempt to call the provider.
      2. Render the prompt via Jinja2 from `app/prompts/`.
      3. Attempt to call `gemini-3.8-flash` via the `google-generativeai` SDK with `generation_config={"response_mime_type": "application/json"}` and a 20-second timeout.
      4. Retry loop (provider-level only, quota already checked): up to 3 provider attempts total (1 initial + 2 retries), backoff 1s/2s between attempts, retry on HTTP 429 (respecting `Retry-After` header if present), 503, connection timeout, or JSON parse failure. Do not retry on 400 or 403.
      5. Each provider attempt (including retries) is counted separately in the `AICallLog` by calling `QuotaGuard.record_attempt(session_id)` (a write-only method that inserts an `AICallLog` row without checking limits). This ensures the quota accurately reflects total provider consumption.
      6. After all 3 attempts fail, raise `AIUnavailableError`.
    - Never writes to the application data tables (Journey, Path, Milestone, etc.)
    - Unit test with mocked SDK: (a) success on first attempt → 1 AICallLog row; (b) 429 on first two attempts then success → 3 AICallLog rows, result returned; (c) three consecutive failures → 3 AICallLog rows, `AIUnavailableError` raised; (d) `QuotaExhaustedError` from `check_and_record` → 0 provider calls, 0 AICallLog rows from retry loop; (e) 429 response with `Retry-After: 5` → retry delayed by 5 seconds (mock `time.sleep`)
    - _Requirements: Req 9, Req 12_

  - [x] 6.4 Implement AI output schema validators
    - Implement `app/ai_schemas.py` with four validators:
    - `validate_wish_discovery_turn(data)`: requires `ai_response` (str), `sufficiency_score` (int 0–100), `ready_to_proceed` (bool)
    - `validate_path_generation(data)`: requires `paths` list of 2–3 items each with `title` (str ≤8 words), `description` (str), `why_distinct` (str); rejects fewer than 2 or more than 3
    - `validate_milestone_generation(data)`: requires `milestones` list of 3–6 items each with `title`, `description`, `order_index` (int), `depends_on` (list of ints); rejects outside this range
    - `validate_journey_coaching(data)`: requires `response_text` (str), `proposed_changes` (list, may be empty); each change has `type` (one of ADD_MILESTONE, COMPLETE_MILESTONE, REVISE_WISH, ADD_BLOCKER) and `data` (dict)
    - All raise `AIResponseInvalidError` on failure
    - Unit test: each validator accepts a conforming dict and rejects a dict missing required fields; `validate_path_generation` rejects 1-path and 4-path responses; `validate_milestone_generation` rejects 2-milestone and 7-milestone responses
    - _Requirements: Req 9, Req 12_

- [x] 7. Phase 7 — Wish Discovery
  - [x] 7.1 Implement wish discovery in JourneyService
    - Add to `JourneyService`: `record_discovery_turn(journey_id, session_id, user_message)` — append `{role: "user", content: user_message}` to `Journey.discovery_log`, increment `discovery_turn_count`, call `AIService.call("wish_discovery", ...)`, append AI response to log, return `WishDiscoveryTurn` dict
    - If `discovery_turn_count >= 6` OR `response.sufficiency_score >= 70`, set `response.ready_to_proceed = True`; user can always call `confirm_wish` regardless
    - Unit test: after 6 calls `ready_to_proceed` is True regardless of score; `discovery_log` grows by 2 entries per turn; `AIUnavailableError` propagates without mutating `discovery_turn_count`
    - _Requirements: Req 2_

  - [x] 7.2 Implement wish confirmation in JourneyService
    - Add to `JourneyService`: `confirm_wish(journey_id, session_id, wish_summary_fields)` — set `Journey.original_wish` only if currently NULL (raise `WishAlreadyConfirmedError` if called twice); set `Journey.current_wish`; insert first `WishRevision` record; transition state to PATH_DISCOVERY
    - `wish_summary_fields` dict with keys: `goal`, `motivation`, `constraints`, `resources`
    - Unit test: calling `confirm_wish` twice raises `WishAlreadyConfirmedError`; `original_wish` matches first call's input; `WishRevision` has exactly one row; state is PATH_DISCOVERY
    - _Requirements: Req 2, Req 6_

  - [x] 7.3 Implement wish blueprint
    - Implement `app/blueprints/wish.py`:
    - `GET /wish`: render `wish_discovery.html` with current discovery log
    - `POST /wish/turn` (rate-limited 10/min/IP): call `record_discovery_turn`, render `_dialogue_turn.html` partial
    - `POST /wish/confirm`: call `confirm_wish`, redirect to `GET /paths`
    - `POST /wish/skip`: confirm with partial summary, show warning if `sufficiency_score < 50`
    - On `AIUnavailableError`: render atmospheric holding message without losing user's text
    - Integration test: `POST /wish/turn` with mocked AI returns dialogue fragment; `POST /wish/skip` with no prior turns still creates WishRevision and transitions state; `AIUnavailableError` returns HTTP 200 with friendly message (not 500)
    - _Requirements: Req 2, Req 10, Req 15_

- [x] 8. Phase 8 — Path Generation and User Decisions
  - [x] 8.1 Implement path generation in JourneyService
    - Add to `JourneyService`: `generate_paths(journey_id, session_id)` — check `count(PENDING + ACCEPTED paths) < 6`; raise `PathCapReachedError` if at cap; call `AIService.call("path_generation", ...)` with `validate_path_generation`; perform basic Jaccard similarity check on title word sets (> 0.7 = too similar — discard batch, count toward cap); insert Path records with status=PENDING; return list of new paths
    - Unit test: cap enforced at 6; near-identical batch discarded without DB write; only PENDING or ACCEPTED paths count toward cap
    - _Requirements: Req 3_

  - [x] 8.2 Implement path actions in JourneyService
    - Add to `JourneyService`:
    - `accept_path(journey_id, session_id, path_id)`: mark ACCEPTED, set `Journey.active_path_id`, transition to COMMITMENT
    - `reject_path(journey_id, session_id, path_id, reason)`: mark REJECTED, store reason
    - `request_path_variant(journey_id, session_id, path_id, modification_request)`: call AI with original path context + modification, add new PENDING path (counts toward cap)
    - `propose_own_path(journey_id, session_id, free_text)`: call AI to reformat into standard structure, add as PENDING path (counts toward cap)
    - All methods enforce session ownership
    - Unit test: `accept_path` transitions to COMMITMENT; `reject_path` sets status and reason; `request_path_variant` at cap raises `PathCapReachedError`; `propose_own_path` result has all required path fields
    - _Requirements: Req 3_

  - [x] 8.3 Implement paths blueprint
    - Implement `app/blueprints/paths.py`:
    - `GET /paths`: render `path_discovery.html` with all non-REJECTED paths
    - `POST /paths/generate` (rate-limited 5/min/IP): call `generate_paths`, render `_path_card.html` partials
    - `POST /paths/accept`: call `accept_path`, redirect to `GET /commitment`
    - `POST /paths/reject`: call `reject_path`, re-render path list
    - `POST /paths/variant` (rate-limited 5/min/IP): call `request_path_variant`
    - `POST /paths/propose`: call `propose_own_path`
    - `POST /paths/question` (rate-limited 10/min/IP): call AI with inline path clarification prompt
    - On `PathCapReachedError`: render prompt to select from existing candidates or revise wish
    - Integration test: `POST /paths/generate` with mocked AI returns path cards; `POST /paths/accept` redirects to `/commitment`; cap-reached renders correct holding message
    - _Requirements: Req 3, Req 10_

- [x] 9. Phase 9 — Milestone Planning and Commitment
  - [x] 9.1 Implement milestone generation in JourneyService
    - Add to `JourneyService`: `generate_milestones(journey_id, session_id)` — call `AIService.call("milestone_generation", ...)` with `validate_milestone_generation`; return proposed milestone list as Python list of dicts
    - Does NOT write to the database; caller is responsible for staging until user confirms (AI Write Gate)
    - Unit test: returns list of 3–6 dicts; no Milestone row exists in DB after call; calling twice returns the latest response each time
    - _Requirements: Req 4, Req 9_

  - [x] 9.2 Implement milestone confirmation in JourneyService
    - Add to `JourneyService`: `confirm_milestones(journey_id, session_id, milestone_data)` — perform topological sort on `depends_on` indices to validate DAG (raise `MilestoneCycleError` with user-friendly message if cycle detected); insert all Milestone rows atomically in a single SQLAlchemy transaction; transition Journey to JOURNEY state
    - This is the AI Write Gate: milestones are persisted only here, not in `generate_milestones`
    - Unit test: cycle `[0→1, 1→0]` raises `MilestoneCycleError`; valid DAG inserts all rows in one transaction; rolled-back transaction leaves no partial rows; state transitions to JOURNEY
    - _Requirements: Req 4, Req 9, Req 12_

  - [x] 9.3 Implement commitment blueprint
    - Implement `app/blueprints/commitment.py`:
    - `GET /commitment`: render `commitment.html` with selected path
    - `POST /commitment/generate-milestones` (rate-limited 5/min/IP): call `generate_milestones`, upsert a `StagedMilestones` row for the journey (create if absent, update if present), increment `revision_count`; if `revision_count` would reach 4, reject the request with an atmospheric message before calling AI (Req 4 AC2); render the proposed milestone list for review
    - `POST /commitment/accept-milestones`: load the `StagedMilestones` row for the journey (404 if absent — prevents confirming a proposal that was never generated), call `confirm_milestones(journey_id, session_id, milestone_data)`, delete the `StagedMilestones` row, render the recovery link display page
    - `POST /commitment/revise-milestones` (rate-limited 5/min/IP): same as generate-milestones but requires an existing `StagedMilestones` row to already exist (user must have generated at least once); increments `revision_count` and replaces `milestones_json`
    - `StagedMilestones` rows are also deleted by `archive_journey` and `complete_journey` to prevent orphaned staging data
    - Integration test: three revision rounds succeed; fourth revision attempt is rejected before the AI call with an atmospheric HTTP 200 message (not an error); `confirm_milestones` is called only after `accept-milestones`; `StagedMilestones` row is absent after acceptance; attempting `accept-milestones` with no staged row returns 404
    - _Requirements: Req 4, Req 9_

- [x] 10. Phase 10 — Progress Tracking, Blockers, and Plan Adaptation
  - [x] 10.1 Implement milestone progress in JourneyService
    - Add to `JourneyService`:
    - `update_milestone_status(journey_id, session_id, milestone_id, status, note)`: validate note is non-empty for status=completed (raise `ValidationError`); update Milestone; insert a `ProgressNote` row (milestone-scoped); insert a `ProgressLog` row on the Journey with `entry_type=MILESTONE_COMPLETE` and `entry_data` referencing the milestone ID
    - `get_contextual_reentry(session_id)`: query the active journey (if any) and return a dict with `last_completed_milestone` (most recently completed Milestone for the active journey), `latest_progress_log_entry` (most recent `ProgressLog` row for the active journey), `unresolved_blocker` (oldest unresolved Blocker for the active journey). If there is no active journey, return `{active_journey: None}` — the caller (task 10.4) uses this to route to the history/returning view instead of journey.html
    - Unit test: completing milestone without note raises `ValidationError`; `get_contextual_reentry` returns most recent event; with no progress all three fields are None
    - _Requirements: Req 5_

  - [x] 10.2 Implement blocker handling in JourneyService
    - Add to `JourneyService`:
    - `report_blocker(journey_id, session_id, milestone_id, description)`:
      - Validate session ownership; verify milestone belongs to the journey
      - Insert a `Blocker` record
      - Call `AIService.call("journey_coaching", ...)` with `validate_journey_coaching`
      - For each item in `proposed_changes` returned by the AI, insert a `StagedProposal` row with a new UUID `id`, `journey_id`, `session_id`, `change_type`, `change_data` (JSON-serialised), `consumed=False`
      - Return the `JourneyCoachingResponse` dict including the `StagedProposal` UUIDs so the template can render confirm buttons — the client receives only proposal UUIDs, never raw change_type/change_data
    - `confirm_coaching_change(journey_id, session_id, proposal_id)`:
      - Look up `StagedProposal` by `id`; verify `session_id` matches and `journey_id` matches; raise HTTP 404 if not found
      - If `consumed=True`, return a 409 (already applied) — do not apply again
      - Apply the change atomically based on the staged `change_type`/`change_data`: ADD_MILESTONE inserts a Milestone, REVISE_WISH calls `revise_wish`, COMPLETE_MILESTONE calls `update_milestone_status`, ADD_BLOCKER inserts a Blocker
      - Set `consumed=True` and insert a `ProgressLog` entry with `entry_type=COACHING_CHANGE_APPLIED`
    - `resolve_blocker(journey_id, session_id, blocker_id)`: validate session ownership; mark Blocker resolved, set `resolved_at`; insert a `ProgressLog` entry with `entry_type=BLOCKER_RESOLVED`
    - Unit test: `report_blocker` with mocked AI (2 proposed changes) inserts 2 `StagedProposal` rows and 0 Milestone/WishRevision rows; `confirm_coaching_change` with a valid proposal_id applies the change and sets `consumed=True`; calling `confirm_coaching_change` a second time with the same proposal_id returns 409; a proposal_id belonging to a different session returns 404
    - _Requirements: Req 5, Req 9_

  - [x] 10.3 Implement wish revision during JOURNEY
    - Add to `JourneyService`: `revise_wish(journey_id, session_id, new_wish_text)` — verify `original_wish` is not NULL; insert new WishRevision (never modify `original_wish`); update `current_wish`; check divergence via word-overlap Jaccard similarity < 0.3 = diverged; set `Journey.wish_plan_divergence = True` if diverged; insert a `ProgressLog` entry with `entry_type=WISH_REVISED`; also insert `ProgressLog` entries with the appropriate `entry_type` in `complete_journey` (JOURNEY_COMPLETED) and `archive_journey` (JOURNEY_ARCHIVED) — update tasks 5.3 to use the `ProgressLog` model rather than a ProgressNote for lifecycle events
    - Unit test: after `revise_wish`, `original_wish` is unchanged; `WishRevision` count is +1; `current_wish` updated; significantly different text sets `wish_plan_divergence = True`; near-identical revision does not
    - _Requirements: Req 5, Req 6_

  - [x] 10.4 Implement journey blueprint
    - Implement `app/blueprints/journey.py`:
    - `GET /journey`: call `get_contextual_reentry(session_id)`; if `active_journey` is None, redirect to `GET /journey/history` (returning view — do not render an empty journey page or raise an error); otherwise render `journey.html` with contextual summary
    - `GET /journey/history`: render `returning.html` with `get_journey_history(session_id)` result and a "Start a new journey" button if no active journey exists
    - `GET /journey/detail`: render full plan, wish history, and progress log for the active journey
    - `POST /journey/milestone/update`: call `update_milestone_status`; insert `ProgressLog` entry
    - `POST /journey/blocker/report` (rate-limited 10/min/IP): call `report_blocker`, render coaching response including confirm buttons that post StagedProposal UUIDs only (no raw change_type or change_data in the form); proposed changes are not in the DB as application data until confirmed
    - `POST /journey/blocker/confirm`: accept `proposal_id` from form; call `confirm_coaching_change(journey_id, session_id, proposal_id)`; render updated journey state
    - `POST /journey/blocker/resolve`: call `resolve_blocker`
    - `POST /journey/wish/revise`: call `revise_wish`, render divergence warning if `wish_plan_divergence` flag is set
    - `POST /journey/complete`: call `complete_journey`; insert `ProgressLog` entry with `entry_type=JOURNEY_COMPLETED`; redirect to `GET /journey/history`
    - `POST /journey/archive`: call `archive_journey`; insert `ProgressLog` entry with `entry_type=JOURNEY_ARCHIVED`; redirect to `GET /journey/history`
    - All state-changing POST routes enforce session ownership via the Flask session cookie and include CSRF protection (established in task 4.2)
    - Integration test: `GET /journey` with no active journey → 302 to `/journey/history`; `GET /journey` with completed milestone → renders milestone in contextual view; `POST /journey/blocker/report` with mocked AI → StagedProposal rows exist, no Milestone rows created; `POST /journey/blocker/confirm` with valid proposal_id → Milestone created, `consumed=True`; `POST /journey/blocker/confirm` with same proposal_id again → 409
    - _Requirements: Req 5, Req 6, Req 7, Req 10_

- [x] 11. Phase 11 — Ouija Component and Invitation Frontend
  - [x] 11.1 Implement ouija.js
    - Implement `app/static/js/ouija.js` as a self-contained ES2020 class: `class OuijaBoard { constructor(containerEl, onSelectCallback) }`
    - Renders letter grid (A–Z, SPACE, DELETE) as CSS grid inside `containerEl`; each cell: `role="gridcell"`, `tabindex="0"`, `aria-label="<letter>"`; grid: `role="grid"`, `aria-label="Letter selection board"`
    - Selection via mouse click, touch tap, or keyboard (arrow keys navigate, Enter/Space selects)
    - On selection: append to internal buffer (max 64 chars), DELETE removes last char, fires `onSelectCallback(currentBuffer)`; assembled string displayed in `role="status"` element
    - Respects `prefers-reduced-motion`: skip CSS transition animations if `matchMedia('(prefers-reduced-motion: reduce)').matches`
    - No `eval`, no `innerHTML` assignments (use `textContent` and `createElement`); no external dependencies
    - Manual test: letter clicks update display; arrow keys cycle cells; Enter selects; DELETE removes; assembling "TEST" fires callback with "TEST"
    - _Requirements: Req 1, Req 13, Req 14_

  - [x] 11.2 Implement ouija.css and main.css atmospheric variables
    - Implement `app/static/css/ouija.css`: responsive grid layout for letter board (works at 375px), cell hover/focus/selected states with atmospheric styling, visible focus ring, assembled-alias display area, confirm button; all colours meet WCAG 2.1 AA contrast
    - Implement `app/static/css/main.css` CSS custom properties: `--color-bg` (near-black), `--color-surface` (dark purple-grey), `--color-accent` (muted green or amber), `--color-text` (off-white), `--font-serif`, `--font-mono`, `--border-radius`, `--spacing-*`; global reset, typography defaults, button base styles, form input styles, loading overlay (hidden by default, full-screen semi-transparent with CSS spinner)
    - Verify at 375px: letter grid fully visible without horizontal scroll; all text passes WCAG 2.1 AA contrast; focus ring visible on every interactive element
    - _Requirements: Req 13, Req 14, Req 15_

  - [x] 11.3 Implement invitation templates
    - Implement `app/templates/invitation.html`: extends `base.html`; includes `ouija.css` and `ouija.js`; creates `OuijaBoard` instance; wires `onSelectCallback` to update hidden `<input name="alias">` and visible display span; includes confirm button submitting `POST /invitation`; visible label "Choose your name for this journey" linked via `aria-labelledby`
    - Implement `app/templates/invitation_confirm.html`: shows recovery link in `<input type="text" readonly id="recovery-link">` with a copy-to-clipboard button; the button's click handler in `invitation_confirm.html`'s companion `static/js/invitation.js` first tries `navigator.clipboard.writeText(value)` (requires HTTPS or localhost); if `navigator.clipboard` is undefined or throws, falls back to `select()` on the input element followed by `document.execCommand('copy')` (deprecated but broadly supported); if both methods fail, the button's text changes to "Select the link above and copy it manually"; warning text states the link is a secret and losing it means losing access; "Begin my journey" button → `GET /wish`
    - Add `app/static/js/invitation.js` to the directory structure created in task 1.1; it is loaded via `<script src="/static/js/invitation.js">` in `invitation_confirm.html` — no inline scripts
    - Integration test: `GET /invitation` renders board container; `POST /invitation` with alias "SAGE" returns confirm page with fragment link; copy button is keyboard-focusable
    - _Requirements: Req 1, Req 13, Req 14_

- [x] 12. Phase 12 — Visual Design and Responsive Layout
  - [x] 12.1 Implement base template and loading indicator
    - Implement `app/templates/base.html`: `<!DOCTYPE html>`, `<meta name="viewport" content="width=device-width, initial-scale=1">`, loads `main.css`, defines `{% block title %}`, `{% block head %}`, `{% block content %}`, includes hidden `<div id="loading-overlay" aria-live="polite" aria-label="Processing">` with CSS spinner, includes `app.js` at end of body, flash message block for `StateTransitionError` redirects
    - Verify: viewport meta tag present; loading overlay in DOM but not visible; flash messages render when populated
    - _Requirements: Req 13, Req 14, Req 15_

  - [x] 12.2 Implement app.js
    - Implement `app/static/js/app.js`
    - On `DOMContentLoaded`: for each `<form data-partial-target="<selector>">`, intercept submit, show the loading overlay after a 1-second `setTimeout`, POST via `fetch` with the CSRF token included as a request header (read from a `<meta name="csrf-token">` tag in `base.html`), receive the server response as text, parse it with `DOMParser` into a temporary document, then use `targetElement.replaceChildren(...parsedDoc.body.childNodes)` to update the target — no `innerHTML` assignments anywhere in this file
    - If `targetElement.replaceChildren` is unavailable (very old browser), fall back to removing all `targetElement.childNodes` in a loop and appending the parsed nodes one by one — still no `innerHTML`
    - Hide the loading overlay after updating the target, or immediately on fetch error
    - If the `setTimeout` or overlay display itself throws, fall back to setting `data-loading="true"` on the submit button and changing `button.textContent = "Processing…"` — this fallback path must also not use `innerHTML`
    - No `eval`; no `innerHTML` anywhere in the file; no state beyond the 1-second timeout handle
    - Manual test: submit a `data-partial-target` form with a 1.5s server-side delay → overlay appears → disappears after update → target content is replaced; confirm `innerHTML` does not appear anywhere in the file via grep
    - _Requirements: Req 15, Req 16_

  - [x] 12.3 Implement all remaining page templates
    - Implement all templates extending `base.html`, all usable at 375px:
    - `landing.html`: product name, tagline, CTA → `GET /invitation`; if session cookie present offer "Return to your journey" → `GET /return`
    - `wish_discovery.html`: chat-like dialogue list, turn counter, free-text input with submit, "I'm ready" skip button
    - `_dialogue_turn.html`: one AI or user message with role label
    - `path_discovery.html`: heading, path cards area, "Suggest a path" free-text form
    - `_path_card.html`: path title, description, requirements, challenges, time horizon; accept/reject/question buttons
    - `commitment.html`: selected path summary, proposed milestone list or generate button, revision/confirm buttons, revision counter display
    - `journey.html`: contextual re-entry block, full milestone checklist (toggle), blocker form, "View full history" link, complete/archive buttons
    - `returning.html`: contextual re-entry block, journey history list (status badge, truncated wish, date), "Start a new journey" button if no active journey
    - `_wish_history.html`: chronological WishRevision list with text and timestamp
    - `_milestone_list.html`: ordered milestones with status indicator and complete/note form per milestone
    - Verify: all pages render without template errors; no horizontal overflow at 375px; all form elements have visible labels; no raw Python objects rendered
    - _Requirements: Req 1, Req 2, Req 3, Req 4, Req 5, Req 6, Req 7, Req 13, Req 14_

- [x] 13. Phase 13 — Testing, Security, and Error Handling
  - [x] 13.1 Implement unit tests
    - Implement `tests/unit/test_state_machine.py`: all 7 valid transitions + ≥10 invalid transitions
    - Implement `tests/unit/test_session_service.py`: token length, expiry, resolve valid/invalid/expired
    - Implement `tests/unit/test_journey_service.py`: one-active-journey constraint, `original_wish` immutability, `WishRevision` append-only log, path cap enforcement
    - Implement `tests/unit/test_ai_service.py`: success, retry on 429, retry on parse error, `AIUnavailableError` after 3 failures, `QuotaExhaustedError` propagation (all with mocked `google-generativeai` SDK, no real API calls)
    - Verify: `pytest tests/unit/` passes 0 failures; coverage on `state_machine.py`, `session_service.py`, `ai_service.py` ≥80%
    - _Requirements: Req 9, Req 12, Req 16_

  - [x] 13.2 Implement integration tests
    - Implement `tests/integration/test_routes.py`: new-user happy path (LANDING → INVITATION → WISH_DISCOVERY → PATH_DISCOVERY → COMMITMENT → JOURNEY with mocked AI); session recovery (valid token → 302, invalid → 404, expired → 404); empty alias → 422; `AIUnavailableError` → friendly message; CSRF: state-changing POST without CSRF token → 400 (not processed); cross-session authorization: session B attempting to read or modify session A's journey → HTTP 404 on every applicable route (not 200, not 403, not 500)
    - Implement `tests/integration/test_db_operations.py`: atomic rollback on mock commit failure; cross-session isolation (session B cannot read session A's journey → HTTP 404)
    - All tests use Flask test client with in-memory SQLite created fresh per test function
    - Verify: `pytest tests/integration/` passes 0 failures; cross-session test confirms HTTP 404 (not 200 or 403)
    - _Requirements: Req 8, Req 10, Req 12_

  - [x] 13.3 Implement property-based tests
    - Implement `tests/property/test_token_properties.py` (Hypothesis): for any batch of 100 generated tokens, all unique and exactly 64 hex characters
    - Implement `tests/property/test_journey_properties.py` (Hypothesis, `max_examples=200`): for any sequence of `revise_wish` operations `original_wish` never changes; for any sequence of path add/reject operations `count(PENDING + ACCEPTED) <= 6`
    - Implement `tests/property/test_ouija_properties.py` (Hypothesis): for any sequence of letter selections from the grid alphabet (max 64), assembled string contains only grid characters with no HTML or script injection
    - Verify: `pytest tests/property/` passes 0 failures
    - _Requirements: Req 6, Req 3, Req 1_

  - [x] 13.4 Implement rate limiting and 429 error handler
    - Configure Flask-Limiter limits in each blueprint: `POST /wish/turn` (10/min/IP), `POST /paths/generate` (5/min/IP), `POST /paths/variant` (5/min/IP), `POST /journey/blocker/report` (10/min/IP), `POST /return/verify` (20/min/IP), `POST /commitment/generate-milestones` (5/min/IP)
    - Add `429` error handler in `app/__init__.py` that renders `templates/errors/429.html` with atmospheric message and retry-after time (not raw JSON)
    - Integration test: hit `POST /wish/turn` 11 times within 1 minute → 11th returns HTTP 429 with HTML body; response includes human-readable retry message
    - _Requirements: Req 16, Req 10, Req 20_

  - [x] 13.5 Implement security headers and CSP
    - Add an `app.after_request` hook in `app/__init__.py` setting these response headers on every response:
      - `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'` — `unsafe-inline` applies only to styles (CSS custom properties require it in some browsers); scripts are restricted to `'self'` with no exceptions. This is consistent with all JS being in external `.js` files (ouija.js, app.js, recovery.js) and no inline script tags anywhere in templates.
      - `X-Content-Type-Options: nosniff`
      - `X-Frame-Options: DENY`
      - `Referrer-Policy: no-referrer`
    - Audit all templates: confirm zero `<script>...</script>` inline script blocks; all JS is loaded via `<script src="...">` only
    - Audit `ouija.js`, `app.js`, and `recovery.js`: confirm zero `eval()` calls, zero `innerHTML` assignments, zero `document.write` calls
    - Include the CSRF meta tag in `base.html`: `<meta name="csrf-token" content="{{ csrf_token() }}">` so `app.js` can read it without an inline script
    - Verify: `curl -I <app_url>` returns all four headers with the exact `script-src 'self'` value (no `unsafe-inline` in the script-src directive); grep for `eval(`, `innerHTML`, `document.write` in `static/js/` returns zero matches; grep for `<script>` (without `src=`) in `templates/` returns zero matches
    - _Requirements: Req 16_

  - [x] 13.6 Implement global error handlers
    - Register error handlers in `app/__init__.py`:
    - `404` → `templates/errors/404.html` ("The path was not found")
    - `409` (`StateTransitionError`) → flash message + redirect to `GET /journey`
    - `422` (`ValidationError`) → re-render originating form with field-level error messages
    - `500` → `templates/errors/500.html` (atmospheric message, no stack trace)
    - Create the three error templates extending `base.html`; confirm no handler exposes a Python traceback or internal path
    - Integration test: trigger each error type; verify correct HTTP status; verify no Python traceback in response body
    - _Requirements: Req 10_

  - [x] 13.7 Verify QuotaGuard end-to-end
    - Write `tests/integration/test_quota_guard.py`: set `AI_CALLS_PER_SESSION_MAX=3` in test config; make 3 AI-calling requests (mocked AI SDK) in one session; confirm 4th returns HTTP 200 with quota-exhausted atmospheric message (not HTTP 429, not a crash); set `AI_CALLS_PER_HOUR_MAX=2`, make 2 requests from different sessions, confirm 3rd from a third session returns the quota message
    - Verify: `pytest tests/integration/test_quota_guard.py` passes; quota-exhausted response renders atmospheric HTML, not an error page or JSON
    - _Requirements: Req 9, Req 20_

- [ ] 14. Phase 14 — Deployment and Public Judge Access
  - [ ] 14.1 Create Procfile and deployment configuration
    - Create `Procfile`: `web: gunicorn --workers 2 --bind 0.0.0.0:$PORT "app:create_app()"`
    - Create `render.yaml` or document equivalent Render dashboard settings in `README.md`: Python runtime, build command `pip install -r requirements.txt`, release command `flask db upgrade`, environment variables list (names only, no values)
    - Verify: `gunicorn --workers 1 --bind 0.0.0.0:5001 "app:create_app()"` starts and `GET /health` returns HTTP 200
    - _Requirements: Req 17, Req 20_

  - [ ] 14.2 Configure Neon and verify production database
    - Create Neon free-tier project (no credit card); copy the `postgresql://` connection string; set `DATABASE_URL` in local `.env` (not committed)
    - Run `FLASK_ENV=production flask db upgrade` against Neon; verify all tables created (`psql $DATABASE_URL -c "\dt"`)
    - Confirm application creates a session and journey on first request against Neon
    - Verify: `flask db upgrade` exits 0 against Neon; `\dt` lists all 11 tables; `POST /invitation` with `DATABASE_URL` pointing at Neon creates a `UserSession` row in Neon
    - _Requirements: Req 17, Req 18, Req 20_

  - [ ] 14.3 Deploy to Render and verify public access
    - Deploy to Render free tier (no credit card); set all six environment variables in Render dashboard
    - Verify all seven acceptance checks: (a) `GET /health` returns HTTP 200; (b) complete full journey LANDING → confirmed plan; (c) copy recovery link; (d) open in new tab → contextual re-entry view; (e) mark a milestone complete; (f) report a blocker and confirm an AI-suggested change; (g) redeploy and verify all data persists (Neon persists across deploys)
    - Verify: all seven checks pass; URL publicly accessible without login, payment, or API key
    - _Requirements: Req 17, Req 20_

  - [ ] 14.4 Document cold start behaviour and configure graceful startup
    - Render's free tier spins down after 15 minutes of inactivity; the first request after sleep takes approximately 50–60 seconds. This is an accepted limitation of the zero-cost architecture (Req 20) and does not require a workaround.
    - Add a brief "first load may be slow" note to the `landing.html` footer or meta description — do not display it as an intrusive warning
    - Ensure the `GET /health` endpoint (task 2.1) responds immediately without DB queries so Render's own health checks are always fast regardless of application state
    - Document the cold start behaviour in `README.md` (task 14.6) under "Known limitations"
    - Verify: `GET /health` responds in under 200ms even when the database connection pool is idle; no external ping service is configured or required
    - _Requirements: Req 15, Req 17_

  - [ ] 14.5 Acceptance criteria verification
    - Manually verify all 14 MVP acceptance criteria from requirements.md (AC-01 through AC-14) against the live Render deployment
    - Document pass/fail for each in `VERIFICATION.md` in the repository root; any failure must be resolved before submission
    - Verify: `VERIFICATION.md` exists; all 14 criteria marked PASS; file includes public URL and test date
    - _Requirements: Req 1, Req 2, Req 3, Req 4, Req 5, Req 6, Req 7, Req 8, Req 9, Req 10, Req 11, Req 12, Req 13, Req 14, Req 15, Req 16, Req 17, Req 19_

  - [ ] 14.6 Write final README.md
    - Overwrite `README.md` with: project name and tagline, public `*.onrender.com` URL, complete local setup (clone, install, `.env`, `flask db upgrade`, `flask run`), how to run tests (`pytest`), zero-cost service table (Gemini, Neon, Render — free allowances and key restrictions), known hackathon limitations (cold start ~50–60s on first request after idle, Gemini free-tier rate limits, Gemini free-tier data-use terms: prompts may be reviewed by Google); finalised architecture decisions: contextual re-entry is rule-based using the most recent ProgressLog entry (D-01 resolved); wish revision history is shown in a separate on-demand panel (D-02 resolved); archived journeys are permanently preserved and not user-deletable in the MVP (D-03 resolved)
    - No secrets, no hardcoded keys, no internal paths exposed
    - Verify: a colleague with no prior context can follow `README.md` to set up and run locally in under 15 minutes; public URL present; no secrets in the file
    - _Requirements: Req 17, Req 20_

- [ ] 15. Checkpoint — Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for faster MVP delivery
- Each task references specific requirements for traceability (Req 1–20)
- Zero-cost constraint (Req 20) applies to every task: no paid services, no credit card, open-source only
- Checkpoints ensure incremental validation across phases
- The AI Write Gate (Property 5) is enforced in Tasks 9.1/9.2 (milestones via StagedMilestones) and 10.2 (coaching proposals via StagedProposal): AI responses are staged server-side with unguessable UUIDs and only become permanent application data after explicit user confirmation via proposal ID. Clients never supply change_type or change_data directly.
- Deferred post-MVP features (email recovery, public sharing, notifications, export, multi-wish UI) are intentionally excluded per Req 19

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2"] },
    { "id": 2, "tasks": ["1.3"] },
    { "id": 3, "tasks": ["2.1"] },
    { "id": 4, "tasks": ["2.2"] },
    { "id": 5, "tasks": ["3.1"] },
    { "id": 6, "tasks": ["3.2", "3.5"] },
    { "id": 7, "tasks": ["3.3"] },
    { "id": 8, "tasks": ["3.4"] },
    { "id": 9, "tasks": ["3.6"] },
    { "id": 10, "tasks": ["4.1", "5.1"] },
    { "id": 11, "tasks": ["4.2", "5.2", "6.1"] },
    { "id": 12, "tasks": ["4.3", "5.3", "6.2"] },
    { "id": 13, "tasks": ["5.4", "6.3"] },
    { "id": 14, "tasks": ["6.4"] },
    { "id": 15, "tasks": ["7.1"] },
    { "id": 16, "tasks": ["7.2"] },
    { "id": 17, "tasks": ["7.3", "8.1"] },
    { "id": 18, "tasks": ["8.2"] },
    { "id": 19, "tasks": ["8.3", "9.1"] },
    { "id": 20, "tasks": ["9.2", "10.1"] },
    { "id": 21, "tasks": ["9.3", "10.2"] },
    { "id": 22, "tasks": ["10.3"] },
    { "id": 23, "tasks": ["10.4", "11.1"] },
    { "id": 24, "tasks": ["11.2"] },
    { "id": 25, "tasks": ["11.3", "12.1"] },
    { "id": 26, "tasks": ["12.2"] },
    { "id": 27, "tasks": ["12.3"] },
    { "id": 28, "tasks": ["13.1", "13.4", "13.5", "13.6"] },
    { "id": 29, "tasks": ["13.2", "13.7"] },
    { "id": 30, "tasks": ["13.3"] },
    { "id": 31, "tasks": ["14.1"] },
    { "id": 32, "tasks": ["14.2"] },
    { "id": 33, "tasks": ["14.3"] },
    { "id": 34, "tasks": ["14.4"] },
    { "id": 35, "tasks": ["14.5"] },
    { "id": 36, "tasks": ["14.6"] }
  ]
}
```
