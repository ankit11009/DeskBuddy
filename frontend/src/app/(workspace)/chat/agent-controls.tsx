"use client";

import Link from "next/link";
import { useState } from "react";

export const categories = ["learning", "technical", "career", "communication", "other"] as const;

export function approvedAction(form: FormData) {
  const tool = String(form.get("agent_tool") ?? "");
  if (!tool) return undefined;
  if (form.get("agent_confirmed") !== "on") throw new Error("Confirm the action before sending.");
  const value = (key: string) => String(form.get(key) ?? "").trim();
  if (tool === "create_task") {
    const due = value("agent_due");
    return { tool, arguments: { title: value("agent_title"), priority: value("agent_priority"),
      ...(due ? { due_at: new Date(due).toISOString() } : {}) } };
  }
  if (tool === "update_task") {
    return { tool, arguments: { task_id: value("agent_task_id"), status: value("agent_status") } };
  }
  return { tool, arguments: {
    category: value("agent_category"), key: value("agent_key"), content: value("agent_content"),
  } };
}

export function AgentControls({ busy, tool, setTool }: {
  busy: boolean; tool: string; setTool: (value: string) => void;
}) {
  const [confirmed, setConfirmed] = useState(false);
  const input = "ml-2 rounded border border-slate-400 p-1";
  return <fieldset disabled={busy} className="space-y-3 rounded border border-slate-400 p-3 text-sm">
    <legend>Agent permissions</legend>
    {!tool && <div className="flex flex-wrap gap-3">
      <label><input type="checkbox" name="agent_memory" className="mr-2" />Allow relevant saved memories in this request</label>
      <Link href="/memory" className="underline">Manage memory</Link>
    </div>}
    <div className="space-y-2" onChange={() => setConfirmed(false)}>
      <label>Optional action<select name="agent_tool" value={tool} className={input}
        onChange={(event) => setTool(event.target.value)}>
        <option value="">Read only</option>
        <option value="create_task">Create a task</option>
        <option value="update_task">Change task status</option>
        <option value="save_memory">Save a preference</option>
      </select></label>
      {tool === "create_task" && <div className="flex flex-wrap gap-2">
        <label>Task title<input className={input} name="agent_title" required maxLength={200} /></label>
        <label>Priority<select className={input} name="agent_priority" defaultValue="medium">
          <option>low</option><option>medium</option><option>high</option>
        </select></label>
        <label>Due date and time (device time)<input type="datetime-local" name="agent_due" className={input} /></label>
      </div>}
      {tool === "update_task" && <div className="flex flex-wrap gap-2">
        <label>Task ID<input className={input} name="agent_task_id" required
          pattern="[0-9a-fA-F-]{36}" /></label>
        <label>Status<select className={input} name="agent_status">
          <option value="todo">To do</option><option value="in_progress">In progress</option><option value="done">Done</option>
        </select></label>
      </div>}
      {tool === "save_memory" && <div className="grid gap-2">
        <label>Category<select className={input} name="agent_category">
          {categories.map((category) => <option key={category}>{category}</option>)}
        </select></label>
        <label>Memory key<input className={input} name="agent_key" required maxLength={64} /></label>
        <label>Preference<input className={input} name="agent_content" required minLength={3} maxLength={300} /></label>
      </div>}
    </div>
    {tool && <label className="block"><input name="agent_confirmed" type="checkbox" className="mr-2"
      checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />
      Confirm this exact action for the next message. Only the fields above will be used.
    </label>}
  </fieldset>;
}
