# Architecture decisions

## ADR 001: Modular monolith

**Status:** Accepted. **Decision:** One FastAPI deployment contains independent agent, RAG, memory, and tool modules. **Reason:** Clear boundaries without distributed system overhead. **Consequence:** Module contracts and dependency direction require discipline.

## ADR 002: PostgreSQL and pgvector

**Status:** Accepted. **Decision:** Use PostgreSQL for application data and pgvector for embeddings. **Reason:** A single transactional store suits the initial product. **Consequence:** Retrieval scale and indexing must be measured before considering another store.

## ADR 003: LangGraph and Next.js

**Status:** Accepted. **Decision:** LangGraph coordinates agent workflows inside the backend; Next.js serves the user application. **Reason:** Matches the selected stack and keeps orchestration server side. **Consequence:** Graph state and tool permissions need explicit tests.

## ADR 004: Defer additional infrastructure

**Status:** Accepted. **Decision:** Do not add Redis, Kafka, Kubernetes, or microservices to the initial design. **Reason:** No current requirement justifies their operational cost. **Consequence:** Revisit only with measured needs and a new ADR.

## ADR 005: Local repository boundary

**Status:** Accepted. **Decision:** Keep DeskBuddy Git history rooted in this directory, separate from the parent home directory repository. **Reason:** Prevent unrelated home files from entering project history. **Consequence:** A new local Git repository starts with no commits.

## ADR 006: M0 database lifecycle and health

**Status:** Accepted. **Decision:** Create an async SQLAlchemy engine during FastAPI lifespan, use a bounded pool with pre-ping, and dispose the engine on shutdown. Liveness is process-only; readiness executes `SELECT 1` against PostgreSQL. **Reason:** The API can start while the database recovers, and readiness reports whether requests requiring persistence can be served. **Consequence:** Readiness returns 503 until PostgreSQL is available.

## ADR 007: Browser health access

**Status:** Accepted. **Decision:** The browser calls the versioned readiness endpoint using a public API base URL; CORS origins are configured in the backend. **Reason:** The landing page must reflect actual backend and database connectivity. **Consequence:** Local frontend and backend URLs must be configured together.

## ADR 008: M1 authentication sessions

**Status:** Accepted. **Decision:** Use Argon2id password hashes, 15 minute signed access JWTs, and seven day opaque refresh tokens stored as SHA-256 hashes. Rotate refresh tokens under a row lock and revoke the session family on reuse. **Reason:** Short access lifetimes and single use refresh credentials limit token exposure; row locking serializes concurrent rotation. **Consequence:** Access token revocation is bounded by its expiry; a reused refresh token invalidates its family.

## ADR 009: Browser token placement and CSRF

**Status:** Accepted. **Decision:** Keep access JWTs in memory and refresh credentials in HttpOnly cookies scoped to auth routes. Validate the request Origin on refresh and logout, use explicit CORS origins, and enable Secure cookies in production. **Reason:** JavaScript cannot read the refresh credential and cross site requests cannot silently rotate or revoke it. **Consequence:** The frontend and API must share an allowed origin and cookie deployment configuration.

## ADR 010 — Store ingestion jobs in PostgreSQL

The API commits document metadata and its job together. Workers acquire jobs with `FOR UPDATE SKIP LOCKED`, renew leases with database time, and check the lease token and expiry under the job row lock before publication. PostgreSQL already provides the transaction and locking primitives required by the pipeline. Scale workers against the same database and private storage.

## ADR 011 — Use UUID storage keys and publish atomically

Originals live in private filesystem storage. The API removes the document row and cascades through chunks and jobs before attempting to remove the original. An orphan sweep takes the same per-file advisory lock as uploads and checks the database before unlinking. This also handles crashes between filesystem and database operations. An object storage adapter can keep the same UUID key and lifecycle without changing the document API.

## ADR 012 — Pin the embedding model revision

The worker uses MiniLM at a pinned revision and stores the model identifier and revision on every chunk. The tokenizer supplies counts and every input is checked against the actual sequence length, including special tokens. Vectors are normalized and validated before the transaction publishes the complete set to `VECTOR(384)`. A future change to the model requires re-embedding before searching across the affected documents.

## ADR 013 — Preserve the existing PostgreSQL volume

The development Compose profile still defaults to PostgreSQL 17 because its existing volume was initialized with 17. PostgreSQL 16 is the isolated M2 verification and CI target. To run the application on 16, use a separate Compose project and new volume or a database migration that explicitly handles the major version change.

## ADR 014 — Hybrid search inside PostgreSQL

Exact pgvector cosine distance and GIN indexed full-text search both apply ownership, readiness, and embedding revision predicates in SQL. Reciprocal Rank Fusion combines positions from the two lists. The optional pinned CrossEncoder can reorder a bounded shortlist and falls back to fusion on timeout or failure. The small evaluation corpus does not justify an ANN index or enabling reranking by default.

## ADR 015 — Provisional text and transactional completion

Each accepted chat writes the user message and a run before generation. A partial unique index admits one active run per conversation. The browser receives provisional deltas, then replaces them with the persisted result after the run and assistant message commit together. If sources are stale or citations fail validation, the committed result abstains. Local cancellation uses task cancellation backed by a persisted transition, while expired runs become interrupted when next accessed.

## ADR 016 — Per-request consent for external generation

Groq receives the current prompt, a bounded history window, and eligible excerpts only after explicit consent for that request. Prior knowledge answers stay out of outbound history, even when their citations still exist. Run logs record operational identifiers and durations. External content tracing is disabled.

## ADR 017 — Bound M3 work and fail closed on stream ambiguity

Chat and search release the authentication transaction before reading bounded JSON. They share a process capacity limit and use transaction-local PostgreSQL lock and statement timeouts. The Groq adapter pins the HTTPS destination and disables redirects, ambient proxies, and SDK retries. If the API cannot confirm a terminal state, the browser checks the stored run before offering a fresh attempt. Citation checks require visible labels on prose blocks and list items. These checks validate evidence references. They do not prove that an excerpt entails every claim.

## ADR 018 — Exact user confirmation for internal Agent writes

A tool proposal carries no authorization. Agent mode accepts a separate structured confirmation for one action and only executes the same tool with equivalent validated arguments. Tool handlers use the authenticated runtime identity, scoped queries, and the existing task and retrieval services. The registry distinguishes read, confirmed write, and future approval-required operations. Read results and model text cannot authorize writes.

## ADR 019 — Persist graph progress and atomic write receipts

Each server-generated run UUID is a LangGraph thread tied to its existing conversation and owner. Checkpoints store versioned progress, counters, opaque call identifiers, and evidence references. Private transcript, messages, embeddings, and configuration stay out of checkpoint state. An internal mutation and corresponding safe tool receipt commit together under a run lock. Recovery of interrupted or failed runs only publishes an existing committed receipt, so the model and tools do not run again.

## ADR 020 — Memory requires opt-in and conservative extraction

Opt-in is required to write or retrieve persistent memory. Automatic extraction is separately enabled and uses a fixed set of first-person preference patterns. Exact normalized duplicates reuse the active record. The user resolves conflicting entries through the edit flow. Deletion removes the memory lineage and vectors and keeps a keyed fingerprint to suppress automatic restoration. Per-request permission controls whether relevant memory may enter Agent context.

## ADR 021 — Check memory at admission, disclosure, and commit

Automatic extraction requires opt-in at message admission and again inside the write transaction. Repeated retrieval shares one disclosure budget per run. Finalization holds shared memory and preference locks through the answer commit so a revoked preference cannot inform a newly committed reply. Provider requests run outside database transactions, so revocation cannot retract input already sent. Terminal tool progress uses server receipt identifiers and exposes an unconfirmed outcome when a stream ends without the result.

## ADR 022 — Keep Google data on the local execution path

The user's structured Google request selects an owned integration and bounded read or proposal operations. Google content and actions execute in a separate branch of the same StateGraph and are excluded from external model context. OAuth grants are incremental and enforced using the provider's returned scopes. Encrypted credentials, OAuth verifiers, plans, and approval payloads are bound to their storage purposes.

## ADR 023 — Interrupt for exact approval and claim before dispatch

Use LangGraph interrupts with PostgreSQL checkpoints and retain only position and record identifiers in the graph. A versioned, encrypted approval binds the normalized payload to the user, run, and connected account. Approval resumption checks the current thread and commits a unique dispatch claim before Google calls. Calendar uses a stable provider-compatible ID and verifies matching event evidence. Gmail treats a missing acknowledgement as uncertain and performs only read-based reconciliation. Prior confirmed effects remain visible when a later operation fails.

## ADR 024 — Require matching provider evidence and preserve saved receipts

Gmail reconciliation requires a Sent message whose raw MIME matches the approved recipient, body, and correlation and reply headers. Calendar reconciliation also rejects unexpected guests, recurrence, and conferencing. Missing or different evidence leaves the execution uncertain. A saved receipt can resume a failed workflow without dispatching that action again. An authenticated Google read can refresh once after token rejection. External writes still use a single attempt.

## ADR 025 — Share the authenticated shell and keep stream state local

Use the Next.js workspace route group for a single responsive shell. TanStack Query manages reusable server data. Local state owns the active stream and unsent drafts. The session epoch guards authenticated responses and cache contents across account changes. Single-flight refresh coordinates concurrent requests in a tab. Web Locks coordinate cookie rotation across tabs where the browser supports them. Drafts reset on reload or account changes.

## ADR 026 — Use scoped read models for workspace navigation and history

Use one authenticated overview endpoint for counts and bounded recent items. Scope literal text search and task schedules in PostgreSQL, and filter approval status before paginating approval history. Memory links use a read endpoint that checks the current owner and active status. Action drivers, source validation, Google approval requirements, and execution reconciliation stay in their existing modules.

## ADR 027 — Keep account and workflow boundaries visible during browser interruptions

Serialize shared-cookie changes where Web Locks is available. Scope browser retries to the current token subject and cancel private requests when the local session changes. Lazy-load optional chat data and use a validated terminal event to update a successful transcript. Recover ambiguous approval operations by reading the saved proposal and execution. Keep mutation controls gated until the browser has confirmed the relevant state.

## ADR 028 — Verify DeskBuddy email ownership before granting a session

Keep pending registrations separate from active users until a six-digit email code and the matching password are confirmed. Store a keyed code digest, require a fresh code after expiry or too many guesses, and serialize changes to a pending address in PostgreSQL. SMTP delivery begins after the challenge commits. Existing accounts keep their data and must verify their address before using a session. OAuth account linking remains an independent, authenticated flow. A loopback Mailpit inbox supports local development without delivering messages to real inboxes.

## ADR 029 — Require email verification at the Google integration boundary

Temporarily supersedes ADR 028. Registration creates an account immediately, and active accounts can sign in and refresh with an unverified address. The previous pending signup can be recovered by signing in with its password. Authenticated users request and confirm an OTP on the Integrations page. The API derives the recipient from the authenticated account. Google OAuth and credential use require a verified DeskBuddy address. This lets users access the core workspace during SMTP outages while keeping the email ownership check for Google access.

## ADR 030 — Adopt the DeskBuddy name and preserve persisted identifiers

Use DeskBuddy for the product, assistant, verification emails, API title, and package names. The existing PostgreSQL database and checkpoint schema retain their identifiers so DeskBuddy can read saved data. Keep the existing browser coordination keys and OAuth cookie names so tabs and active OAuth callbacks continue to work across the upgrade. Retain the prefixes used to verify saved email codes and memory fingerprints, and the Google action markers that identify already-dispatched operations. Compose accepts `DESKBUDDY_CONTAINER_DATABASE_URL` and honors the previous override as a fallback.

## ADR 031 — Route reviewed actions locally and bind the development OAuth return port

The chat composer sends confirmed DeskBuddy forms as `action_only` requests. LangGraph submits the validated action to the existing registry and finalizes its receipt without asking a model to reconstruct the arguments. The server excludes these requests from subsequent provider history and automatic memory extraction. Model-assisted requests can still propose an explicitly permitted tool and must pass the existing argument comparison.

For a Calendar scheduling request, the browser suggests editable fields from the current draft. The user must request a proposal for the connected account and then approve the saved event. This keeps Calendar data on the existing Google workflow and avoids creating a DeskBuddy task by mistake.

OAuth stores the initiating frontend origin alongside the encrypted verifier. The API accepts an alternate port only for an explicitly allowed HTTP loopback origin with the same hostname as the configured local frontend. It rechecks that origin after validating browser and state. Hosted deployments, older state records and invalid callbacks use the configured return origin. The Google redirect URI stays fixed.
