"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil, Plus, Trash2 } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useRef, useState } from "react";
import { useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";
import { Button } from "@/components/ui/button";
import { Confirm } from "@/components/ui/confirm";
import { Dialog } from "@/components/ui/dialog";
import { Pagination } from "@/components/ui/list-controls";
import { Empty, Loading, PageHeader, Problem } from "@/components/ui/states";
import { ApiError, authRequest } from "@/lib/api";
import { dateLabel } from "@/lib/display";
import { invalidate, keys, useProfile } from "@/lib/queries";
import { MemoryPreferences, memoryPreferences } from "./preferences";

const categories = ["learning", "technical", "career", "communication", "other"] as const;
const schema = z.object({
  category: z.enum(categories),
  key: z.string().trim().min(1, "Enter a short key.").max(64).regex(/^[a-z\d]+(?:[-_ ][a-z\d]+)*$/i, "Use words separated by hyphens."),
  content: z.string().trim().min(3, "Enter a preference of at least 3 characters.").max(300),
});
type Draft = z.infer<typeof schema>;
type Memory = Draft & { id: string; source_type: string; source_conversation_id: string | null; created_at: string; updated_at: string };
const size = 24;

function MemoryEditor({ item, save, cancel, busy, error }: {
  item?: Memory; save: (values: Draft) => void; cancel: () => void; busy: boolean; error: string;
}) {
  const { register, handleSubmit, formState: { errors } } = useForm<Draft>({ resolver: zodResolver(schema),
    defaultValues: item ? { category: item.category, key: item.key, content: item.content } : { category: "learning", key: "", content: "" } });
  return <form className="form-stack" onSubmit={handleSubmit(save)}>
    <label className="field-label">Category<select className="field capitalize" {...register("category")}>
      {categories.map((value) => <option key={value} value={value}>{value}</option>)}
    </select></label>
    <label className="field-label">Key<input className="field" autoFocus {...register("key")} maxLength={64} aria-invalid={Boolean(errors.key)} />
      {errors.key && <span className="field-error" role="alert">{errors.key.message}</span>}
    </label>
    <label className="field-label">Preference<textarea className="field" {...register("content")} rows={3} maxLength={300}
      aria-invalid={Boolean(errors.content)} />
      {errors.content && <span className="field-error" role="alert">{errors.content.message}</span>}
    </label>
    {error && <Problem>{error}</Problem>}
    <div className="flex justify-end gap-2">
      <Button type="button" variant="outline" onClick={cancel} disabled={busy}>Cancel</Button>
      <Button disabled={busy}>{busy ? "Saving…" : "Save memory"}</Button>
    </div>
  </form>;
}

export function MemoryWorkspace() {
  const memoryId = useSearchParams().get("memory");
  const focused = Boolean(memoryId && /^[0-9a-f-]{36}$/i.test(memoryId));
  const [page, setPage] = useState(0);
  const [editing, setEditing] = useState<Memory | "new">();
  const [removing, setRemoving] = useState<Memory>();
  const client = useQueryClient();
  const zone = useProfile().data?.timezone;
  const prefs = useQuery(memoryPreferences);
  const enabled = prefs.data?.memory_enabled;
  const records = useQuery({
    queryKey: [...keys.memory, "list", page],
    queryFn: ({ signal }) => authRequest<Memory[]>(`/memories?limit=${size + 1}&offset=${page * size}`, { signal }),
  });
  const reference = useQuery({
    queryKey: [...keys.memory, "item", memoryId], enabled: focused,
    queryFn: ({ signal }) => authRequest<Memory>(`/memories/${memoryId}`, { signal }),
  });
  const lock = useRef(false);
  const change = useMutation({
    mutationFn: ({ id, body }: { id?: string; body?: Draft }) => authRequest(id ? `/memories/${id}` : "/memories", {
      method: body ? id ? "PATCH" : "POST" : "DELETE",
      body: JSON.stringify(body),
    }),
    onSuccess: (_, { id, body }) => {
      setEditing(undefined);
      setRemoving(undefined);
      if (!id) setPage(0);
      if (!body && page && records.data?.length === 1) setPage(page - 1);
      invalidate(client, "memory");
      toast.success(body ? "Memory saved." : "Memory deleted.");
    },
    onSettled: () => { lock.current = false; },
  });
  function mutate(vars: Parameters<typeof change.mutate>[0]) {
    if (lock.current) return;
    lock.current = true;
    change.mutate(vars);
  }
  const code = change.error instanceof ApiError ? change.error.code : undefined;
  const error = !change.isError ? "" : code === "memory_conflict" ? "This key is already used. Edit its existing entry."
    : code === "memory_content_ineligible" ? "This content cannot be saved as a preference." : "Could not save the memory change.";
  const item = editing === "new" ? undefined : editing;
  const visible = records.data?.slice(0, size) ?? [];
  const shown = reference.data ? [reference.data, ...visible.filter(({ id }) => id !== reference.data?.id)] : visible;
  return <div>
    <PageHeader title="Memory" description="Review the preferences DeskBuddy remembers and choose how Agent mode can use them."
      action={<Button disabled={!enabled} onClick={() => { change.reset(); setEditing("new"); }}><Plus size={16} /> Add memory</Button>} />
    <div className="settings-grid">
      <section className="panel" aria-label="Saved memories">
        <div className="section-head"><h2>Saved preferences</h2></div>
        {records.isPending && <Loading label="Loading memories" />}
        {records.isError && <div className="p-4"><Problem retry={() => void records.refetch()}>Could not load memories.</Problem></div>}
        {records.data?.length === 0 && <Empty title="No saved memories"
          description={enabled ? "Add a preference you want DeskBuddy to remember." : "Enable memory to add a preference."} />}
        {focused && reference.isPending && <Loading label="Loading referenced memory" rows={1} />}
        {focused && reference.isError && <div className="p-3"><Problem>The referenced memory is unavailable.</Problem></div>}
        <ul className="data-rows">{shown.map((record) => <li key={record.id}
          className={`data-row${record.id === memoryId ? " bg-accent-soft" : ""}`}>
          <div className="row-primary">
            <div className="flex flex-wrap items-center gap-2"><p className="font-semibold">{record.key}</p>
              <span className="status status-neutral">{record.category}</span></div>
            <p className="mt-1">{record.content}</p>
            <p className="mt-2 text-xs text-muted">Saved {dateLabel(record.created_at, zone)} · Updated {dateLabel(record.updated_at, zone)}
              {record.source_conversation_id && <> · <Link className="sub-link" href={`/chat?conversation=${record.source_conversation_id}`}>Source conversation</Link></>}
              {!record.source_conversation_id && <> · {record.source_type.replaceAll("_", " ")}</>}
            </p>
          </div>
          <div className="row-actions">
            <Button size="icon" variant="ghost" aria-label={`Edit ${record.key}`} disabled={!enabled || change.isPending}
              onClick={() => { change.reset(); setEditing(record); }}><Pencil size={16} /></Button>
            <Button size="icon" variant="ghost" aria-label={`Delete ${record.key}`} disabled={change.isPending}
              onClick={() => { change.reset(); setRemoving(record); }}><Trash2 size={16} /></Button>
          </div>
        </li>)}</ul>
        <Pagination label="Memory pages" page={page} more={(records.data?.length ?? 0) > size} onChange={setPage} />
      </section>
      <aside className="space-y-4">
        <MemoryPreferences />
        <section className="panel p-4 text-sm text-muted">
          <h2 className="mb-2 font-semibold text-ink">About saved memories</h2>
          <p>DeskBuddy can remember preferences such as how you like answers formatted. Turning off persistent memory stops its use. You can still review or delete saved entries.</p>
          <p className="mt-2">Deleting a saved preference removes it from the memory store. Any copies in past conversations stay in those conversations.</p>
        </section>
      </aside>
    </div>
    <Dialog open={Boolean(editing)} onOpenChange={(open) => { if (!open && !change.isPending) setEditing(undefined); }}
      title={item ? "Edit memory" : "Add a preference"}>
      <MemoryEditor key={item?.id ?? "new"} item={item} busy={change.isPending} error={error}
        save={(body) => mutate({ id: item?.id, body })} cancel={() => setEditing(undefined)} />
    </Dialog>
    <Confirm open={Boolean(removing)} onClose={() => setRemoving(undefined)} title="Delete memory?"
      description={`“${removing?.key ?? ""}” will be removed from saved memories. Past conversations are kept.`}
      label="Delete memory" busy={change.isPending} error={error} onConfirm={() => { if (removing) mutate({ id: removing.id }); }} />
  </div>;
}
