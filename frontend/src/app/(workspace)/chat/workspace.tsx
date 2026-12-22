"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Ellipsis, MessageSquare, PanelLeft, PanelRight, Pencil, Plus, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Button } from "@/components/ui/button";
import { Confirm } from "@/components/ui/confirm";
import { Dialog } from "@/components/ui/dialog";
import { Empty, Loading, Problem, Status } from "@/components/ui/states";
import { useDrafts } from "@/components/layout/providers";
import { Composer, type ChatConfig, type ChatMode, type ReadyDocument } from "@/features/chat/composer";
import { invalidate, keys } from "@/lib/queries";
import { type FormEvent, useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { ApiError, authFetch, authRequest, sessionEpoch } from "@/lib/api";
import { isEventStream, readEvents } from "@/lib/sse";
import { type Citation, type Message, MessageCard } from "./message";
import { AgentControls, approvedAction } from "./agent-controls";
import { calendarDraft } from "@/features/chat/calendar-draft";
import { CalendarReview } from "./calendar-review";
import { GoogleControls, type GoogleInput } from "./google-controls";
import { ApprovalCards } from "../approvals/cards";

type Conversation = { id: string; title: string };
type Submission = {
  client_request_id: string;
  message: string;
  mode: ChatMode;
  document_ids: string[];
  consent_to_external_provider: boolean;
  agent_action?: ReturnType<typeof approvedAction>;
  use_memory?: boolean;
  google?: GoogleInput;
};
type ToolProgress = { id: string; name: string; status: string; reference?: string; code?: string; memoryIds?: string[] };
type ToolReceipt = {
  call_id: string; name: string; status: string;
  safe_result: { task_id?: string; memory_id?: string; memory_ids?: string[]; code?: string };
};
const recoverableActions = new Set(["create_task", "update_task", "save_memory"]);
const historyPageSize = 40;
const compactContextQuery = "(max-width:1160px)";

function subscribeToContextLayout(notify: () => void) {
  const viewport = window.matchMedia(compactContextQuery);
  viewport.addEventListener("change", notify);
  return () => viewport.removeEventListener("change", notify);
}

function usesContextDrawer() {
  return window.matchMedia(compactContextQuery).matches;
}

const errors: Record<string, string> = {
  provider_not_configured: "Ask the administrator to configure the Groq key and model.",
  provider_credentials: "Groq rejected the configured credentials.",
  provider_rate_limit: "The provider is busy. Try again shortly.",
  provider_timeout: "Generation timed out.",
  conversation_busy: "This conversation already has a generation in progress.",
  duplicate_chat_request: "This request was already received. The conversation has been refreshed.",
  external_consent_required: "Confirm that this message may be sent to Groq.",
  chat_rate_limit: "You’ve reached the chat request limit. Try again shortly.",
  active_run_limit: "You have too many active conversations. Stop one and try again.",
  context_budget_exceeded: "This conversation input exceeds the context budget.",
  query_embedding_unavailable: "The local embedding model is unavailable. Try again shortly.",
  keyword_search_unavailable: "Keyword search is temporarily unavailable.",
  document_not_found: "One of the selected documents is unavailable.",
  run_interrupted: "The connection ended before generation finished.",
  run_status_unconfirmed: "The final status could not be confirmed. Check the saved conversation.",
  chat_capacity: "The chat service is busy. Try again shortly.",
  provider_model_unavailable: "Groq could not find the configured model. Check the server’s model setting.",
  provider_unavailable: "Groq is unavailable. Try again shortly.",
  provider_incomplete: "The model stopped before completing its answer. Try a shorter request.",
  provider_model_unsupported: "This model uses features that are unavailable in chat.",
  provider_configuration_unsafe: "The provider configuration could not be used.",
  agent_checkpoint_unavailable: "Agent checkpoints are unavailable. Ask the administrator to run checkpoint setup.",
  agent_tool_limit: "The agent reached its tool call limit.",
  agent_context_budget: "The agent ran out of context. Try a shorter request or a new conversation.",
  agent_model_or_tool_request_unsupported: "The model could not handle this tool request. Try a simpler question or a direct action.",
  google_writes_disabled: "The server has disabled Google changes. Ask the administrator to enable approved writes.",
  google_scope_missing: "Grant the required Google permissions in Integrations and try again.",
  google_reconnect_required: "Reconnect the Google account in Integrations.",
  google_permission_denied: "Google denied access. Check your granted permissions and whether the Calendar API is enabled.",
  google_timeout: "Google timed out. Check Approvals before requesting another action.",
  calendar_timezone_ambiguous: "This time is ambiguous or unavailable. Use Google tools with explicit UTC offsets.",
  calendar_availability_unavailable: "Could not check the calendar. Review availability access in Integrations.",
  calendar_range_invalid: "Choose a shorter event or calendar range.",
  agent_model_limit: "The agent reached its model call limit.",
  agent_step_limit: "The agent reached its step limit.",
  agent_recursion_limit: "The agent reached its graph limit.",
  agent_timeout: "The agent ran out of time.",
  agent_memory_changed: "A saved preference changed during this run. Send a new request to try again.",
  memory_content_ineligible: "That information cannot be saved as a preference.",
  agent_recovery_unavailable: "No committed action receipt can be recovered for this run.",
};

function explain(code?: string) {
  return errors[code ?? ""] ?? "Chat could not finish. Try again.";
}

export default function ChatWorkspace() {
  const params = useSearchParams();
  const router = useRouter();
  const requestedConversation = params.get("conversation");
  const autoNew = params.get("new") === "1";
  const compactContext = useSyncExternalStore(subscribeToContextLayout, usesContextDrawer, () => false);
  const initialConversation = useRef(requestedConversation);
  const handledRoute = useRef(requestedConversation);
  const lastMessage = useRef<HTMLDivElement>(null);
  const scrollOnStream = useRef(true);
  const client = useQueryClient();
  const drafts = useDrafts();
  const [config, setConfig] = useState<ChatConfig>();
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [conversationId, setConversationId] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState(false);
  const [moreHistory, setMoreHistory] = useState(false);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [title, setTitle] = useState("");
  const [editor, setEditor] = useState<"create" | "rename">();
  const [conversationDrawer, setConversationDrawer] = useState(false);
  const [contextOpen, setContextOpen] = useState(false);
  const [desktopContext, setDesktopContext] = useState(true);
  const [loadRevision, setLoadRevision] = useState(0);
  const [draft, setDraft] = useState("");
  const [askInstead, setAskInstead] = useState(false);
  function updateDraft(value: string) {
    setAskInstead(false);
    setDraft(value);
    if (conversationId) drafts.set(conversationId, value);
  }
  const [mode, setMode] = useState<ChatMode>("general");
  const [tool, setTool] = useState("");
  const [reviewCalendar, setReviewCalendar] = useState(false);
  const calendar = mode === "knowledge" || askInstead ? undefined : calendarDraft(draft);
  const localAction = calendar ? "calendar" : mode === "agent" && tool ? "internal" : undefined;
  const [progress, setProgress] = useState<ToolProgress[]>([]);
  const [agentRevision, setAgentRevision] = useState(0);
  const [recovery, setRecovery] = useState<string>();
  const [filters, setFilters] = useState<string[]>([]);
  const [consent, setConsent] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [reviewAvailable, setReviewAvailable] = useState(false);
  const [provisional, setProvisional] = useState("");
  const [busy, setBusy] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [canStop, setCanStop] = useState(false);
  const [retry, setRetry] = useState<{ submission: Submission; fresh: boolean }>();
  const [pending, setPending] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [historyRevision, setHistoryRevision] = useState(0);
  const [loadedConfig, setLoadedConfig] = useState(false);
  const [loadingIdentity, setLoadingIdentity] = useState(true);
  const lock = useRef(false);
  const currentStream = useRef<AbortController | null>(null);
  const historyRequest = useRef<AbortController | null>(null);
  const runId = useRef<string | null>(null);
  const stopRequested = useRef(false);
  const ready = useQuery({
    queryKey: [...keys.documents, "ready-picker"],
    enabled: Boolean(conversationId) && mode !== "general",
    queryFn: ({ signal }) => authRequest<{ items: ReadyDocument[] }>("/documents?status=ready&limit=100", { signal }),
  });
  const documents = ready.data?.items ?? [];
  const unavailableFilter = mode !== "general" && Boolean(ready.data) &&
    filters.some((id) => !documents.some((document) => document.id === id));

  useEffect(() => {
    const controller = new AbortController();
    const options = { signal: controller.signal };
    Promise.all([
      authRequest<Conversation[]>("/conversations?limit=100", options),
      authRequest<ChatConfig>("/chat/config", options),
    ]).then(async ([items, settings]) => {
      const wanted = initialConversation.current;
      if (wanted && !items.some(({ id }) => id === wanted) && /^[0-9a-f-]{36}$/i.test(wanted)) {
        const owned = await authRequest<Conversation>(`/conversations/${wanted}`, options).catch(() => null);
        if (owned) items.unshift(owned);
      }
      if (controller.signal.aborted) return;
      setConversations(items);
      const selected = items.find(({ id }) => id === wanted) ?? items[0];
      setConversationId(selected?.id ?? "");
      setDraft(selected ? drafts.get(selected.id) ?? "" : "");
      setHistoryLoading(Boolean(items.length));
      setConfig(settings);
      setLoadedConfig(true);
    }).catch(() => {
      if (!controller.signal.aborted) setError("Could not load the AI Workspace.");
    }).finally(() => {
      if (!controller.signal.aborted) setLoadingIdentity(false);
    });
    return () => {
      controller.abort();
      currentStream.current?.abort();
    };
  }, [drafts, loadRevision]);

  useEffect(() => {
    if (!conversationId) return;
    const controller = new AbortController();
    historyRequest.current = controller;
    authRequest<Message[]>(`/conversations/${conversationId}/messages?limit=${historyPageSize}&newest=true`, {
      signal: controller.signal,
    }).then((items) => {
      if (!controller.signal.aborted) {
        setHistoryError(false);
        const newest = items.reverse();
        setMessages((previous) => {
          if (newest.length < historyPageSize || previous.length < historyPageSize) return newest;
          const overlap = previous.findIndex((message) => message.id === newest[0].id);
          return overlap < 0 ? newest : [...previous.slice(0, overlap), ...newest];
        });
        if (scrollOnStream.current) requestAnimationFrame(() => lastMessage.current?.scrollIntoView({ block: "nearest" }));
        setMoreHistory(items.length === historyPageSize);
      }
    }).catch(() => {
      if (!controller.signal.aborted) setHistoryError(true);
    }).finally(() => {
      if (historyRequest.current === controller) historyRequest.current = null;
      if (!controller.signal.aborted) setHistoryLoading(false);
    });
    return () => controller.abort();
  }, [conversationId, historyRevision]);

  const choose = useCallback((id: string) => {
    if (id === conversationId) {
      setConversationDrawer(false);
      return;
    }
    historyRequest.current?.abort();
    scrollOnStream.current = true;
    setConversationId(id);
    setTool("");
    setAskInstead(false);
    setReviewCalendar(false);
    setDraft(drafts.get(id) ?? "");
    setConversationDrawer(false);
    setNotice("");
    setReviewAvailable(false);
    setConsent(false);
    setMessages([]);
    setHistoryError(false);
    setMoreHistory(false);
    setHistoryLoading(Boolean(id));
    setRetry(undefined);
    setConfirmDelete(false);
    setError("");
    setProgress([]);
    setRecovery(undefined);
  }, [conversationId, drafts]);

  useEffect(() => {
    if (!requestedConversation || requestedConversation === handledRoute.current || lock.current || !loadedConfig) return;
    handledRoute.current = requestedConversation;
    const controller = new AbortController();
    async function selectRequested() {
      const requested = requestedConversation!;
      if (!/^[0-9a-f-]{36}$/i.test(requested)) return;
      const item = conversations.find(({ id }) => id === requested) ?? await authRequest<Conversation>(
        `/conversations/${requested}`, { signal: controller.signal },
      ).catch(() => null);
      if (!item || controller.signal.aborted || lock.current) return;
      setConversations((items) => items.some(({ id }) => id === item.id) ? items : [item, ...items]);
      choose(item.id);
    }
    void selectRequested();
    return () => controller.abort();
  }, [requestedConversation, choose, conversations, loadedConfig, busy]);

  useEffect(() => {
    if (scrollOnStream.current) lastMessage.current?.scrollIntoView({ block: "nearest" });
  }, [pending, provisional, notice, error, messages.length]);

  function refreshHistory() {
    historyRequest.current?.abort();
    setHistoryError(false);
    setHistoryLoading(true);
    setHistoryRevision((value) => value + 1);
  }

  async function loadOlder() {
    if (!moreHistory || lock.current) return;
    lock.current = true;
    setLoadingOlder(true);
    try {
      const items = await authRequest<Message[]>(
        `/conversations/${conversationId}/messages?limit=${historyPageSize}&offset=${messages.length}&newest=true`,
      );
      setMessages((previous) => {
        const existing = new Set(previous.map((message) => message.id));
        return [...items.reverse().filter((message) => !existing.has(message.id)), ...previous];
      });
      setMoreHistory(items.length === historyPageSize);
    } catch {
      setError("Could not load earlier messages.");
    } finally {
      setLoadingOlder(false);
      lock.current = false;
    }
  }

  async function edit(action: "create" | "rename" | "delete", event?: FormEvent) {
    event?.preventDefault();
    if (lock.current) return;
    const name = title.trim();
    if (action !== "delete" && !name) return;
    lock.current = true;
    setBusy(true);
    setError("");
    try {
      if (action === "delete") {
        await authRequest<void>(`/conversations/${conversationId}`, { method: "DELETE" });
        const remaining = conversations.filter((item) => item.id !== conversationId);
        setConversations(remaining);
        drafts.delete(conversationId);
        choose(remaining[0]?.id ?? "");
      } else {
        const created = await authRequest<Conversation>(
          action === "create" ? "/conversations" : `/conversations/${conversationId}`,
          { method: action === "create" ? "POST" : "PATCH", body: JSON.stringify({ title: name }) },
        );
        setConversations((items) => action === "create"
          ? [created, ...items] : items.map((item) => item.id === created.id ? created : item));
        if (action === "create") choose(created.id);
        setTitle("");
        setEditor(undefined);
        if (autoNew) router.replace("/chat");
      }
      invalidate(client, "conversations", "overview");
    } catch {
      setError("Could not update the conversation.");
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }

  async function send(submission: Submission, fromCalendarDraft = false) {
    if (lock.current || historyLoading || !conversationId) return;
    const requestEpoch = sessionEpoch();
    if (config?.external && !submission.google && !submission.agent_action && !submission.consent_to_external_provider) {
      setError(explain("external_consent_required"));
      return;
    }
    lock.current = true;
    stopRequested.current = false;
    scrollOnStream.current = true;
    const controller = new AbortController();
    const headerDeadline = new AbortController();
    const headerTimer = setTimeout(() => headerDeadline.abort(), 30_000);
    currentStream.current = controller;
    setBusy(true);
    setError("");
    setNotice("");
    setReviewAvailable(false);
    setProgress([]);
    setRecovery(undefined);
    setCanStop(true);
    setRetry(undefined);
    setPending(submission.message);
    setProvisional("");
    let terminal = false;
    let succeeded = false;
    let committedFromStream = false;
    let userMessageId: string | null = null;
    let failureCode: string | undefined;
    let provisionalText = "";
    let pendingFrame: number | undefined;
    let citations: Citation[] = [];
    try {
      const response = await authFetch(`/conversations/${conversationId}/chat`, {
        method: "POST", body: JSON.stringify({ ...submission, action_only: Boolean(submission.agent_action) }),
        signal: AbortSignal.any([controller.signal, headerDeadline.signal]),
      });
      clearTimeout(headerTimer);
      if (!response.body || !isEventStream(response.headers.get("content-type"))) {
        throw new Error("No event stream");
      }
      await readEvents(response.body, ({ name, data }) => {
        if (requestEpoch !== sessionEpoch()) return false;
        if (!data || typeof data !== "object") throw new Error("Malformed event");
        const payload = data as {
          run_id?: string; user_message_id?: string; message_id?: string; text?: string; content?: string;
          sources?: Citation[]; code?: string; degraded?: boolean;
          name?: string; status?: string; call_id?: string; task_id?: string; memory_id?: string; memory_ids?: unknown;
        };
        if (name === "start") {
          if (runId.current || typeof payload.run_id !== "string" ||
              typeof payload.user_message_id !== "string") throw new Error("Malformed start event");
          runId.current = payload.run_id;
          userMessageId = payload.user_message_id;
        }
        if (!runId.current) throw new Error("Missing start event");
        if ((name === "tool_start" || name === "tool_result") && typeof payload.name === "string") {
          const update = {
            id: payload.call_id ?? payload.name,
            name: payload.name,
            status: name === "tool_start" ? "started" : payload.status ?? "outcome unconfirmed",
            reference: payload.task_id ?? payload.memory_id,
            memoryIds: payload.name === "retrieve_memory" && Array.isArray(payload.memory_ids)
              ? payload.memory_ids.filter((id): id is string => typeof id === "string" && /^[0-9a-f-]{36}$/i.test(id)).slice(0, 10)
              : undefined,
            code: typeof payload.code === "string" ? payload.code : undefined,
          };
          setProgress((items) => items.some((item) => item.id === update.id)
            ? items.map((item) => item.id === update.id ? update : item)
            : [...items.slice(-31), update]);
        }
        if (name === "retrieval" && payload.degraded) setNotice("Reranking was unavailable. Used hybrid results.");
        if (name === "delta") {
          if (typeof payload.text !== "string") throw new Error("Malformed delta event");
          if (provisionalText.length + payload.text.length > 131_072) throw new Error("Answer exceeds stream limit");
          provisionalText += payload.text;
          if (pendingFrame === undefined) {
            pendingFrame = requestAnimationFrame(() => {
              pendingFrame = undefined;
              setProvisional(provisionalText);
            });
          }
        }
        if (name === "sources") {
          if (!Array.isArray(payload.sources) || payload.sources.some((source) =>
            !source || typeof source.chunk_id !== "string" || typeof source.source_id !== "string" ||
            typeof source.filename !== "string" || typeof source.excerpt !== "string" ||
            (source.page_number !== null && typeof source.page_number !== "number"))) {
            throw new Error("Malformed sources event");
          }
          citations = payload.sources;
        }
        if (name === "done") {
          const { message_id, content } = payload;
          if (typeof message_id !== "string" || typeof content !== "string" ||
              !content || payload.run_id !== runId.current || !userMessageId) {
            throw new Error("Malformed done event");
          }
          terminal = true;
          succeeded = true;
          committedFromStream = true;
          historyRequest.current?.abort();
          setHistoryLoading(false);
          const reply: Message[] = [{
            id: userMessageId, role: "user", content: submission.message,
          }, {
            id: message_id, role: "assistant", content,
            chat_mode: submission.google ? "google" : submission.mode, sources: citations,
          }];
          setMessages((items) => [...items.filter((item) => !reply.some((entry) => entry.id === item.id)), ...reply]);
        }
        if (name === "cancelled") {
          terminal = true;
          setNotice("Generation stopped.");
        }
        if (name === "approval_required") {
          terminal = true;
          if (fromCalendarDraft) updateDraft("");
          setNotice("Review the proposed Google action.");
          setReviewAvailable(true);
          invalidate(client, "approvals");
        }
        if (name === "error") {
          terminal = true;
          failureCode = typeof payload.code === "string" ? payload.code : "run_interrupted";
        }
        if (terminal) {
          if (pendingFrame !== undefined) cancelAnimationFrame(pendingFrame);
          setPending("");
          setProvisional("");
          return false;
        }
      });
      if (!terminal) throw new Error("Incomplete stream");
    } catch (cause) {
      if (controller.signal.aborted && stopRequested.current) {
        setNotice("Stream closed. Checking for a saved response.");
      } else if (!(controller.signal.aborted)) {
        failureCode = cause instanceof ApiError ? cause.code ?? "run_interrupted" : "run_interrupted";
        if (failureCode === "duplicate_chat_request" && cause instanceof ApiError) {
          runId.current = cause.runId ?? null;
        }
      }
    } finally {
      clearTimeout(headerTimer);
      if (pendingFrame !== undefined) cancelAnimationFrame(pendingFrame);
      setProgress((items) => items.map((item) => item.status === "started"
        ? { ...item, status: "outcome unconfirmed" } : item));
      const ownedRun = runId.current;
      const receipts = requestEpoch === sessionEpoch() && !succeeded && ownedRun && submission.mode === "agent" && !submission.google && !controller.signal.aborted
        ? await authRequest<ToolReceipt[]>(`/runs/${ownedRun}/tools`, {
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(5000)]),
        }).catch(() => []) : [];
      if (receipts.length) {
        const saved = new Map(receipts.map((row) => [row.call_id, {
          id: row.call_id, name: row.name, status: row.status,
          reference: row.safe_result.task_id ?? row.safe_result.memory_id,
          code: row.safe_result.code,
          memoryIds: row.safe_result.memory_ids?.slice(0, 10),
        }]));
        setProgress((items) => [
          ...items.map((item) => saved.get(item.id) ?? item),
          ...[...saved.values()].filter((item) => !items.some(({ id }) => id === item.id)),
        ]);
      }
      if (requestEpoch === sessionEpoch() && failureCode && !controller.signal.aborted) {
        setError(explain(failureCode));
        const state = ownedRun && await authRequest<{ status: string }>(
          `/runs/${ownedRun}`, { signal: AbortSignal.any([controller.signal, AbortSignal.timeout(5000)]) },
        ).catch(() => null);
        if (state && state.status === "completed") {
          setError("");
          setNotice("The response was saved.");
          succeeded = true;
        } else if (!(state && state.status === "cancelled")) {
          if (state && (state.status === "interrupted" || state.status === "failed")
              && ownedRun && submission.mode === "agent") {
            if (receipts.some((item) => item.status === "succeeded" && recoverableActions.has(item.name))) {
              setRecovery(ownedRun);
            }
          }
          // A newly admitted run would have a new side-effect key. Require a new confirmation.
          const fresh = Boolean(state && (state.status === "failed" || state.status === "interrupted"));
          if (submission.mode !== "agent" && !submission.google) {
            setRetry({ submission, fresh });
          }
        }
      }
      if (requestEpoch === sessionEpoch()) {
        if (succeeded && !submission.google) updateDraft("");
        invalidate(client, "overview");
        if (submission.mode === "agent") invalidate(client, "tasks", "memory", "approvals");
        if (!committedFromStream) refreshHistory();
      }
      if (config?.external) setConsent(false);
      if (submission.mode === "agent") {
        setTool("");
        setAgentRevision((revision) => revision + 1);
      }
      setPending("");
      setProvisional("");
      setCanStop(false);
      setStopping(false);
      setBusy(false);
      currentStream.current = null;
      runId.current = null;
      lock.current = false;
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!draft.trim() || lock.current || (!localAction && unavailableFilter)) return;
    if (calendar) {
      setReviewCalendar(true);
      return;
    }
    const form = new FormData(event.currentTarget);
    let action: ReturnType<typeof approvedAction>;
    try { action = mode === "agent" ? approvedAction(form) : undefined; }
    catch { setError("Confirm the exact action before sending."); return; }
    void send({
      client_request_id: crypto.randomUUID(), message: draft.trim(), mode,
      document_ids: mode !== "general" && !action ? filters : [], consent_to_external_provider: !action && consent,
      agent_action: action, use_memory: !action && mode === "agent" && form.get("agent_memory") === "on",
    });
  }

  async function recover() {
    if (!recovery || lock.current) return;
    lock.current = true;
    setBusy(true);
    try {
      await authRequest(`/runs/${recovery}/resume`, { method: "POST", signal: AbortSignal.timeout(7000) });
      setNotice("The committed action receipt was recovered.");
      setError("");
      setRecovery(undefined);
      setRetry(undefined);
      refreshHistory();
    } catch (cause) {
      setError(explain(cause instanceof ApiError ? cause.code : undefined));
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }

  async function stop() {
    setStopping(true);
    const id = runId.current;
    if (!id) {
      stopRequested.current = true;
      currentStream.current?.abort();
      return;
    }
    try {
      await authRequest(`/runs/${id}/cancel`, { method: "POST", signal: AbortSignal.timeout(7000) });
    } catch {
      if (runId.current === id) {
        setStopping(false);
        setError("Could not confirm that generation stopped. Try again.");
      }
    }
  }

  const selected = conversations.find((item) => item.id === conversationId);
  const copy = useCallback(async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setNotice("Copied to clipboard.");
    } catch {
      setNotice("Could not copy to clipboard.");
    }
  }, []);

  const conversationList = <nav aria-label="Conversations" className="chat-conversation-list">
    {conversations.map((item) => <button type="button" key={item.id} disabled={busy || loadingOlder}
      aria-current={item.id === conversationId ? "page" : undefined}
      onClick={() => { if (!lock.current) { choose(item.id); if (requestedConversation) router.replace("/chat"); } }}>
      <MessageSquare size={15} aria-hidden /><span>{item.title}</span>
    </button>)}
    {!conversations.length && <p className="px-2 py-3 text-xs text-muted">No conversations yet.</p>}
  </nav>;

  const newConversation = () => {
    setConversationDrawer(false);
    setTitle("");
    setEditor("create");
  };
  const closeEditor = () => {
    setEditor(undefined);
    setTitle("");
    if (autoNew) router.replace("/chat");
  };
  const approvalChanged = () => {
    setReviewAvailable(false);
    setNotice("");
    refreshHistory();
  };
  const openApprovals = () => {
    if (compactContext) setContextOpen(true);
    else setDesktopContext(true);
  };
  const activity = (name: string, status: string) => ({
    search_knowledge: status === "started" ? "Searching knowledge" : "Knowledge search",
    retrieve_memory: status === "started" ? "Retrieving memory" : "Memory retrieval",
    create_task: "Create task", update_task: "Update task", save_memory: "Save memory",
    calendar_availability: "Check availability",
  })[name] ?? name.replaceAll("_", " ");

  const actionsPanel = selected && <div className="chat-context-items">
    {progress.length > 0 && <section className="panel p-3" aria-label="Agent activity">
      <h3 className="mb-2 text-sm font-semibold">Agent activity</h3>
      <ol className="space-y-2 text-xs" aria-live="polite">
        {progress.map((event) => <li key={event.id}>
          <div className="flex flex-wrap items-center justify-between gap-1"><span>{activity(event.name, event.status)}</span><Status value={event.status} /></div>
          {event.reference && <Link className="sub-link" href={event.name.includes("task") ? "/tasks" : "/memory"}>View saved item</Link>}
          {!!event.memoryIds?.length && <ul className="mt-1 grid gap-1" aria-label="Relevant saved preferences">
            {event.memoryIds.map((id, index) => <li key={id}><Link className="sub-link" href={`/memory?memory=${encodeURIComponent(id)}`}>
              View {event.memoryIds?.length === 1 ? "saved preference" : `saved preference ${index + 1}`}
            </Link></li>)}
          </ul>}
          {event.code && <span className="block text-muted">{event.code.replaceAll("_", " ")}</span>}
        </li>)}
      </ol>
    </section>}
    <ApprovalCards key={`approvals-${conversationId}`} conversation={conversationId} onChange={approvalChanged} />
    <GoogleControls key={`google-${conversationId}`} busy={busy} start={(google) => void send({
      client_request_id: crypto.randomUUID(), mode: "agent", message: google.read
        ? google.read.operation.replaceAll("_", " ") : "Review proposed Google actions",
      document_ids: [], consent_to_external_provider: false, google,
    })} />
  </div>;

  if (loadingIdentity) return <div className="p-4"><Loading label="Loading AI Workspace" /></div>;
  if (!loadedConfig) return <div className="p-4"><Problem retry={() => { setLoadingIdentity(true); setLoadRevision((n) => n + 1); }}>{error}</Problem></div>;

  return <div className={`chat-grid${desktopContext ? "" : " chat-context-collapsed"}`}>
    <aside className="chat-conversations">
      <div className="chat-panel-heading"><h2>Conversations</h2>
        <Button variant="ghost" size="icon" aria-label="New conversation" onClick={newConversation} disabled={busy}><Plus size={16} /></Button>
      </div>
      {conversationList}
    </aside>
    <section className="chat-main" aria-label="AI Workspace">
      <header className="chat-header">
        <div className="flex min-w-0 items-center gap-2">
          <Button className="chat-mobile-control" variant="outline" size="icon" aria-label="Open conversations"
            onClick={() => setConversationDrawer(true)}><PanelLeft size={17} /></Button>
          <h1 className="truncate text-base font-semibold">{selected?.title ?? "Start a conversation"}</h1>
        </div>
        <div className="flex flex-none items-center gap-1">
          {selected && <details className="chat-menu">
            <summary className="ui-button ui-ghost ui-icon" aria-label="Conversation options"><Ellipsis size={18} /></summary>
            <div className="menu-panel">
              <Button type="button" variant="ghost" size="sm" disabled={busy} onClick={() => { setTitle(selected.title); setEditor("rename"); }}>
                <Pencil size={14} /> Rename
              </Button>
              <Button type="button" variant="ghost" size="sm" disabled={busy} onClick={() => setConfirmDelete(true)}>
                <Trash2 size={14} /> Delete conversation
              </Button>
            </div>
          </details>}
          <Button className="chat-context-drawer-button" variant="outline" size="icon" aria-label="Open context and approvals"
            onClick={() => setContextOpen(true)}><PanelRight size={17} /></Button>
          <Button className="chat-context-desktop-button" variant="outline" size="icon" aria-label={desktopContext ? "Collapse context" : "Expand context"}
            aria-expanded={desktopContext} onClick={() => setDesktopContext((open) => !open)}><PanelRight size={17} /></Button>
        </div>
      </header>
      <div className="chat-history" onScroll={(event) => {
        const pane = event.currentTarget;
        scrollOnStream.current = pane.scrollHeight - pane.scrollTop - pane.clientHeight < 100;
      }}>
        <div className="chat-messages">
          {historyLoading && !messages.length && <Loading label="Loading messages" rows={2} />}
          {historyError && <Problem retry={refreshHistory}>Could not load conversation history.</Problem>}
          {moreHistory && <div className="text-center"><Button variant="outline" size="sm" onClick={loadOlder}
            disabled={busy || loadingOlder || historyLoading}>{loadingOlder ? "Loading…" : "Load earlier messages"}</Button></div>}
          {!selected && <Empty title="Start a conversation" description="Choose a title to begin a new chat."
            action={<Button size="sm" onClick={newConversation}>New conversation</Button>} />}
          {selected && !historyLoading && !historyError && !messages.length && !pending && <Empty title="How can DeskBuddy help?"
            description="Ask a question, search your documents, or work with the agent." />}
          {messages.filter((message) => message.role !== "system").map((message) => <MessageCard key={message.id} message={message} copy={copy} />)}
          {pending && <MessageCard message={{ id: "pending", role: "user", content: pending }} copy={copy} />}
          {pending && <article className="chat-message provisional-message">
            <p className="mb-1 text-xs font-semibold" role="status">Generating · provisional</p>
            <p className="whitespace-pre-wrap">{provisional || "Waiting for a response…"}</p>
          </article>}
          {error && <Problem>{error}</Problem>}
          {notice && <div className="chat-notice flex flex-wrap items-center justify-between gap-2">
            <p role="status">{notice}</p>
            {reviewAvailable && <Button variant="outline" size="sm" onClick={openApprovals}>Open approvals</Button>}
          </div>}
          {recovery && <Button variant="outline" size="sm" disabled={busy} onClick={recover}>Recover committed action</Button>}
          <div ref={lastMessage} />
        </div>
      </div>
      {selected && <div className="chat-composer-area"><Composer draft={draft} onDraft={updateDraft} mode={mode}
        localAction={localAction} onMode={(value) => { setMode(value); setTool(""); setConsent(false); setAskInstead(false); }} consent={consent} onConsent={setConsent}
        documents={documents} filters={filters} onFilter={(id, checked) => setFilters((ids) => checked ? [...ids, id] : ids.filter((item) => item !== id))}
        config={config} busy={busy || loadingOlder} canStop={canStop} stopping={stopping} stop={() => void stop()} submit={submit}
        sendBlocked={historyLoading || (!localAction && unavailableFilter)}
        documentPending={ready.isPending} documentError={ready.isError} reloadDocuments={() => void ready.refetch()}
        unavailableFilter={unavailableFilter} clearFilters={() => { setFilters([]); setConsent(false); }}
        retry={retry && retry.submission.message === draft.trim() && retry.submission.mode === mode ? () => void send({ ...retry.submission, consent_to_external_provider: consent,
          client_request_id: retry.fresh ? crypto.randomUUID() : retry.submission.client_request_id }) : undefined}>
        {calendar && <button type="button" disabled={busy} className="sub-link justify-self-start text-xs"
          onClick={() => { setAskInstead(true); setTool(""); setConsent(false); }}>Ask in chat instead</button>}
        {mode === "agent" && !calendar && <AgentControls key={`${conversationId}-${agentRevision}`} busy={busy}
          tool={tool} setTool={(value) => { setTool(value); setConsent(false); }} />}
      </Composer></div>}
    </section>
    {!compactContext && desktopContext && <aside className="chat-context">
      <div className="chat-panel-heading"><h2>Context &amp; actions</h2></div>
      {actionsPanel}
    </aside>}
    {reviewCalendar && calendar && <CalendarReview draft={calendar} close={() => setReviewCalendar(false)}
      request={(google) => {
        setReviewCalendar(false);
        void send({ client_request_id: crypto.randomUUID(), mode: "agent", message: draft.trim(),
          document_ids: [], consent_to_external_provider: false, google }, true);
      }} />}
    <Dialog open={conversationDrawer} onOpenChange={setConversationDrawer} title="Conversations" side="left">
      <Button className="mb-2" size="sm" onClick={newConversation} disabled={busy}><Plus size={15} /> New conversation</Button>
      {conversationList}
    </Dialog>
    {compactContext && <Dialog open={contextOpen} onOpenChange={setContextOpen} title="Context & actions" side="right">
      {actionsPanel}
    </Dialog>}
    <Dialog open={Boolean(editor || autoNew)} onOpenChange={(open) => { if (!open && !busy) closeEditor(); }}
      title={editor === "rename" ? "Rename conversation" : "New conversation"}>
      <form className="form-stack" onSubmit={(event) => void edit(editor ?? "create", event)}>
        <label className="field-label">Conversation title<input className="field" value={title} autoFocus
          onChange={(event) => setTitle(event.target.value)} maxLength={200} disabled={busy} required /></label>
        {error && <Problem>{error}</Problem>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" onClick={closeEditor} disabled={busy}>Cancel</Button>
          <Button disabled={busy || !title.trim()}>{busy ? "Saving…" : editor === "rename" ? "Save title" : "Create conversation"}</Button>
        </div>
      </form>
    </Dialog>
    <Confirm open={confirmDelete} onClose={() => setConfirmDelete(false)} title="Delete conversation?"
      description="This conversation and its messages will be removed." label="Delete conversation"
      onConfirm={() => void edit("delete")} busy={busy} error={error} />
  </div>;
}
