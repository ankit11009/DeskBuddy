"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Loading, Problem } from "@/components/ui/states";
import type { CalendarDraft } from "@/features/chat/calendar-draft";
import { connections, useProfile } from "@/lib/queries";
import type { GoogleInput } from "./google-controls";

export function CalendarReview({ draft, close, request }: {
  draft: CalendarDraft; close: () => void; request: (google: GoogleInput) => void;
}) {
  const integration = useQuery(connections);
  const profile = useProfile();
  const [error, setError] = useState("");
  const account = integration.data?.items.find((item) => item.status === "active");
  const canSchedule = account?.capabilities.includes("calendar_availability") &&
    account.capabilities.includes("calendar_write");

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!account || !canSchedule || !integration.data?.writes_enabled) return;
    const data = new FormData(event.currentTarget);
    const field = (name: string) => String(data.get(name) ?? "").trim();
    const title = field("title"), day = field("day"), start = field("start"), end = field("end");
    if (!title || (day !== "today" && day !== "tomorrow") || !start || !end || start >= end) {
      setError("Enter a title, a day and an end time later than the start time.");
      return;
    }
    request({ integration_id: account.id, actions: [{
      operation: "prepare_calendar_event", title, description: field("description"), relative: { day, start, end },
    }] });
  }

  return <Dialog open onOpenChange={(open) => { if (!open) close(); }} title="Review Calendar draft"
    description="DeskBuddy checks availability first. You’ll approve the exact event before it goes on your calendar.">
    {integration.isPending || profile.isPending ? <Loading label="Checking Calendar access" /> :
      integration.isError || profile.isError ? <Problem retry={() => { void integration.refetch(); void profile.refetch(); }}>
        Could not load Calendar access or your time zone.</Problem> :
      !integration.data.enabled || !integration.data.writes_enabled ?
        <Problem>Calendar scheduling is disabled on this server. Ask the administrator to enable Google integrations and approved writes.</Problem> :
      !account || !canSchedule ? <div className="form-stack">
        <p>Grant <strong>Check availability</strong> and <strong>Create approved events</strong> in Integrations.
          Then return to chat and request your event again.</p>
        <Button asChild><Link href="/integrations">Open Integrations</Link></Button>
      </div> :
      <form className="form-stack" onSubmit={submit}>
        <p className="break-words text-sm text-muted">{account.email} · Primary calendar</p>
        <label className="field-label">Event title<input className="field" name="title" required maxLength={200} defaultValue={draft.title} /></label>
        <label className="field-label">Day<select className="field" name="day" required defaultValue={draft.day}>
          <option value="" disabled>Choose a day</option><option value="today">Today</option><option value="tomorrow">Tomorrow</option>
        </select></label>
        <div className="grid grid-cols-2 gap-3">
          <label className="field-label">Start time<input className="field" type="time" name="start" required defaultValue={draft.start} /></label>
          <label className="field-label">End time<input className="field" type="time" name="end" required defaultValue={draft.end} /></label>
        </div>
        <p className="text-sm text-muted">Times use your profile time zone, <strong>{profile.data.timezone}</strong>.{" "}
          <Link className="sub-link" href="/settings">Change time zone</Link></p>
        <label className="field-label">Description (optional)<textarea className="field" name="description" rows={2} maxLength={4000} /></label>
        {error && <Problem>{error}</Problem>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" onClick={close}>Cancel</Button>
          <Button>Request approval</Button>
        </div>
      </form>}
  </Dialog>;
}
