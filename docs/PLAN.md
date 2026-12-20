# Development plan

Milestones are sequential planning checkpoints; scope can be refined through architecture decisions.

| Milestone | Outcome | Exit evidence |
| --- | --- | --- |
| M0 | Runnable local skeleton | FastAPI and Next.js boot, PostgreSQL with pgvector configured, CI and baseline tests pass |
| M1 | Identity and data model | Authentication, user isolation, migrations, and authorization tests |
| M2 | Document ingestion and embeddings | Authorized uploads, durable processing, and validated vectors with source provenance |
| M3 | Grounded assistant | Scoped retrieval, cited answers, uncertainty handling, and quality evaluations |
| M4 | Single agent and persistent memory | LangGraph checkpoints, bounded internal tools, receipts, memory controls, and isolation tests |
| M5 | External tools and approvals | Confirmation gates and safety tests for external actions |
| M6 | Product workflows | End to end UI flows, observability, accessibility, and reliability checks |
| M7 | Production readiness | Security review, backup and restore exercise, deployment runbook, and acceptance evaluation |

See `PROGRESS.md` for milestone verification status.
