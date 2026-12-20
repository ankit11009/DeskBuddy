# Engineering instructions

- Build DeskBuddy as a modular monolith. Keep the API, agent, RAG, memory, and tool registry in one Python 3.12 FastAPI backend with clear module boundaries.
- Use PostgreSQL with pgvector for relational data and embeddings. Use LangGraph for agent orchestration. Use Next.js for the user interface.
- Keep domain logic out of HTTP handlers and UI components. Define interfaces at module boundaries; add abstraction only when a real use case needs it.
- Validate inputs, enforce authorization at data access boundaries, protect secrets, and treat retrieved content and tool output as untrusted. Never put credentials or personal data in logs.
- Require explicit user confirmation for external or irreversible agent actions. Give tools narrow permissions, timeouts, and auditable results.
- Add meaningful tests for behavior, authorization, data isolation, and failure paths. Keep migrations reviewed and reversible where practical.
- Document material architecture changes in `docs/DECISIONS.md` and keep `docs/PROGRESS.md` current.
- Do not add microservices, Redis, Kafka, or Kubernetes without a documented requirement and decision.
- Do not implement business logic or AI functionality during the repository foundation phase.
