"use client";

import { useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Problem } from "@/components/ui/states";
import { ApiError, confirmVerification, resendVerification } from "@/lib/api";
import type { EmailVerification } from "@/lib/queries";

const messages: Record<string, string> = {
  email_delivery_unavailable: "Email delivery is unavailable. Check the server settings and refresh.",
  email_delivery_rejected: "The email provider refused the request. Check the sending key, sender and test recipient.",
  email_delivery_failed: "Delivery could not be confirmed. Check for the code or request another one after a minute.",
  verification_rate_limited: "Wait before requesting another code. You can still enter the latest one.",
  verification_code_invalid: "That code didn’t match. Check the latest message and try again.",
  verification_code_expired: "That code expired or was replaced. Request a new one.",
  verification_attempts_exhausted: "This code reached its attempt limit. Request a new one.",
};

export function IntegrationEmailVerification({ status, onVerified, refresh }: {
  status: EmailVerification; onVerified: () => void; refresh: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const lock = useRef(false);

  async function perform(operation: () => Promise<void>, fallback: string) {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await operation();
    } catch (cause) {
      if (cause instanceof ApiError && cause.code === "email_already_verified") onVerified();
      else {
        setError(cause instanceof ApiError ? messages[cause.code ?? ""] ?? fallback : fallback);
        if (cause instanceof ApiError && cause.code === "email_delivery_unavailable") refresh();
      }
    } finally {
      setBusy(false);
      lock.current = false;
    }
  }

  function confirm(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const code = String(new FormData(event.currentTarget).get("code"));
    void perform(async () => {
      await confirmVerification(code);
      onVerified();
    }, "Could not verify the code. Try again.");
  }

  return <section className="panel p-4" aria-labelledby="integration-email">
    <h2 id="integration-email" className="font-semibold">Verify your email</h2>
    <p className="mt-1 break-words text-sm text-muted">Verify <strong>{status.email}</strong> before connecting Gmail or Google Calendar.</p>
    {status.delivery === "local_inbox" && <p className="mt-2 text-sm text-muted">
      This development server delivers codes to the <a className="font-medium text-accent underline" href="http://localhost:8025"
        target="_blank" rel="noreferrer">local test inbox</a>.
    </p>}
    {status.delivery === "unavailable" && <div className="mt-2 text-sm text-muted">
      <p>Email delivery is off. You can still enter a code you already received.</p>
      <button type="button" className="mt-1 text-accent underline" onClick={refresh}>Check delivery again</button>
    </div>}
    <form className="mt-4 grid gap-3 max-w-sm" onSubmit={confirm} aria-busy={busy}>
      <label className="field-label">Verification code
        <input className="field" name="code" inputMode="numeric" autoComplete="one-time-code"
          pattern="[0-9]{6}" minLength={6} maxLength={6} required />
      </label>
      {notice && <p role="status" className="text-sm text-muted">{notice}</p>}
      {error && <Problem>{error}</Problem>}
      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="outline" disabled={busy || status.delivery === "unavailable"} onClick={() => {
          void perform(async () => {
            const result = await resendVerification();
            // A previous API release returned null for accepted requests.
            const delivery = result?.delivery ?? status.delivery;
            setNotice(delivery === "local_inbox" ? "Code sent to the local test inbox." : "Check your email for the code.");
            if (delivery !== status.delivery) refresh();
          }, "Could not send a verification code.");
        }}>Send code</Button>
        <Button disabled={busy}>Verify email</Button>
      </div>
    </form>
  </section>;
}
