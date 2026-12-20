"use client";

import { queryOptions, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Loading, Problem } from "@/components/ui/states";
import { authRequest } from "@/lib/api";
import { keys } from "@/lib/queries";

type Preferences = { memory_enabled: boolean; auto_memory: boolean };
export const memoryPreferences = queryOptions({
  queryKey: [...keys.memory, "preferences"],
  queryFn: ({ signal }) => authRequest<Preferences>("/memories/settings", { signal }),
});

export function MemoryPreferences() {
  const preferences = useQuery(memoryPreferences);
  const client = useQueryClient();
  const [draft, setDraft] = useState<Preferences>();
  const lock = useRef(false);
  const values = draft ?? preferences.data;
  const save = useMutation({
    mutationFn: (candidate: Preferences) => authRequest<Preferences>("/memories/settings", {
      method: "PATCH", body: JSON.stringify(candidate),
    }),
    onSuccess: (record) => {
      client.setQueryData(memoryPreferences.queryKey, record);
      setDraft(undefined);
      toast.success("Memory preferences saved.");
    },
    onSettled: () => { lock.current = false; },
  });
  return <section className="panel">
    <div className="section-head"><h2>Memory preferences</h2></div>
    {preferences.isPending && <Loading label="Loading memory preferences" />}
    {preferences.isError && <div className="p-4"><Problem retry={() => void preferences.refetch()}>Could not load memory preferences.</Problem></div>}
    {values && <form className="form-stack p-4" onSubmit={(event) => {
      event.preventDefault();
      if (lock.current || !draft) return;
      lock.current = true;
      save.mutate(draft);
    }}>
      <label className="preference-toggle">
        <input type="checkbox" checked={values.memory_enabled} disabled={save.isPending} onChange={(event) =>
          setDraft({ memory_enabled: event.target.checked, auto_memory: event.target.checked && values.auto_memory })} />
        <span><strong>Enable persistent memory</strong><small>Let Agent mode use saved preferences for future requests when you allow memory access.</small></span>
      </label>
      <label className="preference-toggle">
        <input type="checkbox" checked={values.auto_memory} disabled={!values.memory_enabled || save.isPending}
          onChange={(event) => setDraft({ ...values, auto_memory: event.target.checked })} />
        <span><strong>Automatically save eligible preferences</strong><small>Allow Agent mode to extract preferences from your messages.</small></span>
      </label>
      {save.isError && <Problem>Could not save memory preferences.</Problem>}
      <div><Button size="sm" disabled={save.isPending || !draft}>{save.isPending ? "Saving…" : "Save preferences"}</Button></div>
    </form>}
  </section>;
}
