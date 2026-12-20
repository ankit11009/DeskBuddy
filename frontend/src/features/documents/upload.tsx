"use client";

import { FileUp, Upload } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Problem } from "@/components/ui/states";
import { ApiError, uploadFile } from "@/lib/api";
import { sizeLabel } from "@/lib/display";
import { messages } from "./messages";

export function UploadDocument({ maxBytes, onUploaded }: { maxBytes?: number; onUploaded: () => void }) {
  const [file, setFile] = useState<File>();
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState<number | null>(null);
  const [error, setError] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const request = useRef<AbortController>(null);
  useEffect(() => () => request.current?.abort(), []);

  function select(candidate?: File) {
    if (request.current || !candidate) return;
    const reason = !candidate.size ? "empty_file" : !/\.(pdf|txt|md)$/i.test(candidate.name)
      ? "unsupported_format" : maxBytes !== undefined && candidate.size > maxBytes ? "upload_too_large" : undefined;
    setError(reason ? messages[reason] : "");
    setFile(reason ? undefined : candidate);
  }
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!file || request.current) return;
    if (maxBytes !== undefined && file.size > maxBytes) {
      setError(messages.upload_too_large);
      return;
    }
    const controller = new AbortController();
    request.current = controller;
    setError("");
    setProgress(null);
    setBusy(true);
    try {
      const data = new FormData();
      data.append("file", file);
      await uploadFile("/documents", data, setProgress, controller.signal);
      if (controller.signal.aborted) return;
      setFile(undefined);
      if (input.current) input.current.value = "";
      onUploaded();
      toast.success("Document uploaded and queued for processing.");
    } catch (cause) {
      if (!controller.signal.aborted) {
        setError((cause instanceof ApiError && cause.code && messages[cause.code]) || "Could not upload the document. Please try again.");
      }
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  return <form id="upload" onSubmit={submit} className={`panel upload-zone ${dragging ? "upload-active" : ""}`}
    onDragOver={(event) => { event.preventDefault(); if (!busy) setDragging(true); }}
    onDragLeave={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragging(false); }}
    onDrop={(event) => {
      event.preventDefault();
      setDragging(false);
      if (event.dataTransfer.files.length > 1 && !busy) { setError("Choose one file at a time."); return; }
      select(event.dataTransfer.files[0]);
    }}>
    <div className="stat-icon"><FileUp size={18} aria-hidden /></div>
    <div className="min-w-0 flex-1">
      <h2 className="font-semibold">Upload a document</h2>
      <p id="upload-help" className="mt-0.5 text-sm text-muted">Drop a PDF, TXT, or Markdown file here{maxBytes === undefined ? "." : `, up to ${sizeLabel(maxBytes)}.`}</p>
      {file && <p className="mt-1 break-all text-sm font-medium">{file.name} <span className="text-muted">· {sizeLabel(file.size)}</span></p>}
      <input id="document-file" ref={input} type="file" accept=".pdf,.txt,.md" className="hidden"
        aria-label="Select a document" aria-describedby="upload-help" disabled={busy}
        onChange={(event) => { select(event.target.files?.[0]); event.target.value = ""; }} />
    </div>
    <div className="flex flex-wrap gap-2">
      <Button type="button" variant="outline" disabled={busy} onClick={() => input.current?.click()}>Choose file</Button>
      <Button disabled={!file || busy}><Upload size={15} aria-hidden />{busy ? "Uploading…" : "Upload"}</Button>
    </div>
    {busy && <div className="basis-full">
      <progress className="w-full" max={1} value={progress ?? undefined} aria-label="File upload progress" />
      <p role="status" className="text-xs text-muted">{progress === 1 ? "Upload transferred. Waiting for confirmation…" : "Uploading file…"}</p>
    </div>}
    {error && <div className="basis-full"><Problem>{error}</Problem></div>}
  </form>;
}
