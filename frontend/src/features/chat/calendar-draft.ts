// Suggestions for a user-reviewed draft only. Never interpret chat text as approval.
export type CalendarDraft = { title: string; day: string; start: string; end: string };

function clock(minutes: number) {
  return [Math.floor(minutes / 60), minutes % 60].map((n) => String(n).padStart(2, "0")).join(":");
}

function minutesOfDay(value: string) {
  const match = /^(\d{1,2})(?::([0-5]\d))?\s*(am|pm)?$/i.exec(value.trim());
  if (!match) return;
  let hour = Number(match[1]);
  if (match[3]) {
    if (hour < 1 || hour > 12) return;
    hour = hour % 12 + (match[3].toLowerCase() === "pm" ? 12 : 0);
  } else if (hour > 23 || !match[2]) return;
  return hour * 60 + Number(match[2] ?? 0);
}

export function calendarDraft(text: string): CalendarDraft | undefined {
  const quoted = /["“]([^"”\r\n]+)["”]/.exec(text);
  const request = quoted ? text.replace(quoted[0], " ") : text;
  if (!/\bcalendar\b/i.test(request) ||
      !/\b(add|put|set|schedule|book|create|plan)\b/i.test(request) ||
      /\b(don't|don’t|not|never|cancel|delete|remove|explain|how (?:do|to|can))\b/i.test(request) ||
      /^\s*(?:what|when|why|where|show|list|read|check|find)\b/i.test(request)) return;

  const days = [...request.matchAll(/\b(today|tomorrow)\b/gi)];
  const day = days.length === 1 ? days[0][1].toLowerCase() : "";
  const times = [...request.matchAll(/\b\d{1,2}(?::\d{2}\s*(?:am|pm)?|\s*(?:am|pm))\b/gi)];
  const start = times.length <= 2 && times[0] ? minutesOfDay(times[0][0]) : undefined;
  const duration = /\bfor\s+(\d{1,3})\s*(hours?|hrs?|minutes?|mins?)\b/i.exec(request);
  const length = duration ? Number(duration[1]) * (/^h/i.test(duration[2]) ? 60 : 1) : 30;
  const end = times[1] ? minutesOfDay(times[1][0]) : start === undefined ? undefined : start + length;
  const named = /\b(?:named|called|titled|by (?:the )?name)\s+(.+?)(?=\s+(?:at|for|today|tomorrow|on|from)\b|$)/i.exec(request);
  return {
    title: (quoted?.[1] ?? named?.[1] ?? "").trim(),
    day, start: start === undefined ? "" : clock(start),
    end: start !== undefined && end !== undefined && end > start && end < 1440 ? clock(end) : "",
  };
}
