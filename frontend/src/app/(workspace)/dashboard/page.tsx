"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDownRight, ArrowRight, ArrowUpRight, BookOpen, CalendarDays, CircleCheck, Clock3, FileUp, Mail, MessageSquare, Plus, ShieldCheck } from "lucide-react";
import { useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Empty, Loading, Problem, Status } from "@/components/ui/states";
import { useDrafts } from "@/components/layout/providers";
import { authRequest } from "@/lib/api";
import { connections, invalidate, keys, useProfile } from "@/lib/queries";

type Conversation = { id: string; title: string };
type Overview = {
  pending_tasks: number; ready_documents: number; processing_documents: number; pending_approvals: number;
  recent_conversations: (Conversation & { updated_at: string })[];
  recent_tasks: { id: string; title: string; status: string; updated_at: string }[];
  recent_runs: { id: string; conversation_id: string; title: string; mode: string; status: string; updated_at: string }[];
};

function timeOfDay(now: Date, timeZone: string) {
  const hour = Number(new Intl.DateTimeFormat("en", { hour: "numeric", hourCycle: "h23", timeZone }).format(now));
  return hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
}

export default function DashboardPage() {
  const profile = useProfile().data;
  const overview = useQuery({
    queryKey: keys.overview, queryFn: ({ signal }) => authRequest<Overview>("/overview", { signal }),
    refetchInterval: ({ state }) => !state.error && (state.data?.processing_documents ?? 0) > 0 ? 5000 : false,
  });
  const google = useQuery(connections);
  const router = useRouter();
  const queryClient = useQueryClient();
  const drafts = useDrafts();
  const [question, setQuestion] = useState("");
  const [opening, setOpening] = useState(false);
  const [error, setError] = useState("");
  const lock = useRef(false);
  const zone = profile?.timezone ?? "UTC";
  const now = new Date();
  const date = new Intl.DateTimeFormat(undefined, { weekday: "long", month: "long", day: "numeric", timeZone: zone }).format(now);
  const shortDate = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", timeZone: zone });
  const data = overview.data;
  const account = google.data?.items[0];
  const activity = [
    ...(data?.recent_tasks.map((task) => ({ ...task, type: "Task", href: "/tasks" })) ?? []),
    ...(data?.recent_runs.map((run) => ({ ...run, type: run.mode === "google" ? "Google workflow" : "Agent run", href: `/chat?conversation=${run.conversation_id}` })) ?? []),
  ].sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at)).slice(0, 6);

  async function openChat(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const prompt = question.trim();
    if (!prompt || lock.current) return;
    lock.current = true;
    setOpening(true);
    setError("");
    try {
      const conversation = await authRequest<Conversation>("/conversations", {
        method: "POST", body: JSON.stringify({ title: Array.from(prompt.replace(/\s+/g, " ")).slice(0, 64).join("") }),
      });
      drafts.set(conversation.id, prompt);
      invalidate(queryClient, "conversations", "overview");
      router.push(`/chat?conversation=${conversation.id}`);
    } catch {
      setError("Could not open the conversation. Your draft is still here.");
    } finally { lock.current = false; setOpening(false); }
  }

  const stats = [
    { icon: CircleCheck, title: "Pending tasks", value: data?.pending_tasks, href: "/tasks", hint: "View tasks" },
    { icon: BookOpen, title: "Ready documents", value: data?.ready_documents, href: "/knowledge",
      hint: data ? `${data.processing_documents} processing` : "View knowledge base" },
    { icon: ShieldCheck, title: "Pending approvals", value: data?.pending_approvals, href: "/approvals", hint: "Review approvals" },
  ];

  return <div className="overview space-y-5">
    <section className="overview-intro">
      <div><p className="overview-date"><CalendarDays size={15} aria-hidden />{date}</p>
        <h1>{timeOfDay(now, zone)}{profile?.full_name.trim() ? `, ${profile.full_name.trim().split(/\s+/)[0]}` : ""}.</h1>
        <p className="text-muted">Here’s what’s happening in your workspace.</p>
      </div>
      <Button asChild variant="outline" className="overview-new"><Link href="/chat?new=1"><Plus size={17} />New conversation</Link></Button>
    </section>

    <form className="panel overview-composer" onSubmit={openChat}>
      <label className="text-sm font-semibold" htmlFor="overview-question">Ask DeskBuddy</label>
      <textarea id="overview-question" className="field" maxLength={2000} rows={2}
        placeholder="What would you like to work on?" value={question} onChange={(event) => setQuestion(event.target.value)} />
      {error && <Problem>{error}</Problem>}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-xs text-muted">Review and send your draft in AI Workspace.</p>
        <Button disabled={!question.trim() || opening}>{opening ? "Opening…" : "Continue in workspace"}<ArrowRight size={16} /></Button>
      </div>
    </form>

    {overview.isError && <Problem retry={() => void overview.refetch()}>Could not load workspace totals.</Problem>}
    {overview.isPending ? <Loading label="Loading workspace totals" /> : data && <div className="stats-grid">
      {stats.map(({ icon: Icon, title, value, href, hint }) => <Link className="panel stat-card" href={href} key={href}>
        <div><span className="stat-icon"><Icon size={17} aria-hidden /></span><ArrowUpRight className="text-muted" size={16} aria-hidden /></div>
        <p>{title}</p><strong>{value}</strong><small>{hint}</small>
      </Link>)}
    </div>}

    <div className="overview-grid">
      <section className="panel"><header className="section-head"><h2>Recent conversations</h2><Link href="/chat" className="sub-link">Open workspace <ArrowRight size={14} /></Link></header>
        {overview.isPending ? <Loading label="Loading conversations" /> : data?.recent_conversations.length
          ? <ul className="workspace-list">{data.recent_conversations.map((item) => <li key={item.id}>
            <Link href={`/chat?conversation=${item.id}`}><span className="tile-icon"><MessageSquare size={16} /></span>
              <span className="row-label">{item.title}<small>{shortDate.format(new Date(item.updated_at))}</small></span><ArrowDownRight className="text-muted" size={15} />
            </Link>
          </li>)}</ul> : data && <Empty title="No conversations yet" description="Start a conversation to see it here." />}
      </section>
      <section className="panel"><header className="section-head"><h2>Quick actions</h2></header>
        <ul className="workspace-list">
          <li><Link href="/tasks?new=1"><span className="tile-icon"><Plus size={17} /></span><span className="row-label">Create a task</span><ArrowRight size={15} /></Link></li>
          <li><Link href="/knowledge#upload"><span className="tile-icon"><FileUp size={17} /></span><span className="row-label">Upload a document</span><ArrowRight size={15} /></Link></li>
          <li><Link href="/integrations"><span className="tile-icon"><Mail size={17} /></span>
            <span className="row-label">Google integration<small>{google.isPending ? "Checking connection…" : google.isError ? "Connection unavailable"
              : account?.status === "active" ? account.email
              : account?.status === "reconnect_required" ? "Reconnect required" : google.data?.enabled ? "Disconnected" : "Configuration required"}</small></span>
            <ArrowRight size={15} /></Link></li>
        </ul>
      </section>
    </div>
    <section className="panel"><header className="section-head"><h2>Recent activity</h2></header>
      {activity.length ? <ul className="workspace-list">{activity.map((item) => <li key={item.id}><Link href={item.href}>
        <span className="tile-icon"><Clock3 size={16} /></span><span className="row-label">{item.title}<small>{item.type} · {shortDate.format(new Date(item.updated_at))}</small></span>
        <Status value={item.status} /></Link></li>)}</ul> : data && <Empty title="No recent activity" description="Task updates and Agent runs will appear here." />}
    </section>
  </div>;
}
