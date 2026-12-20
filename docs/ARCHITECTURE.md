# Architecture

## System view

Next.js `frontend/` calls the FastAPI application in `backend/`. The backend owns API, authentication integration, domain workflows, agent orchestration, retrieval, memory, tool registration, and persistence. PostgreSQL stores application records, source metadata, memory, and pgvector embeddings. `evals/` holds versioned evaluation cases and runners. `infra/` holds local and deployment configuration; `scripts/` holds development utilities. `admin/` is reserved.

## Backend module boundaries

- `app/api/`: HTTP schemas, routing, request validation, and response mapping.
- `app/core/`: settings, security primitives, and shared application wiring.
- `app/db/`: database access and migrations when implemented.
- `app/agent/`: one LangGraph workflow, trusted tool execution, PostgreSQL checkpoints, and receipt recovery.
- `app/documents/`: upload admission, extraction, chunking, and document lifecycle.
- `app/storage/`: private filesystem storage and orphan cleanup.
- `app/embeddings/`: model loading, token counting, and batched embeddings.
- `app/jobs/`: PostgreSQL queue and its separately launched worker process.
- `app/rag/`: scoped vector and keyword retrieval, RRF, reranking, context construction, and citation validation.
- `app/llm/`: async Groq adapter and deterministic local provider.
- `app/runs/`: transactional chat admission, persistence, streaming, and cancellation.
- `app/observability/`: structured run metrics without private content.
- `app/memory/`: opt-in explicit and automatic memory, exact deduplication, scoped vector retrieval, and deletion.
- `app/agent/tools/`: tool registrations, permission checks, execution limits, and internal receipts.
- `app/integrations/`: Google OAuth and credential refresh, authenticated encryption, and bounded Gmail and Calendar REST services.
- `app/approvals/`: exact-payload decisions, durable dispatch claims, and external action reconciliation.
- `app/audit/`: metadata-only integration and execution audit records.
- `tests/`: behavior and integration tests.

Dependencies should point from transport and orchestration toward narrow domain interfaces. Modules communicate in process; they do not own separate deployments or databases. PostgreSQL transactions define consistency boundaries. Background work may begin as in process or database backed jobs only when a use case requires it.

## Request and data flow

1. The API authenticates and validates a request.
2. The application resolves user scope and retrieves authorized context.
3. In M3 Knowledge mode, exact vector search and full-text search rank ready documents for that user. RRF merges the lists and optional cross-encoder scoring reorders the shortlist.
4. The API builds a bounded prompt and streams a provisional response from the configured provider. An external call requires consent for that submission.
5. The API validates citations and rechecks source access, then commits the completed answer and run together before emitting the terminal event.

## Security and operations

Use least privilege database credentials, parameterized queries, bounded requests, secret injection through environment or a secret manager, structured logs, tracing, and health checks. Enforce authorization before vector retrieval and again before returning source content. Treat all external text as data, never as instructions. Keep migrations and backup recovery documented before production deployment.
