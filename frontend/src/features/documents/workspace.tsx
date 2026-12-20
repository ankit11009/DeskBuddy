"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText, RefreshCw, Trash2 } from "lucide-react";
import { useDeferredValue, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Confirm } from "@/components/ui/confirm";
import { Pagination, SearchField } from "@/components/ui/list-controls";
import { Empty, Loading, PageHeader, Problem, Status } from "@/components/ui/states";
import { authRequest } from "@/lib/api";
import { dateLabel, sizeLabel } from "@/lib/display";
import { invalidate, keys, useProfile } from "@/lib/queries";
import { messages } from "./messages";
import { UploadDocument } from "./upload";

type Document = {
  id: string; filename: string; size_bytes: number; created_at: string;
  status: "pending" | "processing" | "ready" | "failed";
  page_count: number | null; chunk_count: number; error_code: string | null; retryable: boolean;
};
type Page = { items: Document[]; total: number; max_upload_bytes: number };
const size = 20;
const statuses = ["pending", "processing", "ready", "failed"];

export function KnowledgeWorkspace() {
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(0);
  const [removing, setRemoving] = useState<Document>();
  const client = useQueryClient();
  const zone = useProfile().data?.timezone;
  const term = useDeferredValue(search.trim());
  const lock = useRef(false);
  const list = useQuery({
    queryKey: [...keys.documents, "list", page, term, status],
    queryFn: ({ signal }) => {
      const params = new URLSearchParams({ limit: String(size), offset: String(size * page) });
      if (term) params.set("q", term);
      if (status) params.set("status", status);
      return authRequest<Page>(`/documents?${params}`, { signal });
    },
    refetchInterval: (query) => !query.state.error &&
      query.state.data?.items.some((item) => item.status === "pending" || item.status === "processing") ? 2500 : false,
  });

  const change = useMutation({
    mutationFn: ({ id, remove }: { id: string; remove: boolean }) => authRequest(
      `/documents/${id}${remove ? "" : "/retry"}`, { method: remove ? "DELETE" : "POST" },
    ),
    onSuccess: (_, { remove }) => {
      if (remove) {
        setRemoving(undefined);
        if (list.data?.items.length === 1 && page) setPage(page - 1);
      }
      invalidate(client, "documents", "overview");
      toast.success(remove ? "Document deleted." : "Document queued for processing.");
    },
    onSettled: () => { lock.current = false; },
  });
  function changeDocument(id: string, remove: boolean) {
    if (lock.current) return;
    lock.current = true;
    change.mutate({ id, remove });
  }
  const error = change.isError ? "Could not update the document. Please try again." : "";
  return <div>
    <PageHeader title="Knowledge Base" description="Upload and manage the documents DeskBuddy can search and cite in Knowledge mode." />
    <UploadDocument maxBytes={list.data?.max_upload_bytes} onUploaded={() => {
      setPage(0); setSearch(""); setStatus(""); invalidate(client, "documents", "overview");
    }} />
    <section className="panel mt-4 overflow-hidden" aria-label="Document list">
      <div className="list-toolbar">
        <h2 className="font-semibold">Documents{list.data ? ` (${list.data.total})` : ""}</h2>
        <div className="list-search">
          <SearchField label="Search documents" value={search} onChange={(value) => { setSearch(value); setPage(0); }} maxLength={200} />
          <label><span className="sr-only">Document status</span>
            <select className="field capitalize" value={status} onChange={(event) => { setStatus(event.target.value); setPage(0); }}>
              <option value="">Any status</option>
              {statuses.map((value) => <option key={value} value={value}>{value}</option>)}
            </select>
          </label>
        </div>
      </div>
      {list.isPending && <Loading label="Loading documents" />}
      {list.isError && <div className="p-4"><Problem retry={() => void list.refetch()}>Could not load documents.</Problem></div>}
      {error && !removing && <div className="p-4"><Problem>{error}</Problem></div>}
      {list.data?.items.length === 0 && <Empty title="No documents found"
        description={search || status ? "Try a different search or filter." : "Upload a document to make it searchable in Knowledge mode."} />}
      <ul className="data-rows">
        {list.data?.items.map((doc) => <li key={doc.id} className="data-row">
          <span className="tile-icon"><FileText size={17} aria-hidden /></span>
          <div className="row-primary">
            <p className="font-semibold">{doc.filename}</p>
            <p className="mt-0.5 text-xs text-muted">{sizeLabel(doc.size_bytes)} · Uploaded {dateLabel(doc.created_at, zone)}
              {doc.page_count !== null && ` · ${doc.page_count} ${doc.page_count === 1 ? "page" : "pages"}`}
              {doc.status === "ready" && ` · ${doc.chunk_count} ${doc.chunk_count === 1 ? "chunk" : "chunks"}`}
            </p>
            {doc.error_code && <p className="mt-1 text-xs text-muted">{messages[doc.error_code] ?? "Document processing failed."}</p>}
          </div>
          <div className="row-actions">
            <Status value={doc.status} />
            {doc.retryable && <Button variant="outline" size="sm" disabled={change.isPending}
              onClick={() => changeDocument(doc.id, false)}><RefreshCw size={14} aria-hidden /> Retry</Button>}
            <Button variant="ghost" size="icon" aria-label={`Delete ${doc.filename}`} disabled={change.isPending}
              onClick={() => { change.reset(); setRemoving(doc); }}><Trash2 size={16} /></Button>
          </div>
        </li>)}
      </ul>
      <Pagination label="Document pages" page={page} more={(page + 1) * size < (list.data?.total ?? 0)} onChange={setPage} />
    </section>
    <Confirm open={Boolean(removing)} onClose={() => setRemoving(undefined)} title="Delete document?"
      description={`“${removing?.filename ?? ""}” and its searchable text will be removed.`} label="Delete document"
      busy={change.isPending} error={error} onConfirm={() => { if (removing) changeDocument(removing.id, true); }} />
  </div>;
}
