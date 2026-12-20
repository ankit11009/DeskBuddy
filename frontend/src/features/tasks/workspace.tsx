"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarDays, Check, Circle, Pencil, Plus, Trash2 } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useDeferredValue, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Confirm } from "@/components/ui/confirm";
import { Pagination, SearchField } from "@/components/ui/list-controls";
import { Empty, Loading, PageHeader, Problem, Status } from "@/components/ui/states";
import { authRequest } from "@/lib/api";
import { useClock } from "@/hooks/use-clock";
import { dateLabel } from "@/lib/display";
import { invalidate, keys, useProfile } from "@/lib/queries";
import { statuses, statusNames, TaskEditor, type Task, type TaskData } from "./editor";

const size = 20;
const filters = { "": "All tasks", today: "Today", upcoming: "Upcoming", overdue: "Overdue" };

export function TasksWorkspace() {
  const requested = useSearchParams().get("new") === "1";
  const router = useRouter();
  const [editor, setEditor] = useState<"new" | Task>();
  const [removing, setRemoving] = useState<Task>();
  const [search, setSearch] = useState("");
  const [schedule, setSchedule] = useState<keyof typeof filters>("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(0);
  const term = useDeferredValue(search.trim());
  const now = useClock();
  const client = useQueryClient();
  const zone = useProfile().data?.timezone;
  const lock = useRef(false);
  const list = useQuery({
    queryKey: [...keys.tasks, term, schedule, status, page, zone],
    queryFn: ({ signal }) => {
      const params = new URLSearchParams({ limit: String(size + 1), offset: String(size * page) });
      if (term) params.set("q", term);
      if (schedule) params.set("schedule", schedule);
      if (status) params.set("status", status);
      return authRequest<Task[]>(`/tasks?${params}`, { signal });
    },
  });
  function closeEditor() {
    setEditor(undefined);
    if (requested) router.replace("/tasks");
  }
  const change = useMutation({
    mutationFn: async ({ id, method, body }: { id?: string; method: string; body?: Partial<TaskData> }) =>
      authRequest<Task | undefined>(id ? `/tasks/${id}` : "/tasks", { method, body: JSON.stringify(body) }),
    onSuccess: (_, { method, id }) => {
      invalidate(client, "tasks", "overview");
      if (method === "DELETE") {
        setRemoving(undefined);
        if (list.data?.length === 1 && page) setPage(page - 1);
      }
      if (editor || requested) closeEditor();
      if (!id) { setPage(0); setSchedule(""); setStatus(""); setSearch(""); }
      toast.success(method === "DELETE" ? "Task deleted." : "Task saved.");
    },
    onSettled: () => { lock.current = false; },
  });
  function mutate(...args: Parameters<typeof change.mutate>) {
    if (lock.current) return;
    lock.current = true;
    change.mutate(...args);
  }
  const error = change.isError ? "Could not save the task change. Please try again." : "";
  const editing = editor === "new" ? undefined : editor;
  return <div>
    <PageHeader title="My Tasks" description="Manage your priorities, deadlines, and tasks created through the AI Workspace."
      action={<Button onClick={() => { change.reset(); setEditor("new"); }}><Plus size={17} /> New task</Button>} />
    <section className="panel overflow-hidden" aria-label="Task list">
      <div className="list-toolbar">
        <div className="filter-tabs" role="group" aria-label="Task schedule">
          {Object.entries(filters).map(([value, label]) => <Button key={value} variant="ghost" size="sm"
            aria-pressed={schedule === value} onClick={() => {
              setSchedule(value as keyof typeof filters); setPage(0);
            }}>{label}</Button>)}
        </div>
        <div className="list-search">
          <SearchField label="Search tasks" value={search} maxLength={200} onChange={(value) => { setSearch(value); setPage(0); }} />
          <label><span className="sr-only">Task status</span>
            <select className="field" value={status} onChange={(e) => { setStatus(e.target.value); setPage(0); }}>
              <option value="">Any status</option>
              {statuses.map((value) => <option key={value} value={value}>{statusNames[value]}</option>)}
            </select>
          </label>
        </div>
      </div>
      {list.isPending && <Loading label="Loading tasks" />}
      {list.isError && <div className="p-4"><Problem retry={() => void list.refetch()}>Could not load tasks.</Problem></div>}
      {error && !editor && !requested && !removing && <div className="p-4"><Problem>{error}</Problem></div>}
      {list.data?.length === 0 && <Empty title="No tasks found"
        description={search || status || schedule ? "Try a different search or filter." : "Create a task to keep track of what needs to get done."} />}
      <ul className="data-rows">
        {list.data?.slice(0, size).map((task) => {
          const complete = task.status === "done";
          const overdue = !complete && task.due_at && Date.parse(task.due_at) < now;
          return <li key={task.id} className="data-row">
            <Button aria-label={`${complete ? "Reopen" : "Complete"} ${task.title}`} variant="outline" size="icon"
              disabled={change.isPending} onClick={() => mutate({ id: task.id, method: "PATCH", body: { status: complete ? "todo" : "done" } })}>
              {complete ? <Check size={17} /> : <Circle size={17} />}
            </Button>
            <div className="row-primary">
              <p className="font-semibold">{task.title}</p>
              {task.description && <p className="mt-0.5 line-clamp-2 text-xs text-muted">{task.description}</p>}
              {task.due_at && <p className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-muted">
                <CalendarDays size={13} aria-hidden /> <time dateTime={task.due_at}>{dateLabel(task.due_at, zone, true)}</time>
                {overdue && <span className="status status-negative">Overdue</span>}
              </p>}
            </div>
            <div className="row-actions">
              <span className={`status ${task.priority === "high" ? "status-warning" : "status-neutral"}`}>{task.priority} priority</span>
              <Status value={task.status} />
              <Button variant="ghost" size="icon" aria-label={`Edit ${task.title}`} disabled={change.isPending}
                onClick={() => { change.reset(); setEditor(task); }}><Pencil size={16} /></Button>
              <Button variant="ghost" size="icon" aria-label={`Delete ${task.title}`} disabled={change.isPending}
                onClick={() => { change.reset(); setRemoving(task); }}><Trash2 size={16} /></Button>
            </div>
          </li>;
        })}
      </ul>
      <Pagination label="Task pages" page={page} more={(list.data?.length ?? 0) > size} onChange={setPage} />
    </section>
    {(editor || requested) && (
      <TaskEditor key={editing?.id ?? "new"} task={editing} busy={change.isPending} error={error} close={closeEditor}
        save={(body) => {
          if (editing) mutate({ id: editing.id, method: "PATCH", body });
          else mutate({ method: "POST", body: { title: body.title, description: body.description, priority: body.priority, due_at: body.due_at } });
        }} />
    )}
    <Confirm open={Boolean(removing)} onClose={() => setRemoving(undefined)} title="Delete task?"
      description={`“${removing?.title ?? ""}” will be permanently removed.`} label="Delete task" busy={change.isPending}
      error={error} onConfirm={() => { if (removing) mutate({ id: removing.id, method: "DELETE" }); }} />
  </div>;
}
