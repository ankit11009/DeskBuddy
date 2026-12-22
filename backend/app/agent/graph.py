from typing import Any, Literal
from uuid import UUID

from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command
from langsmith import tracing_context
from psycopg import Error
from psycopg_pool import PoolTimeout

from app.agent.checkpoints import Checkpoints, thread_config
from app.agent.nodes import google, workflow
from app.agent.state import AgentContext, AgentState
from app.rag.errors import ChatError


def route(state: AgentState) -> Literal["tools", "finalize"]:
    return "tools" if state["pending"] else "finalize"


def initial_route(
    state: AgentState, runtime: Runtime[AgentContext]
) -> Literal["context", "google_prepare", "confirmed_action"]:
    if runtime.context.input.action_only:
        return "confirmed_action"
    return "google_prepare" if runtime.context.run.mode == "google" else "context"


def build() -> StateGraph[AgentState, AgentContext, AgentState, AgentState]:
    graph = StateGraph(AgentState, context_schema=AgentContext)
    graph.add_node("initialize", workflow.initialize)
    graph.add_node("confirmed_action", workflow.confirmed_action)
    graph.add_node("context", workflow.load_context)
    graph.add_node("model", workflow.model_decision)
    graph.add_node("tools", workflow.execute_tools)
    graph.add_node("finalize", workflow.finalize)
    graph.add_node("extract", workflow.extract)
    graph.add_node("google_prepare", google.prepare)
    graph.add_node("google_wait", google.wait)
    graph.add_node("google_execute", google.execute)
    graph.add_edge(START, "initialize")
    graph.add_conditional_edges("initialize", initial_route)
    graph.add_edge("confirmed_action", "finalize")
    graph.add_edge("context", "model")
    graph.add_conditional_edges("model", route)
    graph.add_edge("tools", "model")
    graph.add_edge("finalize", "extract")
    graph.add_edge("extract", END)
    graph.add_conditional_edges("google_prepare", google.after_prepare)
    graph.add_edge("google_wait", "google_execute")
    graph.add_conditional_edges("google_execute", google.after_execute)
    return graph


class Agent:
    def __init__(self, checkpoints: Checkpoints) -> None:
        self.checkpoints = checkpoints
        self.graph: CompiledStateGraph[AgentState, AgentContext, AgentState, AgentState] | None = (
            None
        )

    async def compiled(
        self,
    ) -> CompiledStateGraph[AgentState, AgentContext, AgentState, AgentState]:
        if self.graph is None:
            saver = await self.checkpoints.open()
            if self.graph is None:
                self.graph = build().compile(checkpointer=saver)
        return self.graph

    async def invoke(self, context: AgentContext) -> dict[str, Any]:
        run = context.run
        try:
            graph = await self.compiled()
            with tracing_context(enabled=False):
                return dict(
                    await graph.ainvoke(
                        {
                            "version": 1,
                            "run_id": str(run.id),
                            "conversation_id": str(run.conversation_id),
                            "user_message_id": str(run.user_message_id),
                            "model_calls": 0,
                            "tool_calls": 0,
                            "steps": 0,
                            "pending": [],
                            "receipts": [],
                            "sources": [],
                            "memories": [],
                            "status": "pending",
                            "error": None,
                        },
                        thread_config(run.id, context.settings),
                        context=context,
                        durability="sync",
                    )
                )
        except GraphRecursionError as exc:
            raise ChatError("agent_recursion_limit", 409) from exc
        except ChatError:
            raise
        except (Error, PoolTimeout) as exc:
            raise ChatError("agent_checkpoint_unavailable") from exc

    async def resume(self, context: AgentContext, approval: UUID, position: int) -> dict[str, Any]:
        run = context.run
        try:
            graph = await self.compiled()
            conf = thread_config(run.id, context.settings)
            with tracing_context(enabled=False):
                snapshot = await graph.aget_state(conf)
                values = snapshot.values
                current_position = values.get("google_position")
                if (
                    values.get("version") != 1
                    or values.get("run_id") != str(run.id)
                    or values.get("conversation_id") != str(run.conversation_id)
                    or values.get("user_message_id") != str(run.user_message_id)
                    or current_position not in (position, position + 1)
                    or not snapshot.next
                    or (snapshot.interrupts and snapshot.next != ("google_wait",))
                    or (
                        "google_execute" in snapshot.next
                        and values.get("google_decision") != str(approval)
                    )
                ):
                    raise ChatError("approval_checkpoint_mismatch", 409)
                if current_position == position + 1 and snapshot.interrupts:
                    return {
                        "__interrupt__": snapshot.interrupts,
                        "google_position": current_position,
                    }
                command: Command[Any] | None = (
                    Command(resume=str(approval)) if snapshot.interrupts else None
                )
                return dict(await graph.ainvoke(command, conf, context=context, durability="sync"))
        except GraphRecursionError as exc:
            raise ChatError("agent_recursion_limit", 409) from exc
        except (Error, PoolTimeout) as exc:
            raise ChatError("agent_checkpoint_unavailable") from exc
