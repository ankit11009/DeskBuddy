"use client";

import { ArrowUp, Square } from "lucide-react";
import Link from "next/link";
import type { FormEvent, ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Problem } from "@/components/ui/states";

export type ChatMode = "general" | "knowledge" | "agent";
export type ChatConfig = { provider: string; model: string; external: boolean; max_message_length: number };
export type ReadyDocument = { id: string; filename: string };

export function Composer({ draft, onDraft, mode, onMode, consent, onConsent, filters, onFilter, documents, config, busy,
  canStop, stopping, stop, retry, submit, children, localAction, sendBlocked, documentPending, documentError,
  reloadDocuments, unavailableFilter, clearFilters }: {
  draft: string; onDraft: (draft: string) => void; mode: ChatMode; onMode: (mode: ChatMode) => void;
  consent: boolean; onConsent: (value: boolean) => void; filters: string[]; onFilter: (id: string, checked: boolean) => void;
  documents: ReadyDocument[]; config?: ChatConfig; busy: boolean; canStop: boolean; stopping: boolean;
  stop: () => void; retry?: () => void; submit: (event: FormEvent<HTMLFormElement>) => void; children?: ReactNode;
  localAction?: "calendar" | "internal"; sendBlocked: boolean; documentPending: boolean; documentError: boolean;
  reloadDocuments: () => void; unavailableFilter: boolean; clearFilters: () => void;
}) {
  const needsConsent = config?.external && !localAction;
  const blocked = busy || sendBlocked || !draft.trim() || Boolean(needsConsent && !consent);
  return <form className="chat-composer" onSubmit={submit}>
    <div className="flex flex-wrap items-center gap-2">
      <div className="flex items-center gap-2 text-xs font-medium"><label htmlFor="mode">Mode</label>
        <select id="mode" className="field chat-mode" value={mode} disabled={busy} onChange={(event) => onMode(event.target.value as ChatMode)}>
          <option value="general">General</option><option value="knowledge">Knowledge</option><option value="agent">Agent</option>
        </select>
      </div>
      {config?.provider === "fake" && <span className="status status-neutral">Local demo provider</span>}
      {!localAction && mode !== "general" && <details className="chat-disclosure">
        <summary>Documents{filters.length ? ` (${filters.length})` : ""}</summary>
        <div className="chat-document-options">
          {documentPending && <p role="status">Loading ready documents…</p>}
          {documentError && <Problem retry={reloadDocuments}>Could not load ready documents.</Problem>}
          {!documentPending && !documentError && documents.length === 0 && <Link href="/knowledge" className="sub-link">Add a document in Knowledge Base</Link>}
          {documents.map((document) => <label className="flex items-start gap-2" key={document.id}>
            <input type="checkbox" className="mt-0.5" checked={filters.includes(document.id)}
              disabled={busy || (filters.length >= 30 && !filters.includes(document.id))}
              onChange={(event) => onFilter(document.id, event.target.checked)} />
            <span className="min-w-0 break-all">{document.filename}</span>
          </label>)}
        </div>
      </details>}
    </div>
    {!localAction && unavailableFilter && <div className="flex flex-wrap items-center gap-2 text-xs">
      <p role="status">A selected document is no longer available.</p>
      <Button type="button" size="sm" variant="outline" disabled={busy} onClick={clearFilters}>Clear document selection</Button>
    </div>}
    {children}
    {localAction && <p role="status" className="text-xs text-muted">{localAction === "calendar"
      ? "Review an event for Google Calendar. The draft stays local until you request approval."
      : "DeskBuddy will run the selected action locally without sending this message to Groq."}</p>}
    {needsConsent && <label className="flex items-start gap-2 text-xs text-muted">
      <input type="checkbox" className="mt-0.5" checked={consent} disabled={busy} onChange={(event) => onConsent(event.target.checked)} />
      <span>Send this message and relevant chat history{mode !== "general"
        ? filters.length ? ", with excerpts from selected documents," : ", with relevant excerpts from ready documents,"
        : ""} to Groq.
      {mode === "agent" && " Agent tool results and permitted saved preferences may also be sent."}</span>
    </label>}
    <label className="sr-only" htmlFor="message">Message</label>
    <textarea id="message" className="field chat-input" rows={2} placeholder="Ask DeskBuddy anything…"
      value={draft} onChange={(event) => onDraft(event.target.value)} maxLength={config?.max_message_length ?? 2000} readOnly={busy}
      onKeyDown={(event) => {
        if (event.key !== "Enter" || event.shiftKey || event.altKey || event.ctrlKey || event.metaKey ||
            event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
        event.preventDefault();
        if (!blocked) event.currentTarget.form?.requestSubmit();
      }} />
    <div className="flex flex-wrap items-center justify-between gap-2">
      <p className="chat-shortcut text-xs text-muted">Enter to send · Shift + Enter for a new line</p>
      <div className="ml-auto flex flex-wrap gap-2">
        {!localAction && retry && <Button type="button" size="sm" variant="outline" disabled={busy || sendBlocked || Boolean(config?.external && !consent)} onClick={retry}>Retry</Button>}
        {canStop ? <Button type="button" size="sm" variant="outline" disabled={stopping} onClick={stop}>
          <Square size={14} />{stopping ? "Stopping…" : "Stop generation"}
        </Button> : <Button size="sm" disabled={blocked}>
          <ArrowUp size={15} /> {localAction === "calendar" ? "Review Calendar draft" : "Send"}
        </Button>}
      </div>
    </div>
  </form>;
}
