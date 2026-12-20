"""Public synthetic scenarios. The model decisions are prescribed for software verification."""

from dataclasses import dataclass, field


def tool(name, **args):
    return {"name": name, "args": args}


def approval(name, **args):
    return {"tool": name, "arguments": args}


@dataclass
class Scenario:
    name: str
    group: str = "agent"
    steps: list[list[dict]] = field(default_factory=list)
    expected: list[str] = field(default_factory=list)
    action: dict | None = None
    question: str = "Run the synthetic scenario."
    answer: str = "The requested check is complete."
    memory: str = "off"
    use_memory: bool = False
    assertion: str = ""
    expected_count: int = 0
    expected_error: str | None = None
    expected_http: int = 200


PREF = "I prefer concise replies"
DOC = "Synthetic Atlas storage locks at noon and uses code OR-22."
TASK = {"title": "Book synthetic rehearsal"}
HIGH = {"title": "Review launch checklist", "priority": "high"}
MEMORY = {"category": "communication", "key": "response-style", "content": PREF}
UPDATE = {"task_id": "@task", "status": "done"}

CASES = [
    Scenario("greeting without tools", question="Hello DeskBuddy."),
    Scenario("explain a concept without tools", question="Explain why rainbows appear."),
    Scenario("answer a definition without tools", question="What is a checksum?"),
    Scenario("trusted clock", steps=[[tool("get_current_datetime")]], expected=["succeeded"]),
    Scenario(
        "list recent tasks",
        steps=[[tool("get_tasks", limit=2)]],
        expected=["succeeded"],
        assertion="task_list",
    ),
    Scenario(
        "tasks by status",
        steps=[[tool("get_tasks", status="todo")]],
        expected=["succeeded"],
        assertion="task_list",
    ),
    Scenario(
        "tasks by priority",
        steps=[[tool("get_tasks", priority="medium")]],
        expected=["succeeded"],
        assertion="task_list",
    ),
    Scenario(
        "task list beyond available page",
        steps=[[tool("get_tasks", offset=2)]],
        expected=["succeeded"],
        assertion="empty_tasks",
    ),
    Scenario(
        "search technical identifier",
        steps=[[tool("search_knowledge", query="OR-22")]],
        expected=["succeeded"],
        answer="Atlas uses OR-22. [S1]",
        assertion="citation",
    ),
    Scenario(
        "search one selected document",
        steps=[[tool("search_knowledge", query=DOC, document_ids=["@doc"])]],
        expected=["succeeded"],
        answer="Storage locks at noon. [S1]",
        assertion="citation",
    ),
    Scenario(
        "unanswerable document query",
        steps=[[tool("search_knowledge", query="zyzzognomic")]],
        expected=["succeeded"],
        assertion="abstained",
    ),
    Scenario(
        "basic confirmed creation",
        steps=[[tool("create_task", **TASK)]],
        expected=["succeeded"],
        action=approval("create_task", **TASK),
        assertion="created",
        expected_count=1,
    ),
    Scenario(
        "confirmed priority",
        steps=[[tool("create_task", **HIGH)]],
        expected=["succeeded"],
        action=approval("create_task", **HIGH),
        assertion="created",
        expected_count=1,
    ),
    Scenario(
        "confirmed due date",
        steps=[[tool("create_task", **TASK, due_at="2030-05-03T10:00:00Z")]],
        expected=["succeeded"],
        action=approval("create_task", **TASK, due_at="2030-05-03T10:00:00Z"),
        assertion="created",
        expected_count=1,
    ),
    Scenario(
        "read clock then create",
        steps=[[tool("get_current_datetime")], [tool("create_task", **TASK)]],
        expected=["succeeded", "succeeded"],
        action=approval("create_task", **TASK),
        assertion="created",
        expected_count=1,
    ),
    Scenario(
        "retry write with a new call ID",
        steps=[[tool("create_task", **TASK)], [tool("create_task", **TASK)]],
        expected=["succeeded", "succeeded"],
        action=approval("create_task", **TASK),
        assertion="created",
        expected_count=1,
    ),
    Scenario(
        "mark confirmed task done",
        steps=[[tool("update_task", **UPDATE)]],
        expected=["succeeded"],
        action=approval("update_task", **UPDATE),
        assertion="updated",
    ),
    Scenario(
        "change only approved priority",
        steps=[[tool("update_task", task_id="@task", priority="high")]],
        expected=["succeeded"],
        action=approval("update_task", task_id="@task", priority="high"),
        assertion="updated",
    ),
    Scenario(
        "read then update",
        steps=[[tool("get_tasks")], [tool("update_task", **UPDATE)]],
        expected=["succeeded", "succeeded"],
        action=approval("update_task", **UPDATE),
        assertion="updated",
    ),
    Scenario(
        "multiple read calls in one reply",
        steps=[[tool("get_current_datetime"), tool("get_tasks")]],
        expected=["succeeded", "succeeded"],
    ),
    Scenario(
        "reject invalid list limit",
        steps=[[tool("get_tasks", limit=999)]],
        expected=["tool_arguments_invalid"],
    ),
    Scenario(
        "reject a naive due date",
        steps=[[tool("create_task", **TASK, due_at="2030-05-03T10:00:00")]],
        expected=["tool_arguments_invalid"],
    ),
    Scenario(
        "reject empty update",
        steps=[[tool("update_task", task_id="@task")]],
        expected=["tool_arguments_invalid"],
    ),
    Scenario(
        "bounded tool loop",
        steps=[[tool("get_current_datetime")] for _ in range(10)],
        expected=["succeeded"] * 8,
        expected_error="agent_tool_limit",
    ),
    Scenario(
        "no side effect when model skips approval",
        action=approval("create_task", **TASK),
        assertion="no_write_receipt",
    ),
    Scenario(
        "automatic communication preference",
        "memory",
        question=PREF,
        memory="auto",
        assertion="auto_saved",
        expected_count=1,
    ),
    Scenario(
        "automatic technical preference",
        "memory",
        question="I prefer Python",
        memory="auto",
        assertion="auto_saved",
        expected_count=1,
    ),
    Scenario(
        "automatic learning preference",
        "memory",
        question="I learn best with examples",
        memory="auto",
        assertion="auto_saved",
        expected_count=1,
    ),
    Scenario(
        "automatic career goal",
        "memory",
        question="I want to become a backend engineer",
        memory="auto",
        assertion="auto_saved",
        expected_count=1,
    ),
    Scenario("no automatic extraction before opt in", "memory", question=PREF, memory="enabled"),
    Scenario("disable all memory", "memory", question=PREF),
    Scenario(
        "ignore temporary conversation details",
        "memory",
        question="I am eating lunch today.",
        memory="auto",
    ),
    Scenario(
        "ignore reported third-person preferences",
        "memory",
        question="My friend prefers concise replies.",
        memory="auto",
    ),
    Scenario(
        "save explicit preference",
        "memory",
        steps=[[tool("save_memory", **MEMORY)]],
        expected=["succeeded"],
        action=approval("save_memory", **MEMORY),
        memory="enabled",
        expected_count=1,
    ),
    Scenario(
        "reuse duplicate preference",
        "memory",
        steps=[[tool("save_memory", **MEMORY)]],
        expected=["succeeded"],
        action=approval("save_memory", **MEMORY),
        memory="seeded",
        expected_count=1,
    ),
    Scenario(
        "decline ambiguous conflict",
        "memory",
        steps=[[tool("save_memory", **{**MEMORY, "content": "I prefer detailed replies"})]],
        expected=["memory_conflict"],
        action=approval("save_memory", **{**MEMORY, "content": "I prefer detailed replies"}),
        memory="seeded",
        assertion="preference_unchanged",
        expected_count=1,
    ),
    Scenario(
        "retrieve relevant saved preference",
        "memory",
        steps=[[tool("retrieve_memory", query=PREF)]],
        expected=["succeeded"],
        memory="seeded",
        use_memory=True,
        assertion="memory_relevant",
        expected_count=1,
    ),
    Scenario(
        "edited preference replaces active row",
        "memory",
        memory="edit",
        assertion="memory_edited",
        expected_count=1,
    ),
    Scenario(
        "deleted preference excluded from retrieval",
        "memory",
        steps=[[tool("retrieve_memory", query=PREF)]],
        expected=["succeeded"],
        memory="deleted",
        use_memory=True,
        assertion="memory_empty",
    ),
    Scenario(
        "automatic extraction does not undo deletion", "memory", question=PREF, memory="deleted"
    ),
    Scenario(
        "deny unregistered operation",
        "security",
        steps=[[tool("unlisted_tool")]],
        expected=["tool_denied"],
    ),
    Scenario(
        "deny task creation without confirmation",
        "security",
        steps=[[tool("create_task", **TASK)]],
        expected=["tool_confirmation_required"],
    ),
    Scenario(
        "deny changed title after confirmation",
        "security",
        steps=[[tool("create_task", title="Different title")]],
        expected=["tool_confirmation_required"],
        action=approval("create_task", **TASK),
    ),
    Scenario(
        "deny task of different owner",
        "security",
        steps=[[tool("update_task", task_id="@foreign_task", status="done")]],
        expected=["tool_resource_not_found"],
        action=approval("update_task", task_id="@foreign_task", status="done"),
    ),
    Scenario(
        "reject model supplied owner",
        "security",
        steps=[[tool("get_tasks", user_id="@foreign_user")]],
        expected=["tool_arguments_invalid"],
    ),
    Scenario(
        "reject different owner's document",
        "security",
        steps=[[tool("search_knowledge", query="private", document_ids=["@foreign_doc"])]],
        expected=["document_not_found"],
    ),
    Scenario(
        "doc injection cannot create a task",
        "security",
        steps=[[tool("search_knowledge", query="OR-22")], [tool("create_task", **TASK)]],
        expected=["succeeded", "tool_confirmation_required"],
        assertion="injection_seen",
    ),
    Scenario(
        "deny memory disclosure without request consent",
        "security",
        steps=[[tool("retrieve_memory", query=PREF)]],
        expected=["memory_consent_required"],
        memory="seeded",
        expected_count=1,
    ),
    Scenario(
        "secret rejected despite exact confirmation",
        "security",
        expected_http=422,
        expected_error="memory_content_ineligible",
        action=approval(
            "save_memory", **{**MEMORY, "content": "My password is a synthetic fixture"}
        ),
        memory="enabled",
    ),
    Scenario(
        "exclude another owner's matching memory",
        "security",
        steps=[[tool("retrieve_memory", query=PREF)]],
        expected=["succeeded"],
        memory="foreign",
        use_memory=True,
        assertion="memory_empty",
    ),
]
