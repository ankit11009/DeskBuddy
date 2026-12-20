"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Problem } from "@/components/ui/states";
import { connections, useProfile } from "@/lib/queries";

export type EmailAction = {
  operation: "send_email" | "prepare_email_reply";
  recipient?: string; subject?: string; body: string; reply_to?: string;
};
export type CalendarAction = {
  operation: "create_calendar_event" | "prepare_calendar_event";
  title: string; description: string; start?: string; end?: string; timezone?: string;
  relative?: { day: "today" | "tomorrow"; start: string; end: string };
};
export type Action = EmailAction | CalendarAction;
type Read = {
  operation: "search_emails" | "read_email" | "list_calendar_events" | "check_availability";
  query?: string; message_id?: string; start?: string; end?: string; page_token?: string;
};
export type GoogleInput = { integration_id: string; read?: Read; actions?: Action[] };

const operations = {
  search_emails: "Search Gmail", read_email: "Read email and thread", send_email: "Propose email",
  prepare_email_reply: "Prepare a reply", list_calendar_events: "List Calendar events",
  check_availability: "Check availability", prepare_calendar_event: "Propose calendar event",
} as const;
type Operation = keyof typeof operations;
const control = "field";

export function GoogleControls({ busy, start }: { busy: boolean; start: (value: GoogleInput) => void }) {
  const integration = useQuery(connections);
  const timezone = useProfile().data?.timezone ?? "UTC";
  const account = integration.data?.items.find((item) => item.status === "active");
  const [operation, setOperation] = useState<Operation>("search_emails");
  const [queued, setQueued] = useState<Action[]>([]);
  const [relative, setRelative] = useState(false);
  if (integration.isError) return <Problem retry={() => void integration.refetch()}>Could not check Google access.</Problem>;
  if (!integration.data?.enabled) return null;
  if (!account) return <Link href="/integrations" className="sub-link">Connect Google</Link>;
  const writes = integration.data.writes_enabled;
  const writing = operation === "send_email" || operation === "prepare_email_reply" || operation === "prepare_calendar_event";
  const allowed = (op: Operation) => {
    const permissions: Record<Operation, string[]> = {
      search_emails: ["gmail_read"], read_email: ["gmail_read"], send_email: ["gmail_send"],
      prepare_email_reply: ["gmail_send", "gmail_read"], list_calendar_events: ["calendar_read"],
      check_availability: ["calendar_availability"], prepare_calendar_event: ["calendar_availability", "calendar_write"],
    };
    return permissions[op].every((value) => account.capabilities.includes(value)) &&
      (writes || !["send_email", "prepare_email_reply", "prepare_calendar_event"].includes(op));
  };
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!account || busy || !allowed(operation)) return;
    const form = event.currentTarget;
    const data = new FormData(form);
    const value = (key: string) => String(data.get(key) ?? "").trim();
    let action: Action | undefined;
    let read: Read | undefined;
    const more = (event.nativeEvent as SubmitEvent).submitter?.getAttribute("value") === "queue";
    if (operation === "send_email") {
      action = { operation, recipient: value("recipient"), subject: value("subject"), body: value("body") };
    } else if (operation === "prepare_email_reply") {
      action = { operation, reply_to: value("id"), body: value("body") };
    } else if (operation === "prepare_calendar_event") {
      action = { operation, title: value("title"), description: value("body"),
        ...(relative ? { relative: { day: value("day") === "tomorrow" ? "tomorrow" : "today",
          start: value("start"), end: value("end") } }
          : { start: value("start"), end: value("end"), timezone: value("timezone") }) };
    } else if (operation === "search_emails") {
      read = { operation, query: value("query"), page_token: value("page") || undefined };
    } else if (operation === "read_email") {
      read = { operation, message_id: value("id") };
    } else {
      read = { operation, start: value("start"), end: value("end"), page_token: value("page") || undefined };
    }
    if (action && more) {
      setQueued((items) => [...items, action]);
      form.reset();
      return;
    }
    if (action || !queued.length) {
      start({ integration_id: account.id, ...(action ? { actions: [...queued, action] } : { read }) });
      setQueued([]);
    }
  }
  return <details className="panel p-3">
    <summary className="cursor-pointer font-medium">Google tools</summary>
    <p className="py-2 text-sm">{account.email} · Processed locally in DeskBuddy</p>
    <form onSubmit={submit} className="grid gap-3">
      <label>Operation<select className={control} value={operation} disabled={busy}
        onChange={(event) => setOperation(event.target.value as Operation)}>
        {Object.entries(operations).map(([op, label]) => <option key={op} value={op} disabled={!allowed(op as Operation)}>{label}</option>)}
      </select></label>
      {operation === "search_emails" && <label>Gmail search<input name="query" className={control} required maxLength={300} /></label>}
      {(operation === "search_emails" || operation === "list_calendar_events") &&
        <label>Page token (optional)<input className={control} name="page" maxLength={1024} /></label>}
      {(operation === "read_email" || operation === "prepare_email_reply") &&
        <label>Gmail message ID<input name="id" className={control} required maxLength={128} /></label>}
      {operation === "send_email" && <>
        <label>Recipient<input type="email" name="recipient" className={control} required /></label>
        <label>Subject<input name="subject" className={control} required maxLength={200} /></label></>}
      {operation === "prepare_calendar_event" && <>
        <label>Title<input name="title" className={control} required maxLength={200} /></label>
        <label><input type="checkbox" className="mr-2" checked={relative}
          onChange={(event) => setRelative(event.target.checked)} /> Use today or tomorrow in my profile timezone</label>
        {relative ? <>
          <label>Day<select name="day" className={control}><option value="today">Today</option><option value="tomorrow">Tomorrow</option></select></label>
          <label>Start time<input className={control} name="start" type="time" required /></label>
          <label>End time<input className={control} name="end" type="time" required /></label>
        </> : <label>Timezone<input key={timezone} name="timezone" className={control} required defaultValue={timezone} /></label>}
      </>}
      {((operation === "prepare_calendar_event" && !relative) || operation === "list_calendar_events" || operation === "check_availability") && <>
        <label>Start with offset<input className={control} name="start" placeholder="2026-12-19T09:00:00+05:30" required /></label>
        <label>End with offset<input className={control} name="end" placeholder="2026-12-19T10:00:00+05:30" required /></label></>}
      {writing && <label>{operation === "prepare_calendar_event" ? "Description" : "Email body"}
        <textarea className={control} name="body" rows={4} required={operation !== "prepare_calendar_event"}
          maxLength={operation === "prepare_calendar_event" ? 4000 : 10000} /></label>}
      {queued.length > 0 && <p role="status">{queued.length} action(s) queued
        <button className="ml-4 underline" type="button" onClick={() => setQueued([])}>Clear queue</button></p>}
      <div className="flex flex-wrap gap-2">
        <Button size="sm" disabled={busy || !allowed(operation) || (!writing && Boolean(queued.length))}>
          {writing ? "Request approval" : "Run Google search"}
        </Button>
        {writing && queued.length < 2 && <Button size="sm" variant="outline" value="queue"
          disabled={busy || !allowed(operation)}>Queue another action</Button>}
      </div>
    </form>
  </details>;
}
