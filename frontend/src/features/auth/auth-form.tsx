"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, useState, type FormEvent } from "react";
import { Brand } from "@/components/layout/brand";
import { ThemeControl } from "@/components/layout/shell";
import { Button } from "@/components/ui/button";
import { Problem } from "@/components/ui/states";
import { ApiError, login, register } from "@/lib/api";

function authError(cause: unknown, creating: boolean) {
  if (cause instanceof ApiError) {
    if (creating && cause.code === "email_already_registered") {
      return "This email already has an account. Sign in to continue.";
    }
    if (!creating && cause.code !== "session_expired" && [401, 422].includes(cause.status)) {
      return "Check your email and password and try again.";
    }
    if (cause.status === 429) return "Too many attempts. Wait a moment and try again.";
    if (cause.status >= 500) return "DeskBuddy is temporarily unavailable. Try again in a moment.";
  }
  if (cause instanceof DOMException && cause.name === "TimeoutError") {
    return "The connection timed out. Check your connection and try again.";
  }
  if (cause instanceof TypeError) {
    return navigator.onLine
      ? "Could not connect to DeskBuddy. Check your connection and try again."
      : "You’re offline. Reconnect to the internet and try again.";
  }
  return creating ? "Unable to create your account. Check your details and try again."
    : "Unable to sign in right now. Try again.";
}

export function AuthForm({ creating }: { creating?: boolean }) {
  const router = useRouter();
  const lock = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (lock.current) return;
    const input = new FormData(event.currentTarget);
    const email = String(input.get("email")).trim();
    const password = String(input.get("password"));

    lock.current = true;
    setBusy(true);
    setError("");
    try {
      if (creating) {
        await register(email, password, String(input.get("full_name")).trim());
        try {
          await login(email, password);
        } catch {
          router.replace("/login");
          return;
        }
      } else {
        await login(email, password);
      }
      router.replace("/dashboard");
    } catch (cause) {
      setError(authError(cause, Boolean(creating)));
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }

  return <main className="auth-layout">
    <header className="flex items-center justify-between"><Brand home /><ThemeControl /></header>
    <section className="panel auth-panel">
      <h1 className="text-2xl font-semibold">{creating ? "Create an account" : "Sign in to DeskBuddy"}</h1>
      <p className="mt-2 text-muted">{creating ? "Start your personal knowledge and productivity workspace." : "Open your workspace to pick up where you left off."}</p>
      <form className="mt-6 grid gap-4" onSubmit={(event) => void submit(event)} aria-busy={busy}>
        {creating && <label className="field-label">Full name<input className="field" autoComplete="name" name="full_name" maxLength={200} required /></label>}
        <label className="field-label">Email<input className="field" name="email" type="email" autoComplete="email" required /></label>
        <label className="field-label">Password<input className="field" name="password" type="password" autoComplete={creating ? "new-password" : "current-password"} minLength={creating ? 8 : undefined} required /></label>
        {error && <Problem>{error}</Problem>}
        <Button disabled={busy}>{busy ? (creating ? "Creating account…" : "Signing in…") : (creating ? "Create account" : "Sign in")}</Button>
      </form>
      <p className="mt-5 text-sm text-muted">{creating ? "Already have an account? " : "New to DeskBuddy? "}
        <Link className="font-medium text-accent underline" href={creating ? "/login" : "/register"}>{creating ? "Sign in" : "Create an account"}</Link>
      </p>
    </section>
  </main>;
}
