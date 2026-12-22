import test from "node:test";
import assert from "node:assert/strict";
import { calendarDraft } from "../src/features/chat/calendar-draft.ts";

test("calendar task requests prefill a reviewable event", () => {
  const request = 'Go to my calendar and set a task by name "Important" at 9 am for tomorrow';
  assert.deepEqual(calendarDraft(request), { title: "Important", day: "tomorrow", start: "09:00", end: "09:30" });
  assert.deepEqual(calendarDraft('Schedule “Friday at 9 am” on my calendar today at 12:15 PM for 1 hour'),
    { title: "Friday at 9 am", day: "today", start: "12:15", end: "13:15" });
  assert.deepEqual(calendarDraft("Create a calendar event called Study tomorrow from 16:00 to 17:00"),
    { title: "Study", day: "tomorrow", start: "16:00", end: "17:00" });
});

test("ambiguous inputs stay incomplete and require review", () => {
  assert.deepEqual(calendarDraft("Add to my calendar at 9"), { title: "", day: "", start: "", end: "" });
  assert.equal(calendarDraft("Schedule a calendar event today at 23:45").end, "");
  assert.equal(calendarDraft("Schedule a calendar event today at 13 pm").start, "");
  assert.equal(calendarDraft("Schedule a calendar event tomorrow at 12 am").start, "00:00");
});

test("ordinary chat, task requests, refusals and replies never authorize a calendar change", () => {
  for (const request of ["yes", "Create a task", "List my calendar events", "Show my calendar schedule", "Don't schedule a calendar event",
    "How do I add a calendar event?", 'Create a task called "Check my calendar"']) {
    assert.equal(calendarDraft(request), undefined);
  }
});
