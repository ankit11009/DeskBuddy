import asyncio
import hashlib
import hmac
import json
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from time import perf_counter
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Select, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.tools.google import GOOGLE_TOOLS
from app.approvals.models import ActionExecution, Approval, GoogleWorkflow
from app.audit.service import record
from app.db.models import User, UserPreference
from app.integrations.calendar.service import Calendar, resolve_relative
from app.integrations.gmail.service import Gmail
from app.integrations.google.client import GoogleFailure
from app.integrations.google.credentials import Access, Credentials, check, owned
from app.integrations.google.scopes import Capability
from app.integrations.schemas import Action, EmailAction, GoogleRead, GoogleRequest
from app.rag.errors import ChatError
from app.rag.repository import bound_sql
from app.runs.models import ACTIVE, ChatRun


def waiting(run: ChatRun, now: datetime) -> bool:
    return run.status in ("approval_wait", "interrupted") or (
        run.status in ACTIVE and run.deadline_at <= now
    )


def expire_approved(db: AsyncSession, run: ChatRun, approval: Approval, now: datetime) -> bool:
    if approval.status != "approved" or approval.expires_at > now:
        return False
    approval.status = "expired"
    approval.decided_at = approval.decided_at or now
    record(
        db,
        run.user_id,
        "approval_expired",
        run_id=run.id,
        approval_id=approval.id,
        request_id=run.request_id,
    )
    return True


def digest(payload: dict[str, Any], row: Approval) -> str:
    envelope = [
        str(row.user_id),
        str(row.run_id),
        str(row.integration_id),
        row.kind,
        row.position,
        row.version,
        row.schema_version,
        row.epoch,
        payload,
    ]
    return hashlib.sha256(
        json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def query(user: UUID, approval: UUID) -> Select[Approval]:
    return select(Approval).where(Approval.user_id == user, Approval.id == approval)


async def find(db: AsyncSession, user: UUID, approval: UUID, *, lock: bool = False) -> Approval:
    select_row = query(user, approval)
    row = await db.scalar(select_row.with_for_update() if lock else select_row)
    if not row:
        raise ChatError("approval_not_found", 404)
    return row


class Workflows:
    def __init__(self, credentials: Credentials) -> None:
        self.tokens = credentials
        self.sessions, self.settings, self.vault = (
            credentials.sessions,
            credentials.settings,
            credentials.vault,
        )
        self.gmail, self.calendar = Gmail(credentials.http), Calendar(credentials.http)

    def open_payload(self, approval: Approval) -> dict[str, Any]:
        if not approval.sealed_payload or approval.schema_version != 1:
            raise ChatError("approval_payload_unavailable", 409)
        payload = self.vault.open(approval.sealed_payload, f"approval:{approval.id}")
        if not hmac.compare_digest(digest(payload, approval), approval.payload_hash):
            raise ChatError("approval_payload_changed", 409)
        return payload

    async def initialize(self, db: AsyncSession, run: ChatRun, request: GoogleRequest) -> None:
        if not self.settings.google_integration_enabled:
            raise ChatError("google_not_configured")
        connection = await owned(db, run.user_id, request.integration_id)
        if request.actions and not self.settings.google_external_writes_enabled:
            raise ChatError("google_writes_disabled", 403)
        check(connection, None, ())
        db.add(
            GoogleWorkflow(
                run_id=run.id,
                user_id=run.user_id,
                integration_id=connection.id,
                epoch=connection.epoch,
                step_count=len(request.actions) or 1,
                sealed_plan=self.vault.seal(request.model_dump(mode="json"), f"plan:{run.id}"),
            )
        )

    async def plan(self, run: ChatRun) -> tuple[GoogleWorkflow, GoogleRequest]:
        async with self.sessions() as db:
            workflow = await db.get(GoogleWorkflow, run.id)
            if not workflow or workflow.user_id != run.user_id or not workflow.sealed_plan:
                raise ChatError("google_workflow_unavailable", 409)
        return workflow, GoogleRequest.model_validate(
            self.vault.open(workflow.sealed_plan, f"plan:{run.id}")
        )

    async def read(
        self, run: ChatRun, workflow: GoogleWorkflow, data: GoogleRead
    ) -> dict[str, Any]:
        async def perform(access: Access) -> dict[str, Any]:
            if data.operation == "search_emails":
                return await self.gmail.search(access, data)
            if data.operation == "read_email":
                return await self.gmail.read(access, data)
            if data.operation == "list_calendar_events":
                return await self.calendar.events(access, data)
            assert data.start is not None and data.end is not None
            busy = await self.calendar.busy(access, data.start, data.end)
            return {"available": not busy, "busy": busy}

        return await self.tokens.read(
            run.user_id,
            workflow.integration_id,
            GOOGLE_TOOLS[data.operation].scopes,
            workflow.epoch,
            perform,
        )

    async def latest(self, db: AsyncSession, run_id: UUID, position: int) -> Approval | None:
        return await db.scalar(
            select(Approval)
            .where(Approval.run_id == run_id, Approval.position == position)
            .order_by(Approval.version.desc())
            .limit(1)
        )

    async def prepare(
        self,
        user: UUID,
        integration: UUID,
        epoch: int,
        action: Action,
    ) -> tuple[str, dict[str, Any]]:
        if not self.settings.google_external_writes_enabled:
            raise ChatError("google_writes_disabled", 403)
        scopes = GOOGLE_TOOLS[action.operation].scopes
        if isinstance(action, EmailAction):
            email = action
            payload = await self.tokens.read(
                user, integration, scopes, epoch, lambda access: self.gmail.prepare(access, email)
            )
            if await self.prior_uncertain(user, integration, payload):
                payload["prior_uncertain_send"] = True
            return "email", payload
        if action.relative:
            async with self.sessions() as db:
                pref = await db.get(UserPreference, user)
            action = resolve_relative(action, pref.timezone if pref else "UTC", datetime.now(UTC))
        return "calendar", await self.tokens.read(
            user, integration, scopes, epoch, lambda access: self.calendar.prepare(access, action)
        )

    async def prior_uncertain(self, user: UUID, integration: UUID, payload: dict[str, Any]) -> bool:
        async with self.sessions() as db:
            await bound_sql(db, self.settings)
            rows = await db.scalars(
                select(Approval)
                .join(
                    ActionExecution,
                    ActionExecution.approval_id == Approval.id,
                )
                .where(
                    Approval.user_id == user,
                    Approval.integration_id == integration,
                    Approval.kind == "email",
                    Approval.sealed_payload.is_not(None),
                    ActionExecution.status.in_(("uncertain", "executing")),
                )
                .order_by(ActionExecution.created_at.desc())
                .limit(30)
            )
            for row in rows:
                previous = self.open_payload(row)
                if all(previous.get(key) == value for key, value in payload.items()):
                    return True
        return False

    async def add(
        self,
        db: AsyncSession,
        run: ChatRun,
        integration: UUID,
        epoch: int,
        position: int,
        version: int,
        kind: str,
        payload: dict[str, Any],
    ) -> Approval:
        row = Approval(
            id=uuid4(),
            run_id=run.id,
            user_id=run.user_id,
            integration_id=integration,
            epoch=epoch,
            position=position,
            version=version,
            schema_version=1,
            kind=kind,
            status="pending",
            expires_at=datetime.now(UTC) + timedelta(seconds=self.settings.approval_ttl_seconds),
        )
        row.sealed_payload = self.vault.seal(payload, f"approval:{row.id}")
        row.payload_hash = digest(payload, row)
        db.add(row)
        record(
            db,
            run.user_id,
            "approval_created",
            request_id=run.request_id,
            run_id=run.id,
            approval_id=row.id,
            integration_id=integration,
        )
        return row

    async def proposal(
        self, run: ChatRun, position: int, workflow: GoogleWorkflow, action: Action
    ) -> Approval:
        async with self.sessions() as db:
            old = await self.latest(db, run.id, position)
            if old:
                return old
        kind, payload = await self.prepare(
            run.user_id, workflow.integration_id, workflow.epoch, action
        )
        async with self.sessions.begin() as db:
            await bound_sql(db, self.settings)
            integration = await owned(db, run.user_id, workflow.integration_id, lock=True)
            check(integration, workflow.epoch, ())
            current = await db.get(ChatRun, run.id, with_for_update=True)
            if not current or current.status != "running":
                raise ChatError("run_interrupted", 409)
            if old := await self.latest(db, run.id, position):
                return old
            return await self.add(
                db, run, workflow.integration_id, workflow.epoch, position, 1, kind, payload
            )

    async def revise(
        self,
        user: UUID,
        approval: UUID,
        version: int,
        action: Action,
        target: UUID | None,
    ) -> Approval:
        async with self.sessions() as db:
            old = await find(db, user, approval)
            if (
                old.version != version
                or old.status != "pending"
                or old.expires_at <= datetime.now(UTC)
            ):
                raise ChatError("approval_stale", 409)
            connection = await owned(db, user, target or old.integration_id)
            integration, epoch = connection.id, connection.epoch
        kind, payload = await self.prepare(user, integration, epoch, action)
        async with self.sessions.begin() as db:
            await bound_sql(db, self.settings)
            connection = await owned(db, user, integration, lock=True)
            check(connection, epoch, ())
            row = await find(db, user, approval, lock=True)
            run = await db.get(ChatRun, row.run_id, with_for_update=True)
            if (
                row.version != version
                or row.status != "pending"
                or row.expires_at <= datetime.now(UTC)
                or not run
                or run.user_id != user
                or not waiting(run, datetime.now(UTC))
            ):
                raise ChatError("approval_stale", 409)
            self.open_payload(row)
            row.status, row.decided_at = "superseded", datetime.now(UTC)
            row.sealed_payload = None
            record(
                db,
                user,
                "approval_superseded",
                run_id=row.run_id,
                approval_id=row.id,
                request_id=run.request_id,
            )
            return await self.add(
                db, run, integration, epoch, row.position, version + 1, kind, payload
            )

    async def decide(self, user: UUID, approval: UUID, version: int, accept: bool) -> Approval:
        async with self.sessions.begin() as db:
            await bound_sql(db, self.settings)
            row = await find(db, user, approval, lock=True)
            run = await db.get(ChatRun, row.run_id)
            if row.version != version or not run or run.user_id != user or run.mode != "google":
                raise ChatError("approval_stale", 409)
            if row.status in ("approved", "rejected"):
                if (row.status == "approved") != accept:
                    raise ChatError("approval_stale", 409)
                return row
            if row.status == "expired" and run.status in ("approval_wait", "interrupted", "failed"):
                return row
            if row.status != "pending" or not waiting(run, datetime.now(UTC)):
                raise ChatError("approval_stale", 409)
            if row.expires_at <= datetime.now(UTC):
                row.status = "expired"
            else:
                self.open_payload(row)
                row.status = "approved" if accept else "rejected"
            row.decided_at = datetime.now(UTC)
            record(
                db,
                user,
                f"approval_{row.status}",
                run_id=row.run_id,
                approval_id=row.id,
                request_id=run.request_id,
            )
            return row

    async def outcome(self, run: ChatRun, approval_id: UUID) -> str:
        # Read and refresh scoped credentials before the durable dispatch claim.
        async with self.sessions() as db:
            row = await find(db, run.user_id, approval_id)
            if row.run_id != run.id or row.status not in (
                "approved",
                "rejected",
                "expired",
                "cancelled",
            ):
                raise ChatError("approval_invalid", 409)
            if row.status != "approved":
                return row.status
            existing = await db.scalar(
                select(ActionExecution).where(ActionExecution.approval_id == row.id)
            )
            payload = self.open_payload(row) if not existing else None
        if existing:
            return await self.existing_status(run, existing)
        if row.expires_at <= datetime.now(UTC):
            return await self.preflight_failed(run, row.id, "approval_expired")
        try:
            operation = "send_email" if row.kind == "email" else "create_calendar_event"
            required = GOOGLE_TOOLS[operation].scopes
            access = await self.tokens.access(
                run.user_id, row.integration_id, required, epoch=row.epoch
            )
        except ChatError as exc:
            return await self.preflight_failed(run, row.id, exc.code)

        async with self.sessions.begin() as db:
            await bound_sql(db, self.settings)
            integration = await owned(db, run.user_id, row.integration_id, lock=True)
            current = await find(db, run.user_id, approval_id, lock=True)
            if existing := await db.scalar(
                select(ActionExecution).where(ActionExecution.approval_id == row.id)
            ):
                return existing.status
            active = await db.get(ChatRun, run.id, with_for_update=True)
            now_wall = datetime.now(UTC)
            if current.status in ("cancelled", "expired", "rejected"):
                return current.status
            if expire_approved(db, run, current, now_wall):
                return "expired"
            if not active or active.status != "running" or active.deadline_at <= now_wall:
                raise ChatError("run_interrupted", 409)
            if (
                not self.settings.google_external_writes_enabled
                or current.status != "approved"
                or not current.sealed_payload
                or self.open_payload(current) != payload
            ):
                raise ChatError("approval_invalid", 409)
            check(integration, current.epoch, required)
            execution = ActionExecution(
                id=uuid4(),
                user_id=run.user_id,
                approval_id=current.id,
                status="executing",
                lease_until=active.deadline_at + timedelta(seconds=5),
            )
            db.add(execution)
            record(
                db,
                run.user_id,
                "action_started",
                run_id=run.id,
                approval_id=row.id,
                execution_id=execution.id,
                integration_id=row.integration_id,
                request_id=run.request_id,
            )
        now = perf_counter()

        async def authorize_dispatch() -> None:
            async with self.sessions() as db:
                await bound_sql(db, self.settings)
                current = await find(db, run.user_id, approval_id)
                active = await db.get(ChatRun, run.id)
                connection = await owned(db, run.user_id, current.integration_id)
                claim = await db.get(ActionExecution, execution.id)
                owner_active = await db.scalar(select(User.is_active).where(User.id == run.user_id))
                now_wall = datetime.now(UTC)
                if current.expires_at <= now_wall:
                    raise ChatError("approval_expired", 409)
                if (
                    not owner_active
                    or not active
                    or active.status != "running"
                    or active.deadline_at <= now_wall
                    or current.status != "approved"
                    or not claim
                    or claim.status != "executing"
                    or claim.lease_until <= now_wall
                ):
                    raise ChatError("run_interrupted", 409)
                check(connection, access.epoch, required)

        try:
            if row.kind == "email":
                await authorize_dispatch()
                provider_id = await self.gmail.send(access, payload, execution.id)
            else:
                provider_id = await self.calendar.create(
                    access, payload, execution.id, authorize_dispatch
                )
        except GoogleFailure as exc:
            status = await self.complete(
                run, execution.id, "uncertain" if exc.uncertain else "failed", exc.code, now
            )
            if exc.remote_status == 401:
                with suppress(ChatError, SQLAlchemyError):
                    await self.tokens.invalidate_access(run.user_id, access)
            return status
        except ChatError as exc:
            status = (
                "cancelled" if exc.code in ("run_interrupted", "approval_expired") else "failed"
            )
            result = await self.complete(run, execution.id, status, exc.code, now)
            return "expired" if exc.code == "approval_expired" and result == "cancelled" else result
        except asyncio.CancelledError:
            # A durable executing record fences all retries. Reconciliation can recover the outcome.
            raise
        except Exception:
            return await self.complete(
                run, execution.id, "uncertain", "google_outcome_unknown", now
            )
        return await self.complete(
            run, execution.id, "succeeded", None, now, provider_id=provider_id
        )

    async def preflight_failed(self, run: ChatRun, approval_id: UUID, code: str) -> str:
        async with self.sessions.begin() as db:
            row = await find(db, run.user_id, approval_id, lock=True)
            if existing := await db.scalar(
                select(ActionExecution).where(ActionExecution.approval_id == row.id)
            ):
                return existing.status
            if row.status in ("cancelled", "expired", "rejected"):
                return row.status
            if expire_approved(db, run, row, datetime.now(UTC)):
                return "expired"
            if row.status != "approved" or code == "approval_expired":
                raise ChatError("approval_invalid", 409)
            execution = ActionExecution(
                id=uuid4(),
                user_id=run.user_id,
                approval_id=row.id,
                status="failed",
                error_code=code,
                lease_until=datetime.now(UTC),
            )
            db.add(execution)
            record(
                db,
                run.user_id,
                "action_failed",
                run_id=run.id,
                approval_id=row.id,
                execution_id=execution.id,
                code=code,
                request_id=run.request_id,
            )
        return "failed"

    async def existing_status(self, run: ChatRun, row: ActionExecution) -> str:
        if row.status == "executing":
            if row.lease_until > datetime.now(UTC):
                raise ChatError("google_execution_in_progress", 409)
            return await self.complete(run, row.id, "uncertain", "google_outcome_unknown", None)
        return row.status

    async def complete(
        self,
        run: ChatRun,
        execution: UUID,
        status: str,
        code: str | None,
        began: float | None,
        *,
        provider_id: str | None = None,
    ) -> str:
        async with self.sessions.begin() as db:
            if code == "approval_expired":
                approval_id = await db.scalar(
                    select(ActionExecution.approval_id).where(
                        ActionExecution.id == execution,
                        ActionExecution.user_id == run.user_id,
                    )
                )
                if approval_id:
                    approval = await find(db, run.user_id, approval_id, lock=True)
                    expire_approved(db, run, approval, datetime.now(UTC))
            row = await db.get(ActionExecution, execution, with_for_update=True)
            if not row or row.user_id != run.user_id:
                raise ChatError("approval_not_found", 404)
            if row.status == "executing" or (row.status == "uncertain" and status == "succeeded"):
                row.status, row.provider_id, row.error_code = status, provider_id, code
                if began is not None:
                    row.provider_ms = round((perf_counter() - began) * 1000)
                record(
                    db,
                    run.user_id,
                    f"action_{status}",
                    run_id=run.id,
                    approval_id=row.approval_id,
                    execution_id=row.id,
                    code=code,
                    duration_ms=row.provider_ms,
                    request_id=run.request_id,
                )
            return row.status

    async def reconcile(self, user: UUID, approval_id: UUID) -> None:
        async with self.sessions() as db:
            row = await find(db, user, approval_id)
            run = await db.get(ChatRun, row.run_id)
            execution = await db.scalar(
                select(ActionExecution).where(ActionExecution.approval_id == row.id)
            )
            if not run or not execution:
                raise ChatError("action_reconciliation_unavailable", 409)
        status = await self.existing_status(run, execution)
        if status != "uncertain":
            return
        start = perf_counter()
        payload = self.open_payload(row)
        try:
            scope: tuple[Capability, ...] = (
                ("gmail_read",) if row.kind == "email" else ("calendar_read",)
            )
            lookup = self.gmail.reconcile if row.kind == "email" else self.calendar.reconcile
            found = await self.tokens.read(
                user,
                row.integration_id,
                scope,
                row.epoch,
                lambda access: lookup(access, payload, execution.id),
            )
        except ChatError as exc:
            async with self.sessions.begin() as db:
                record(
                    db,
                    user,
                    "action_reconciled",
                    run_id=run.id,
                    approval_id=row.id,
                    execution_id=execution.id,
                    code=exc.code,
                    duration_ms=round((perf_counter() - start) * 1000),
                )
            raise
        if found:
            await self.complete(run, execution.id, "succeeded", None, start, provider_id=found)
        async with self.sessions.begin() as db:
            record(
                db,
                user,
                "action_reconciled",
                run_id=run.id,
                approval_id=row.id,
                execution_id=execution.id,
                code=None if found else "outcome_unconfirmed",
                duration_ms=round((perf_counter() - start) * 1000),
            )
