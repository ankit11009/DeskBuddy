"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useId, useState } from "react";
import { useController, useForm } from "react-hook-form";
import { z } from "zod";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Problem } from "@/components/ui/states";

export const priorities = ["low", "medium", "high"] as const;
export const statuses = ["todo", "in_progress", "done"] as const;
export const statusNames = { todo: "To do", in_progress: "In progress", done: "Complete" };
const schema = z.object({
  title: z.string().trim().min(1, "Enter a task title.").max(200),
  description: z.string().trim().max(10000),
  priority: z.enum(priorities),
  status: z.enum(statuses),
  due_at: z.string().trim().refine((value) => !value || Boolean(parseDueDate(value)),
    "Enter a valid date and time using YYYY-MM-DD HH:mm."),
});
type Draft = z.infer<typeof schema>;
export type Task = Omit<Draft, "description" | "due_at"> & {
  id: string; description: string | null; due_at: string | null;
};
export type TaskData = Omit<Task, "id">;

function localInput(date: Date) {
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

function parseDueDate(value: string) {
  const match = /^(\d{4}-\d{2}-\d{2})(?:[ T](\d{2}:\d{2}))?$/.exec(value);
  if (!match) return null;
  const local = `${match[1]}T${match[2] ?? "00:00"}`;
  const date = new Date(local);
  // Round trip to reject rolled-over dates and nonexistent local times.
  if (!Number.isFinite(date.getTime()) || date.getUTCFullYear() < 1 || date.getUTCFullYear() > 9999 ||
    localInput(date) !== local) return null;
  return date;
}

export function TaskEditor({ task, busy, error, save, close }: {
  task?: Task; busy: boolean; error: string; save: (value: TaskData) => void; close: () => void;
}) {
  const dateId = useId();
  const [calendar, setCalendar] = useState(false);
  const [confirmClose, setConfirmClose] = useState(false);
  const initialDue = task?.due_at ? localInput(new Date(task.due_at)).replace("T", " ") : "";
  const { control, register, handleSubmit, formState: { errors, isDirty } } = useForm<Draft>({
    resolver: zodResolver(schema),
    defaultValues: { title: task?.title ?? "", description: task?.description ?? "",
      priority: task?.priority ?? "medium", status: task?.status ?? "todo", due_at: initialDue },
  });
  const { field: due } = useController({ name: "due_at", control });
  const picked = parseDueDate(due.value.trim());
  const submit = handleSubmit((draft) => save({
    ...draft,
    description: draft.description || null,
    due_at: draft.due_at === initialDue ? task?.due_at ?? null : parseDueDate(draft.due_at)?.toISOString() ?? null,
  }));

  function requestClose() {
    if (busy) return;
    if (isDirty) setConfirmClose(true);
    else close();
  }

  return <Dialog open onOpenChange={(open) => { if (!open) requestClose(); }}
    title={task ? "Edit task" : "Create task"} dismissOnOutside={false}>
    <form onSubmit={submit} aria-busy={busy}>
      <fieldset className="form-stack" disabled={busy}>
        <label className="field-label">Title<input className="field" {...register("title")} maxLength={200} autoFocus
          aria-invalid={Boolean(errors.title)} aria-describedby={errors.title ? "task-title-error" : undefined} />
          {errors.title && <span id="task-title-error" className="field-error">{errors.title.message}</span>}
        </label>
        <label className="field-label">Description<textarea className="field" {...register("description")} rows={3} maxLength={10000} /></label>
        <div className="form-columns">
          <label className="field-label">Priority<select className="field capitalize" {...register("priority")}>
            {priorities.map((value) => <option key={value} value={value}>{value}</option>)}
          </select></label>
          {task && <label className="field-label">Status<select className="field" {...register("status")}>
            {statuses.map((value) => <option key={value} value={value}>{statusNames[value]}</option>)}
          </select></label>}
        </div>
        <div className="grid gap-2">
          <label className="field-label">Due date and time
            <input className="field" placeholder="YYYY-MM-DD HH:mm" {...due}
              aria-invalid={Boolean(errors.due_at)}
              aria-describedby={errors.due_at ? `${dateId}-hint ${dateId}-error` : `${dateId}-hint`} />
            <small id={`${dateId}-hint`}>Use YYYY-MM-DD HH:mm in your device’s time zone. A date without a time uses midnight.</small>
            {errors.due_at && <span id={`${dateId}-error`} className="field-error" role="alert">{errors.due_at.message}</span>}
          </label>
          <div>
            <Button variant="outline" size="sm" type="button" aria-expanded={calendar}
              onClick={() => setCalendar(!calendar)}>{calendar ? "Hide calendar" : "Use calendar"}</Button>
          </div>
          {calendar && <label className="field-label">Calendar date and time
            <input className="field" type="datetime-local" value={picked ? localInput(picked) : ""}
              onChange={(event) => due.onChange(event.target.value.replace("T", " "))} />
          </label>}
        </div>
        {error && <Problem>{error}</Problem>}
        <div className="flex justify-end gap-2">
          <Button disabled={busy}>{busy ? "Saving…" : "Save task"}</Button>
        </div>
      </fieldset>
    </form>
    <Dialog open={confirmClose} onOpenChange={setConfirmClose} title="Save task changes?"
      description="Save your draft or discard the changes before closing." dismissOnOutside={false}>
      <div className="flex flex-wrap justify-end gap-2">
        <Button type="button" variant="outline" autoFocus onClick={() => setConfirmClose(false)}>Keep editing</Button>
        <Button type="button" variant="destructive" onClick={close}>Discard changes</Button>
        <Button type="button" onClick={() => {
          setConfirmClose(false);
          void submit();
        }}>Save changes</Button>
      </div>
    </Dialog>
  </Dialog>;
}
