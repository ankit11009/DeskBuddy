"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowUpRight, LogOut } from "lucide-react";
import Link from "next/link";
import { useTheme } from "next-themes";
import { useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";
import { useSignOut } from "@/components/layout/shell";
import { Button } from "@/components/ui/button";
import { Loading, PageHeader, Problem } from "@/components/ui/states";
import { MemoryPreferences } from "@/features/memory/preferences";
import { authRequest, sessionEpoch, type Profile } from "@/lib/api";
import { invalidate, useProfile } from "@/lib/queries";

const schema = z.object({
  full_name: z.string().trim().min(1, "Enter your name.").max(200),
  timezone: z.string().trim().min(1, "Choose a time zone.").refine((zone) => {
    try { new Intl.DateTimeFormat("en", { timeZone: zone }); return true; } catch { return false; }
  }, "Use a time zone such as Asia/Kolkata or America/New_York."),
});
const timezones = ["UTC", ...Intl.supportedValuesOf("timeZone")];
type Form = z.infer<typeof schema>;

function ProfileEditor({ person }: { person: Profile }) {
  const client = useQueryClient();
  const { register, handleSubmit, reset, formState: { errors, isSubmitting, isDirty } } = useForm<Form>({
    resolver: zodResolver(schema), defaultValues: { full_name: person.full_name, timezone: person.timezone },
  });
  const save = useMutation({
    mutationFn: (value: Form) => authRequest<Profile>("/users/me", { method: "PATCH", body: JSON.stringify(value) }),
    onSuccess: (updated) => {
      client.setQueryData(["profile", sessionEpoch()], updated);
      invalidate(client, "tasks", "overview");
      reset({ full_name: updated.full_name, timezone: updated.timezone });
      toast.success("Profile saved.");
    },
  });
  return <form className="form-stack p-4" onSubmit={handleSubmit(async (value) => { await save.mutateAsync(value).catch(() => undefined); })}>
    <label className="field-label">Full name<input className="field" {...register("full_name")} maxLength={200}
      aria-invalid={Boolean(errors.full_name)} />{errors.full_name && <span role="alert" className="field-error">{errors.full_name.message}</span>}
    </label>
    <label className="field-label">Email<input className="field" value={person.email} readOnly />
      <small>Your sign-in email can’t be changed here.</small>
    </label>
    <label className="field-label">Time zone<input className="field" {...register("timezone")} list="profile-timezones" maxLength={128}
      aria-invalid={Boolean(errors.timezone)} />
      <datalist id="profile-timezones">{timezones.map((zone) => <option key={zone} value={zone} />)}</datalist>
      <small>Controls the overview greeting and task schedule filters.</small>
      {errors.timezone && <span role="alert" className="field-error">{errors.timezone.message}</span>}
    </label>
    {save.isError && <Problem>Could not update your profile. Check the details and try again.</Problem>}
    <div><Button disabled={!isDirty || isSubmitting}>{isSubmitting ? "Saving…" : "Save profile"}</Button></div>
  </form>;
}

export function SettingsWorkspace() {
  const profile = useProfile();
  const { theme, setTheme } = useTheme();
  const signOut = useSignOut();
  return <div>
    <PageHeader title="Settings" description="Manage your profile, appearance, preferences, and account session." />
    <div className="settings-grid">
      <div className="space-y-4">
        <section className="panel"><div className="section-head"><h2>Profile</h2></div>
          {profile.data ? <ProfileEditor key={profile.data.id} person={profile.data} /> : <Loading label="Loading profile" />}
        </section>
        <section className="panel"><div className="section-head"><h2>Appearance</h2></div>
          <label className="field-label p-4">Theme
            <select className="field max-w-56" value={theme ?? "system"} onChange={(event) => setTheme(event.target.value)}>
              <option value="system">Use system setting</option><option value="light">Light</option><option value="dark">Dark</option>
            </select>
          </label>
        </section>
        <MemoryPreferences />
      </div>
      <aside className="space-y-4">
        <section className="panel p-4">
          <h2 className="mb-2 font-semibold">Connected accounts</h2>
          <p className="mb-3 text-muted">Review or disconnect Gmail and Google Calendar access.</p>
          <Link className="sub-link" href="/integrations">Manage integrations <ArrowUpRight size={13} /></Link>
        </section>
        <section className="panel p-4">
          <h2 className="mb-2 font-semibold">Privacy</h2>
          <p className="text-muted">External chat providers require consent before DeskBuddy sends chat context. Google data is kept outside external model context. External Google writes require your approval.</p>
          <p className="mt-2 text-muted">Account export and account deletion are unavailable here. You can delete individual conversations, documents, tasks, and memories.</p>
        </section>
        <section className="panel p-4">
          <h2 className="mb-2 font-semibold">Session</h2>
          <Button variant="outline" onClick={signOut}><LogOut size={16} /> Sign out</Button>
        </section>
      </aside>
    </div>
  </div>;
}
