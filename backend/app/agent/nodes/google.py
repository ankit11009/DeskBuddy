import json
from typing import Any, Literal
from uuid import UUID

from langgraph.runtime import Runtime
from langgraph.types import interrupt

from app.agent.nodes.workflow import advance
from app.agent.state import AgentContext, AgentState
from app.approvals.service import Workflows, find
from app.rag.errors import ChatError


def service(ctx: AgentContext) -> Workflows:
    if ctx.workflows is None:
        raise ChatError("google_not_configured")
    return ctx.workflows


async def prepare(state: AgentState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
    ctx = runtime.context
    module = service(ctx)
    step = advance(state, ctx)
    position = state.get("google_position", 0)
    workflow, plan = await module.plan(ctx.run)
    if plan.read:
        result = await module.read(ctx.run, workflow, plan.read)
        content = json.dumps(result, ensure_ascii=False, indent=2)
        if len(content.encode()) > 24000:
            raise ChatError("google_output_limit", 422)
        # Plain code block with control of the delimiter. No provider receives these results.
        await ctx.finalize(
            f"````json\n{content.replace(chr(96), chr(92) + 'u0060')}\n````", [], [], False
        )
        return {"steps": step, "google_anchor": None, "status": "completed"}
    try:
        approval = await module.proposal(ctx.run, position, workflow, plan.actions[position])
    except ChatError as exc:
        if not (earlier := state.get("google_summary")):
            raise
        lines = [*earlier, f"The next action could not be prepared ({exc.code})."]
        await ctx.finalize("\n\n".join(lines), [], [], False)
        return {
            "steps": step,
            "google_anchor": None,
            "google_summary": lines,
            "status": "completed",
        }
    return {"steps": step, "google_anchor": str(approval.id), "google_position": position}


def after_prepare(state: AgentState) -> Literal["google_wait", "__end__"]:
    return "google_wait" if state.get("google_anchor") else "__end__"


async def wait(state: AgentState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
    decision = interrupt({"approval_id": state.get("google_anchor")})
    return {"steps": advance(state, runtime.context), "google_decision": str(UUID(decision))}


async def execute(state: AgentState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
    ctx = runtime.context
    module = service(ctx)
    step = advance(state, ctx)
    decision = UUID(state["google_decision"])
    position = state["google_position"]
    async with module.sessions() as db:
        approval = await find(db, ctx.run.user_id, decision)
        latest = await module.latest(db, ctx.run.id, position)
        if not latest or latest.id != approval.id or approval.run_id != ctx.run.id:
            raise ChatError("approval_stale", 409)
    status = await module.outcome(ctx.run, decision)
    labels = {
        "succeeded": "confirmed success",
        "failed": "confirmed failure",
        "uncertain": "outcome uncertain, review the receipt before trying again",
        "rejected": "rejected",
        "expired": "expired",
        "cancelled": "cancelled",
    }
    if status not in labels:
        raise ChatError("google_execution_in_progress", 409)
    receipts = [
        *state.get("google_summary", []),
        f"{approval.kind.capitalize()} action {position + 1}: {labels[status]}.",
    ]
    workflow, _ = await module.plan(ctx.run)
    if status == "succeeded" and position + 1 < workflow.step_count:
        return {
            "steps": step,
            "google_position": position + 1,
            "google_anchor": None,
            "google_summary": receipts,
        }
    if position + 1 < workflow.step_count:
        receipts.append("Later actions were not executed.")
    await ctx.finalize("\n\n".join(receipts), [], [], False)
    return {"steps": step, "google_summary": receipts, "status": "completed"}


def after_execute(state: AgentState) -> Literal["google_prepare", "__end__"]:
    return "__end__" if state["status"] == "completed" else "google_prepare"
