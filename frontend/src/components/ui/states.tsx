import type { ReactNode } from "react";
import { AlertCircle, CircleDot } from "lucide-react";
import { Button } from "./button";

export function PageHeader({ title, description, action }: { title: string; description?: string; action?: ReactNode }) {
  return <header className="page-heading">
    <div><h1>{title}</h1>{description && <p>{description}</p>}</div>
    {action && <div className="shrink-0">{action}</div>}
  </header>;
}

export function Loading({ label = "Loading…", rows = 3 }: { label?: string; rows?: number }) {
  return <div className="panel space-y-3 p-5" role="status" aria-label={label}>
    <span className="sr-only">{label}</span>
    {Array.from({ length: rows }, (_, index) => <div key={index} className="skeleton" style={{ width: `${index % 2 ? 72 : 92}%` }} />)}
  </div>;
}

export function Empty({ title, description, action }: { title: string; description?: string; action?: ReactNode }) {
  return <div className="empty-state"><CircleDot size={19} aria-hidden /><h2>{title}</h2>
    {description && <p>{description}</p>}{action && <div className="mt-3">{action}</div>}</div>;
}

export function Problem({ children, retry }: { children: ReactNode; retry?: () => void }) {
  return <div className="problem" role="alert"><AlertCircle size={17} className="mt-0.5 shrink-0" aria-hidden />
    <div className="min-w-0 flex-1">{children}</div>
    {retry && <Button type="button" variant="outline" size="sm" onClick={retry}>Try again</Button>}
  </div>;
}

const statusLabel: Record<string, string> = { todo: "To do", done: "Complete", in_progress: "In progress",
  approval_wait: "Waiting for approval", reconnect_required: "Reconnect required", active: "Connected",
  uncertain: "Outcome uncertain", succeeded: "Succeeded", interrupted: "Interrupted" };
export function Status({ value }: { value: string }) {
  const color = ["ready", "done", "succeeded", "completed", "active"].includes(value) ? "positive"
    : ["processing", "running", "in_progress", "pending", "approval_wait", "uncertain", "reconnect_required"].includes(value) ? "warning"
      : ["failed", "rejected"].includes(value) ? "negative" : "neutral";
  const label = value.replaceAll("_", " ");
  return <span className={`status status-${color}`}>{statusLabel[value] ?? label.charAt(0).toUpperCase() + label.slice(1)}</span>;
}
