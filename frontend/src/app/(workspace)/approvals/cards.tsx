"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Pagination } from "@/components/ui/list-controls";
import { Empty, Loading, Problem, Status } from "@/components/ui/states";
import { useClock } from "@/hooks/use-clock";
import { dateLabel } from "@/lib/display";
import { invalidate, keys, useProfile } from "@/lib/queries";
import { ApiError, authFetch, authRequest, sessionEpoch } from "@/lib/api";
import { isEventStream, readEvents } from "@/lib/sse";
import type { Action } from "../chat/google-controls";

type Payload = {
  sender?: string; recipient?: string; subject?: string; body?: string; reply_to?: string;
  prior_uncertain_send?: boolean; cc?: string[]; bcc?: string[];
  account?: string; calendar?: string; title?: string; description?: string;
  start?: string; end?: string; timezone?: string; conflicts?: { start: string; end: string }[];
};
type Approval = {
  id: string; run_id: string; run_status: string; version: number; kind: "email" | "calendar";
  run_error_code?: string | null;
  status: string; expires_at: string; payload?: Payload | null;
  execution?: { status: string; provider_id?: string | null; error_code?: string | null } | null;
};
const control = "field";
const filters = ["all", "pending", "approved", "rejected", "expired", "uncertain"];
const pageSize = 15;
const errors: Record<string, string> = {
  approval_stale: "The proposal changed or expired. Reload to see the latest version.",
  approval_expired: "The approval expired before the action could be sent.",
  google_timeout: "Google did not respond in time.",
  google_rate_limited: "Google is limiting requests. Check the saved result before continuing.",
  google_unavailable: "Google was unavailable when DeskBuddy tried to run this action.",
  google_scope_missing: "Reconnect Google and grant the permission this action needs.",
  google_reconnect_required: "Reconnect Google before continuing this action.",
  calendar_conflict: "The calendar is busy during this time.",
  gmail_thread_target_mismatch: "For a different recipient or subject, send as a new email.",
  approval_checkpoint_mismatch: "The saved workflow could not be resumed from this checkpoint.",
};

export function ApprovalCards({ conversation, onChange }: {
  conversation?: string; onChange?: () => void;
}) {
  const now = useClock();
  const client = useQueryClient();
  const zone = useProfile().data?.timezone;
  const lock = useRef(false);
  const [page, setPage] = useState(0);
  const [filter, setFilter] = useState("all");
  const [detail, setDetail] = useState<Approval>();
  const [edit, setEdit] = useState(false);
  const [freshEmail, setFreshEmail] = useState(false);
  const [busy, setBusy] = useState(false);
  const [needsFreshRead, setNeedsFreshRead] = useState(false);
  const [warning, setWarning] = useState("");
  const [liveStatus, setLiveStatus] = useState("");
  const listing = useQuery({
    queryKey: [...keys.approvals, conversation ?? "all", page, filter],
    queryFn: ({ signal }) => {
      const query = new URLSearchParams({ limit: String(pageSize + 1), offset: String(page * pageSize) });
      if (conversation) query.set("conversation_id", conversation);
      if (filter !== "all") query.set("status", filter);
      return authRequest<Approval[]>(`/approvals?${query}`, { signal });
    },
  });

  function readApproval(id: string) {
    return authRequest<Approval>(`/approvals/${id}`, { signal: AbortSignal.timeout(8000) });
  }

  async function load(id: string) {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setEdit(false);
    if (id !== detail?.id) setDetail(undefined);
    setWarning("");
    try {
      setDetail(await readApproval(id));
      setNeedsFreshRead(false);
    } catch {
      setNeedsFreshRead(true);
      setWarning("Could not load approval details.");
    } finally {
      setBusy(false);
      lock.current = false;
    }
  }

  async function checkAfterFailure(previous: Approval, requestEpoch: number, warning: string, editing = false) {
    if (requestEpoch !== sessionEpoch()) return;
    setNeedsFreshRead(true);
    const saved = await readApproval(previous.id).catch(() => undefined);
    if (requestEpoch !== sessionEpoch()) return;
    if (saved) {
      setDetail(saved);
      const changed = Boolean(saved.execution) || saved.status !== previous.status || saved.version !== previous.version;
      if (changed) setEdit(false);
      const awaitingDispatch = saved.status === "approved" && saved.run_status === "approval_wait" && !saved.execution;
      if (editing || (changed && !awaitingDispatch)) setNeedsFreshRead(false);
      setWarning(changed ? "The request ended early. The saved decision and execution status are shown below." : warning);
    } else {
      setWarning(warning);
    }
    invalidate(client, "approvals", "overview");
    onChange?.();
  }

  async function decide(operation: "approve" | "reject" | "revise" | "reconcile", action?: Action) {
    if (!detail || lock.current || needsFreshRead) return;
    lock.current = true;
    setBusy(true);
    setWarning("");
    const requestEpoch = sessionEpoch();
    try {
      const endpoint = `/approvals/${detail.id}`;
      const options = { method: "POST", signal: AbortSignal.timeout(96_000),
        body: operation === "reconcile" ? undefined : JSON.stringify({ version: detail.version, action }) };
      let current: Approval;
      if (operation === "approve" || operation === "reject") {
        const response = await authFetch(`${endpoint}/${operation}`, { ...options, headers: { Accept: "text/event-stream" } });
        if (!response.body || !isEventStream(response.headers.get("content-type"))) {
          throw new Error("Expected an approval stream");
        }
        let finished = false;
        await readEvents(response.body, ({ name, data }) => {
          const fields = data && typeof data === "object" ? data as { code?: string; status?: string } : {};
          if (name === "error") throw new ApiError(409, fields.code);
          if (name === "approval_resolved" && fields.status) setLiveStatus(`Decision recorded: ${fields.status}`);
          if (name.startsWith("action_") && fields.status) setLiveStatus(`Execution ${fields.status}`);
          if (name === "approval_finished") { finished = true; return false; }
        });
        if (!finished) throw new Error("Approval stream ended early");
        current = await readApproval(detail.id);
      } else {
        current = await authRequest<Approval>(`${endpoint}/${operation}`, options);
      }
      if (requestEpoch !== sessionEpoch()) return;
      setDetail(current);
      invalidate(client, "approvals", "overview");
      setEdit(false);
      onChange?.();
    } catch (cause) {
      const explanation = cause instanceof ApiError ? errors[cause.code ?? ""] : undefined;
      await checkAfterFailure(detail, requestEpoch, explanation ??
        "The request ended before its result was confirmed. Refresh the saved status before trying again.", operation === "revise");
    } finally {
      setBusy(false);
      setLiveStatus("");
      lock.current = false;
    }
  }

  async function cancel() {
    if (!detail || lock.current || needsFreshRead) return;
    lock.current = true;
    setBusy(true);
    setWarning("");
    const requestEpoch = sessionEpoch();
    try {
      await authRequest(`/runs/${detail.run_id}/cancel`, { method: "POST", signal: AbortSignal.timeout(8000) });
      const saved = await readApproval(detail.id);
      if (requestEpoch !== sessionEpoch()) return;
      setDetail(saved);
      setEdit(false);
      invalidate(client, "approvals", "overview");
      onChange?.();
    } catch {
      await checkAfterFailure(detail, requestEpoch, "The workflow cancellation could not be confirmed. Refresh the saved status.");
    } finally {
      setBusy(false);
      lock.current = false;
    }
  }

  function revise(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const value = (key: string) => String(data.get(key) ?? "").trim();
    if (detail?.kind === "email") {
      const reply = !freshEmail && detail.payload?.reply_to;
      void decide("revise", {
        operation: reply ? "prepare_email_reply" : "send_email",
        recipient: value("recipient"), subject: value("subject"), body: value("body"),
        ...(reply ? { reply_to: reply } : {}),
      });
    } else {
      void decide("revise", { operation: "prepare_calendar_event", title: value("title"),
        description: value("body"), start: value("start"), end: value("end"), timezone: value("timezone") });
    }
  }

  const payload = detail?.payload;
  const expired = detail && !detail.execution && ["pending", "approved"].includes(detail.status) &&
    Date.parse(detail.expires_at) <= now;
  const decision = expired ? "expired" : detail?.status;
  const pending = !needsFreshRead && decision === "pending" && payload && ["approval_wait", "interrupted"].includes(detail?.run_status ?? "");
  const executionStatus = detail?.execution?.status;
  const canResume = !needsFreshRead && decision === "approved" && ["approval_wait", "interrupted", "failed"].includes(detail?.run_status ?? "")
    && (!executionStatus || ["succeeded", "failed", "cancelled"].includes(executionStatus));
  return <section className="panel space-y-3 p-3" aria-label="Google approvals">
    <h2 className="font-semibold">{conversation ? "Google approvals" : "Approval history"}</h2>
    {!conversation && <div className="filter-tabs" role="group" aria-label="Approval status">
      {filters.map((value) => <Button key={value} size="sm" variant="ghost" className="capitalize" aria-pressed={filter === value}
        onClick={() => { setFilter(value); setPage(0); }}>{value[0].toUpperCase() + value.slice(1)}</Button>)}
    </div>}
    {warning && <Problem>{warning}</Problem>}
    {listing.isPending && <Loading label="Loading approval history" rows={2} />}
    {listing.isError && <Problem retry={() => void listing.refetch()}>Could not load approval history.</Problem>}
    {listing.data?.length === 0 && <Empty title={filter === "all" ? "No approvals to display" : "No matching approvals"}
      description={conversation ? undefined : "Proposed Gmail and Calendar actions will appear here for review."} />}
    <ul className="approval-list">{listing.data?.slice(0, pageSize).map((row) => <li key={row.id}>
      <button type="button" disabled={busy} aria-expanded={detail?.id === row.id} onClick={() => { if (!lock.current) void load(row.id); }}>
        <span>{row.kind === "email" ? "Email" : "Calendar"} proposal <small>· v{row.version}</small></span>
        <span className="flex flex-wrap gap-1"><Status value={row.status} />{row.execution && <Status value={row.execution.status} />}</span>
      </button>
    </li>)}</ul>
    <Pagination label="Approval history pages" page={page} more={(listing.data?.length ?? 0) > pageSize} onChange={setPage} />
    {detail && <article className="approval-detail form-stack">
      <h2 className="font-semibold">{detail.kind === "email" ? "Email approval" : "Calendar approval"}</h2>
      <div className="flex flex-wrap items-center gap-2">
        <span>Decision <Status value={decision ?? detail.status} /></span>
        {detail.execution && <span>Execution <Status value={detail.execution.status} /></span>}
      </div>
      {liveStatus && <p role="status">{liveStatus}</p>}
      {detail.execution?.provider_id && <p className="break-words">Google reference {detail.execution.provider_id}</p>}
      {detail.execution?.error_code && <p className="text-muted">
        {errors[detail.execution.error_code] ?? "Google could not confirm this operation."}
      </p>}
      {detail.run_status === "failed" && detail.run_error_code && <p role="alert">
        {errors[detail.run_error_code] ?? "The workflow stopped before completion. Review the saved result before continuing."}
      </p>}
      {detail.execution?.status === "uncertain" && <Problem>The external result is unconfirmed. Check Google for a receipt before proposing the action again.</Problem>}
      <p className="text-sm">Proposal expires {dateLabel(detail.expires_at, zone, true)}</p>
      {payload && !edit && (detail.kind === "email" ? <div className="space-y-1 break-words">
        {payload.prior_uncertain_send && <p role="alert">A matching send has an unconfirmed outcome. Check Gmail before you approve another send.</p>}
        <p><strong>From</strong> {payload.sender}</p><p><strong>To</strong> {payload.recipient}</p>
        {!!payload.cc?.length && <p><strong>CC</strong> {payload.cc.join(", ")}</p>}
        {!!payload.bcc?.length && <p><strong>BCC</strong> {payload.bcc.join(", ")}</p>}
        <p><strong>Subject</strong> {payload.subject}</p>
        <div className="whitespace-pre-wrap rounded border bg-surface p-2">{payload.body}</div>
      </div> : <div className="space-y-1 break-words">
        <p>Calendar {payload.calendar} · {payload.account}</p><p>{payload.title}</p>
        <p>{payload.start} to {payload.end} · {payload.timezone}</p>
        <p className="whitespace-pre-wrap">{payload.description}</p>
        {!!payload.conflicts?.length && <p role="alert">The proposed time overlaps a busy interval. Edit the time to request a new approval.</p>}
      </div>)}
      {payload && edit && <form onSubmit={revise} className="grid gap-2">
        {detail.kind === "email" ? <>
          {payload.reply_to && <label><input type="checkbox" checked={freshEmail}
            onChange={(event) => setFreshEmail(event.target.checked)} /> Send as a new email</label>}
          <label>Recipient<input className={control} name="recipient" type="email" defaultValue={payload.recipient} required readOnly={!!payload.reply_to && !freshEmail} /></label>
          <label>Subject<input className={control} name="subject" defaultValue={payload.subject} required maxLength={200} readOnly={!!payload.reply_to && !freshEmail} /></label>
        </> : <>
          <label>Title<input className={control} name="title" defaultValue={payload.title} required maxLength={200} /></label>
          <label>Start with offset<input className={control} name="start" defaultValue={payload.start} required /></label>
          <label>End with offset<input className={control} name="end" defaultValue={payload.end} required /></label>
          <label>Timezone<input className={control} name="timezone" defaultValue={payload.timezone} required /></label>
        </>}
        <label>{detail.kind === "email" ? "Email body" : "Description"}<textarea name="body" className={control} rows={5}
          defaultValue={payload.body ?? payload.description} maxLength={detail.kind === "email" ? 10000 : 4000}
          required={detail.kind === "email"} /></label>
        <Button disabled={busy || needsFreshRead}>Request fresh approval</Button>
      </form>}
      <div className="flex flex-wrap gap-2">
        {pending && !edit && <>
          <Button type="button" size="sm" disabled={busy || !!payload?.conflicts?.length}
            onClick={() => void decide("approve")}>Approve</Button>
          <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => { setEdit(true); setFreshEmail(false); }}>Edit</Button>
          <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => void decide("reject")}>Reject</Button>
          <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => void cancel()}>Cancel workflow</Button>
        </>}
        {canResume && <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => void decide("approve")}>
          {executionStatus ? "Resume workflow from saved result" : "Resume approved action"}
        </Button>}
        {detail.execution?.status === "uncertain" && <Button type="button" variant="outline" size="sm" disabled={busy || needsFreshRead}
          onClick={() => void decide("reconcile")}>Check Google for a receipt</Button>}
        <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => void load(detail.id)}>Refresh status</Button>
        <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => { setDetail(undefined); setEdit(false); }}>Close</Button>
      </div>
    </article>}
  </section>;
}
