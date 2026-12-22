"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarDays, Mail, Plug, ShieldCheck } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Confirm } from "@/components/ui/confirm";
import { Loading, PageHeader, Problem, Status } from "@/components/ui/states";
import { ApiError, authRequest } from "@/lib/api";
import { connections, invalidate } from "@/lib/queries";
import { IntegrationEmailVerification } from "./email-verification";

const services = [
  { name: "Gmail", icon: Mail, features: [
    ["gmail_read", "Read Gmail", false], ["gmail_send", "Send approved email", true],
  ] },
  { name: "Google Calendar", icon: CalendarDays, features: [
    ["calendar_read", "Read Calendar", false], ["calendar_availability", "Check availability", false],
    ["calendar_write", "Create approved events", true],
  ] },
] as const;
const failure: Record<string, string> = {
  google_oauth_denied: "Google access was not granted.",
  google_oauth_state_invalid: "The connection request expired or was opened in a different browser.",
  google_account_mismatch: "Reconnect using the Google account already linked to DeskBuddy.",
  google_account_already_linked: "This Google account cannot be linked here.",
  google_refresh_token_missing: "Google did not grant offline access. Reconnect and review the consent screen.",
  google_not_configured: "The server must enable Google OAuth before you can connect.",
  email_verification_required: "Verify your DeskBuddy email before connecting Google.",
  google_identity_unverified: "Google could not confirm the identity of this account.",
};

export function IntegrationsWorkspace() {
  const query = useQuery(connections);
  const client = useQueryClient();
  const params = useSearchParams();
  const router = useRouter();
  const [selection, setSelection] = useState<string[]>([]);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [showCallback, setShowCallback] = useState(true);
  const lock = useRef(false);
  const outcome = params.get("google");
  const data = query.data;
  const connection = data?.items[0];
  const active = connection?.status === "active";
  const verified = data?.email_verification.verified ?? false;

  function markVerified() {
    client.setQueryData(connections.queryKey, (current) => current && ({
      ...current, email_verification: { ...current.email_verification, verified: true },
    }));
    void query.refetch();
    setNotice("Email verified.");
  }

  async function connect(capabilities: readonly string[]) {
    if (lock.current || !data?.enabled || !verified || !capabilities.length) return;
    lock.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    setShowCallback(false);
    try {
      const granted = await authRequest<{ authorization_url: string }>("/integrations/google/connect", {
        method: "POST", body: JSON.stringify({ capabilities }), signal: AbortSignal.timeout(10_000),
      });
      const url = new URL(granted.authorization_url);
      if (url.origin !== "https://accounts.google.com" || url.pathname !== "/o/oauth2/v2/auth" || url.username || url.password) {
        throw new Error("Unexpected OAuth destination");
      }
      location.assign(url);
    } catch (cause) {
      setError(cause instanceof ApiError ? failure[cause.code ?? ""] ?? "Could not start the Google connection."
        : "Could not start the Google connection.");
      setBusy(false);
      lock.current = false;
    }
  }

  async function disconnect() {
    if (!connection || lock.current) return;
    lock.current = true;
    setBusy(true);
    setError("");
    try {
      const result = await authRequest<{ revocation: string }>(`/integrations/${connection.id}`, {
        method: "DELETE", signal: AbortSignal.timeout(35_000),
      });
      invalidate(client, "integrations", "overview", "approvals");
      setNotice(result.revocation === "revoked" ? "Disconnected and revoked Google access."
        : "Disconnected locally. Google revocation could not be confirmed.");
      setShowCallback(false);
      if (outcome) router.replace("/integrations");
      setConfirm(false);
    } catch {
      setError("Could not confirm disconnection. Refresh to check the account.");
      void query.refetch();
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }

  return <div>
    <PageHeader title="Integrations" description="Manage Google access and choose which actions DeskBuddy can prepare for you." />
    {query.isPending && <Loading label="Loading integrations" />}
    {query.isError && <Problem retry={() => void query.refetch()}>Could not load your integration status.</Problem>}
    {data && <div className="space-y-4">
      {showCallback && outcome && outcome !== "connected" && <Problem>{failure[outcome] ?? "Google connection could not be completed."}</Problem>}
      {showCallback && outcome === "connected" && active && <p className="panel p-3" role="status">Google account connected. Review its granted permissions below.</p>}
      {notice && <p className="panel p-3" role="status">{notice}</p>}
      {error && !confirm && <Problem>{error}</Problem>}
      {!verified && <IntegrationEmailVerification status={data.email_verification} onVerified={markVerified} />}
      {!data.enabled && <section className="panel integration-notice">
        <span className="tile-icon"><Plug size={18} aria-hidden /></span>
        <div><h2 className="font-semibold">Google configuration required</h2>
          <p className="text-muted">Enable Google OAuth on the server to connect Gmail or Google Calendar.</p>
          <details id="google-setup" className="mt-2 scroll-mt-20 text-sm">
            <summary className="font-medium">Google OAuth setup</summary>
            <p className="mt-2 text-muted">Enable the Gmail and Google Calendar APIs in Google Cloud and configure a Web application OAuth client.</p>
            {data.redirect_uri && <p className="mt-1 break-all text-muted">Register this authorized redirect URI <code>{data.redirect_uri}</code></p>}
            <p className="mt-1 text-muted">Set the client ID, secret, and integration encryption key in the server environment, then enable Google integration.</p>
          </details>
        </div>
      </section>}
      <div className="integration-grid">
        {services.map(({ name, icon: Icon, features }) => {
          const retained = features.filter(([key, , write]) => connection?.capabilities.includes(key) && (!write || data.writes_enabled));
          const granted = active ? retained.length : 0;
          const primary = features[0][0];
          const requesting = [...new Set([primary, ...retained.map(([key]) => key)])];
          const label = (active && connection.capabilities.includes(primary)) || connection?.status === "reconnect_required"
            ? `Reconnect ${name}` : `Connect ${name}`;
          return <section key={name} className="panel p-4">
            <div className="flex flex-wrap items-center gap-3">
              <span className="stat-icon"><Icon size={18} aria-hidden /></span><h2 className="flex-1 font-semibold">{name}</h2>
              <Status value={!data.enabled ? "unavailable" : connection?.status === "reconnect_required"
                ? "reconnect_required" : granted ? "active" : active ? "permission_missing" : "disconnected"} />
            </div>
            {connection && connection.status !== "disconnected" && <p className="mt-2 break-all text-xs text-muted">{connection.email}</p>}
            <ul className="mt-3 space-y-1.5">{features.map(([key, label, write]) => <li key={key} className="flex flex-wrap justify-between gap-2 text-sm">
              <span>{label}</span><span className="text-xs text-muted">{write && !data.writes_enabled ? "Disabled by server"
                : active && connection.capabilities.includes(key) ? "Granted" : "Not granted"}</span>
            </li>)}</ul>
            <Button className="mt-4" type="button" variant="outline" disabled={!data.enabled || !verified || busy}
              aria-describedby={!verified ? "integration-email" : !data.enabled ? "google-setup" : undefined}
              onClick={() => void connect(requesting)}>{label}</Button>
          </section>;
        })}
      </div>
      {data.enabled && data.writes_enabled && (!active || !connection?.capabilities.includes("calendar_availability")
        || !connection.capabilities.includes("calendar_write")) && <section className="panel space-y-2 p-4">
        <h2 className="font-semibold">Calendar scheduling</h2>
        <p className="text-sm text-muted">Grant Check availability and Create approved events.
          DeskBuddy asks for approval before adding each event.</p>
        <Button disabled={busy || !verified} onClick={() => void connect(["calendar_availability", "calendar_write"])}>
          Enable Calendar scheduling
        </Button>
      </section>}
      {data.enabled && <section className="panel">
        <div className="section-head"><h2>Google permissions</h2></div>
        <form className="form-stack p-4" onSubmit={(event) => { event.preventDefault(); void connect(selection); }}>
          <fieldset disabled={busy || !verified} className="grid gap-2">
            <legend className="mb-2 text-muted">Select what you want to grant in Google’s consent screen.</legend>
            {services.flatMap(({ features }) => [...features]).map(([key, label, write]) => <label key={key} className="flex items-center gap-2">
              <input type="checkbox" disabled={write && !data.writes_enabled} checked={selection.includes(key)} onChange={(event) =>
                setSelection((items) => event.target.checked ? [...items, key] : items.filter((item) => item !== key))} /> {label}
            </label>)}
          </fieldset>
          {Boolean(connection?.scopes.length) && <details className="text-sm text-muted">
            <summary className="font-medium">Granted OAuth scopes</summary>
            <ul className="mt-2 list-disc overflow-wrap-anywhere pl-5">
              {connection?.scopes.map((scope) => <li key={scope} className="break-all">{scope}</li>)}
            </ul>
          </details>}
          <div className="flex flex-wrap gap-2">
            <Button disabled={busy || !verified || !selection.length}>{busy ? "Connecting…" : active ? "Request selected permissions"
              : connection?.status === "reconnect_required" ? "Reconnect Google" : "Connect Google"}</Button>
            {connection && connection.status !== "disconnected" && <Button type="button" variant="outline" disabled={busy}
              onClick={() => { setError(""); setConfirm(true); }}>Disconnect</Button>}
          </div>
        </form>
      </section>}
      <aside className="panel integration-notice">
        <span className="tile-icon"><ShieldCheck size={17} aria-hidden /></span>
        <div><h2 className="font-semibold">Google data and approvals</h2>
          <p className="text-muted">DeskBuddy keeps Google data out of external model context. Sending email and creating events require your approval. Disconnecting stops future requests. Results you opened in chat stay in those conversations until you delete them.</p>
        </div>
      </aside>
    </div>}
    <Confirm open={confirm} onClose={() => setConfirm(false)} title="Disconnect Google?"
      description="DeskBuddy will stop making Google requests for this account." label="Disconnect Google"
      busy={busy} error={error} onConfirm={() => void disconnect()} />
  </div>;
}
