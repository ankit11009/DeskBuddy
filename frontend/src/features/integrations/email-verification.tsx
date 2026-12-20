"use client";

import { useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Problem } from "@/components/ui/states";
import { ApiError, confirmVerification, resendVerification } from "@/lib/api";
import type { EmailVerification } from "@/lib/queries";

const messages: Record<string, string> = {
  email_delivery_unavailable: "Email delivery is unavailable. The server needs an SMTP relay.",
  email_delivery_failed: "Delivery could not be confirmed. Check for the code or request another one after a minute.",
  verification_rate_limited: "Wait before requesting another code. You can still enter the latest one.",
  verification_code_invalid: "That code didn’t match. Check the latest message and try again.",
  verification_code_expired: "That code expired or was replaced. Request a new one.",
  verification_attempts_exhausted: "This code reached its attempt limit. Request a new one.",
};

export function IntegrationEmailVerification({ status, onVerified }: {
  status: EmailVerification; onVerified: () => void;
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
    try {
      await operation();
    } catch (cause) {
      if (cause instanceof ApiError && cause.code === "email_already_verified") onVerified();
      else setError(cause instanceof ApiError ? messages[cause.code ?? ""] ?? fallback : fallback);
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
    {status.delivery === "unavailable" && <p className="mt-2 text-sm text-muted">Email delivery requires server configuration. You can enter a code you already received.</p>}
    <form className="mt-4 grid gap-3 max-w-sm" onSubmit={confirm} aria-busy={busy}>
      <label className="field-label">Verification code
        <input className="field" name="code" inputMode="numeric" autoComplete="one-time-code"
          pattern="[0-9]{6}" minLength={6} maxLength={6} required />
      </label>
      {notice && <p role="status" className="text-sm text-muted">{notice}</p>}
      {error && <Problem>{error}</Problem>}
      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="outline" disabled={busy || status.delivery === "unavailable"} onClick={() => {
          setNotice("");
          void perform(async () => {
            await resendVerification();
            setNotice(status.delivery === "local_inbox" ? "Code sent to the local test inbox." : "Code sent to your email.");
          }, "Could not send a verification code.");
        }}>Send code</Button>
        <Button disabled={busy}>Verify email</Button>
      </div>
    </form>
  </section>;
}
