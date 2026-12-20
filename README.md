# DeskBuddy

DeskBuddy is an agentic personal knowledge and productivity assistant. The planned stack is Python 3.12, FastAPI, PostgreSQL with pgvector, LangGraph, and Next.js.

## Repository layout

| Path | Purpose |
| --- | --- |
| `backend/` | FastAPI modular monolith; agent, RAG, memory, and tool registry live here |
| `frontend/` | Next.js user application |
| `admin/` | Reserved for a later phase |
| `evals/` | Evaluation datasets and runners |
| `docs/` | Specification, architecture, decisions, plan, and progress |
| `infra/` | Local and deployment configuration |
| `scripts/` | Development utilities |

Read [the specification](docs/SPEC.md), [architecture](docs/ARCHITECTURE.md), and [milestone plan](docs/PLAN.md) before implementation. Engineering rules are in [AGENTS.md](AGENTS.md).

## Local development

Prerequisites: Docker with Compose, `uv`, Node.js 22, and `pnpm` 10. The backend uses Python 3.12, which `uv` can install.

1. Start PostgreSQL with pgvector: `docker compose -f infra/compose.yaml up -d`.
2. In `backend/`, copy `.env.example` to `.env`, run `uv sync --locked` to install development and embedding dependencies, then `uv run alembic upgrade head`.
   Replace `JWT_SECRET` with a random secret of at least 32 characters before starting the API. For example, run `uv run python -c 'import secrets; print(secrets.token_urlsafe(48))'` and copy the result into `.env`.
3. In `backend/`, start the API with `uv run uvicorn app.main:app --reload`. The API is at `http://localhost:8000`; liveness and readiness are at `/api/v1/health/live` and `/api/v1/health/ready`.
   Start `uv run --locked python -m app.jobs.worker` in another terminal in `backend/` to process uploads. After repairing a model installation, select **Retry** on the failed document in Knowledge Base.
4. In `frontend/`, copy `.env.example` to `.env.local`, run `pnpm install`, then `pnpm dev`. Visit `http://localhost:3000`.

The example database credentials are for local development only. Set `DATABASE_URL` and `CORS_ORIGINS` for other environments. `NEXT_PUBLIC_API_BASE_URL` is embedded into the browser bundle at build time and must point to a reachable API URL.

## Checks

In `backend/`, run `uv sync --locked` first. Then run `uv run --no-sync ruff check .`, `uv run --no-sync mypy app`, and `uv run --no-sync pytest`.
In `frontend/`: `pnpm lint`, `pnpm typecheck`, `pnpm test`, and `pnpm build`.
CI runs these checks on push and pull requests with a dedicated PostgreSQL 16 database.

M1 adds authentication, user profiles, conversations, and personal tasks. The browser keeps access tokens in memory and uses an HttpOnly refresh cookie. Set `COOKIE_SECURE=true` on HTTPS deployments and set `CORS_ORIGINS` to the browser origin.

M2 adds the Knowledge Base and its document worker. See the [M2 runbook](docs/M2.md) for worker startup, Docker Compose, test database setup, and a manual upload walkthrough. Milestone status is tracked in [PROGRESS.md](docs/PROGRESS.md).

M3 adds streamed chat and source-grounded answers. See the [M3 runbook](docs/M3.md) for provider setup, consent, evaluation, and local verification steps.

M4 adds Agent mode, trusted internal tools, PostgreSQL checkpoints, and optional persistent memory. Run checkpoint setup after the application migrations before using Agent mode. See the [M4 runbook](docs/M4.md).

M5 adds Google account connection, local Gmail and Calendar operations, and persistent approval for external writes. Google access and writes are opt-in server features. See the [M5 setup and verification guide](docs/M5.md).

M6 provides the authenticated product workspace, including the overview, AI Workspace, Knowledge Base, My Tasks, Memory, Integrations, Approvals, and Settings. See the [M6 frontend and testing guide](docs/M6.md) for routes, manual verification, and how to run Playwright against an isolated synthetic environment.


## Send verification codes with Resend

The API sends codes only when a signed-in user clicks **Integrations → Send code**. Registration alone sends no email. The recipient is the signed-in DeskBuddy email. Connecting Google is a later step.

### Private demo without a sending domain

Edit the existing entries in `backend/.env` or the API host's secret settings. Use a real sending key in place of the placeholder and keep it out of Git and frontend settings.

```dotenv
EMAIL_PROVIDER=resend
RESEND_API_KEY=replace_with_your_sending_key
EMAIL_FROM=onboarding@resend.dev
```

Use the **exact email address associated with the Resend account** as the DeskBuddy login. [Resend limits its test sender to that recipient](https://resend.com/docs/knowledge-base/403-error-resend-dev-domain). Never forward other users' codes to a test account. To open access to other users, [verify your sending domain](https://resend.com/domains) and change `EMAIL_FROM` to an address on it.

Restart the backend from `backend/` with `uv run --locked uvicorn app.main:app --reload`. For the optional local container setup, run `docker compose -f infra/compose.yaml --profile ingestion up -d --build --force-recreate api` from the repository root instead. Rebuild/restart the frontend for UI changes. Refresh Integrations and click **Send code**.

- **Email delivery is off** means the running server lacks a configured sender. Check environment overrides and the selected provider. The HTTPS provider requires both API fields and never falls back to SMTP or Mailpit.
- **Provider refused** means Resend returned 401 or 403. Check [API logs](https://resend.com/logs), the key permissions, sender and recipient without sharing codes or credentials.
- **Check your email** means the provider accepted the request. Check [delivery status](https://resend.com/emails) and spam. The latest code is valid for ten minutes. Failed sends may count toward the one-minute cooldown and five requests per hour.

### Existing SMTP configurations

`EMAIL_PROVIDER=smtp` is the default for existing installations. For [Resend SMTP](https://resend.com/docs/send-with-smtp), use `SMTP_HOST=smtp.resend.com`, `SMTP_PORT=465`, `SMTP_SECURITY=ssl`, `SMTP_USERNAME=resend`, `SMTP_PASSWORD` with the sending key and `SMTP_FROM_EMAIL` with your verified sender. The HTTPS API uses a separate key setting and sends to a fixed Resend endpoint. Configure only the selected transport's credentials.

## Verify a local email address

Sign up and sign in with your password. To connect Gmail or Google Calendar, go to **Integrations → Verify your email** and request a six-digit code. For a host-run API, start the optional local inbox.

```sh
docker compose -f infra/compose.yaml --profile local-mail up -d mailpit
```

In `backend/.env`, set the following values, apply migrations, and restart the API.

```dotenv
EMAIL_PROVIDER=smtp
SMTP_HOST=127.0.0.1
SMTP_PORT=1025
SMTP_SECURITY=plain
SMTP_FROM_EMAIL=deskbuddy-no-reply@example.com
SMTP_USERNAME=
SMTP_PASSWORD=
```

Open the [local test inbox](http://localhost:8025) after requesting a code and enter it on the Integrations page. Mailpit keeps messages on your machine. For delivery to real inboxes, configure `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY`, `SMTP_FROM_EMAIL`, `SMTP_USERNAME`, and `SMTP_PASSWORD` for your authenticated relay over STARTTLS or TLS, then restart the API. Google account connections also require the OAuth credentials and callback configuration in the [Google integration setup](docs/M5.md).
