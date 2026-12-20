export type Health = { status: "ok" | "unavailable" };
export type Profile = { id: string; email: string; full_name: string; timezone: string };
type Credential = { token: string; subject: string };

const baseUrl = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000").replace(/\/$/, "");
const listeners = new Set<() => void>();
let credential: Credential | null = null;
let refreshInFlight: { epoch: number; promise: Promise<string> } | null = null;
let sessionAbort = new AbortController();
let epoch = 0;
let signedOut = false;
let cookieAction = 0;
let channel: BroadcastChannel | undefined;

export class ApiError extends Error {
  readonly status: number;
  readonly code?: string;
  readonly runId?: string;

  constructor(status: number, code?: string, runId?: string) {
    super(`API returned ${status}`);
    this.status = status;
    this.code = code;
    this.runId = runId;
  }
}

export function sessionEpoch() { return epoch; }

function resetSession(blockRefresh: boolean, next: Credential | null = null) {
  signedOut = blockRefresh;
  credential = next;
  epoch += 1;
  sessionAbort.abort(new ApiError(401, "session_expired"));
  sessionAbort = new AbortController();
  for (const notify of listeners) notify();
}

export function subscribeSession(notify: () => void) {
  if (!channel && typeof window !== "undefined" && typeof BroadcastChannel !== "undefined") {
    channel = new BroadcastChannel("nexus-session");
    channel.onmessage = ({ data }) => {
      if (data === "logout" || data === "login") resetSession(false);
    };
  }
  listeners.add(notify);
  return () => { listeners.delete(notify); };
}

function sessionGuard(expected: number) {
  if (expected !== epoch || signedOut) throw new ApiError(401, "session_expired");
}

function sessionSignal(signal?: AbortSignal | null) {
  return signal ? AbortSignal.any([signal, sessionAbort.signal]) : sessionAbort.signal;
}

function withSessionCookie<T>(operation: () => Promise<T>): Promise<T> {
  const locks = typeof navigator === "undefined" ? undefined : navigator.locks;
  return locks
    ? Promise.resolve(locks.request("nexus-session-cookie", { signal: AbortSignal.timeout(30_000) }, operation))
    : operation();
}

async function readCredential(response: Response): Promise<Credential> {
  const { access_token: token } = await response.json() as { access_token?: unknown };
  if (typeof token === "string") {
    try {
      const payload = token.split(".")[1]?.replaceAll("-", "+").replaceAll("_", "/") ?? "";
      const { sub, type } = JSON.parse(atob(payload)) as { sub?: unknown; type?: unknown };
      // This hint only scopes client state. The API verifies the token and authorizes requests.
      if (typeof sub === "string" && sub && type === "access") return { token, subject: sub };
    } catch { /* Invalid credentials never become the active session. */ }
  }
  throw new ApiError(502, "session_unavailable");
}

async function refreshAccess(expected: number): Promise<string> {
  sessionGuard(expected);
  const current = refreshInFlight;
  if (current?.epoch === expected) return current.promise;
  if (current) {
    await current.promise.catch(() => undefined);
    sessionGuard(expected);
    return refreshAccess(expected);
  }
  const entry = {
    epoch: expected,
    promise: withSessionCookie(async () => {
      sessionGuard(expected);
      const response = await fetch(`${baseUrl}/api/v1/auth/refresh`, {
        method: "POST", credentials: "include", cache: "no-store", signal: AbortSignal.timeout(12_000),
      });
      sessionGuard(expected);
      if (!response.ok) {
        if (response.status === 401) resetSession(true);
        throw new ApiError(response.status, response.status === 401 ? "session_expired" : "session_unavailable");
      }
      const received = await readCredential(response);
      sessionGuard(expected);
      if (credential && credential.subject !== received.subject) {
        // The shared cookie may have changed before a login notification reached this tab.
        resetSession(false, received);
        throw new ApiError(401, "session_expired");
      }
      credential = received;
      return received.token;
    }).finally(() => {
      if (refreshInFlight === entry) refreshInFlight = null;
    }),
  };
  refreshInFlight = entry;
  return entry.promise;
}

function apiFailure(status: number, text: string) {
  try {
    const payload = JSON.parse(text) as { error?: { code?: string; run_id?: string } };
    return new ApiError(status, payload?.error?.code, payload?.error?.run_id);
  } catch { return new ApiError(status); }
}

async function authenticated<T extends { status: number }>(
  send: (token: string) => Promise<T>, signal?: AbortSignal,
): Promise<T> {
  const expected = epoch;
  sessionGuard(expected);
  const token = credential?.token ?? await refreshAccess(expected);
  sessionGuard(expected);
  signal?.throwIfAborted();
  let response = await send(token);
  sessionGuard(expected);
  if (response.status === 401 && !signal?.aborted) {
    const next = credential && credential.token !== token ? credential.token : await refreshAccess(expected);
    sessionGuard(expected);
    signal?.throwIfAborted();
    response = await send(next);
    sessionGuard(expected);
    if (response.status === 401) resetSession(true);
  }
  return response;
}

export async function authFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const signal = sessionSignal(init.signal);
  const response = await authenticated((token) => {
    const headers = new Headers(init.headers);
    headers.set("Authorization", `Bearer ${token}`);
    if (typeof init.body === "string" && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
    return fetch(`${baseUrl}/api/v1${path}`, { ...init, signal, credentials: "include", cache: "no-store", headers });
  }, signal);
  if (!response.ok) throw apiFailure(response.status, await response.text());
  return response;
}

export async function authRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  const expected = epoch;
  const response = await authFetch(path, { ...init, signal: init.signal ?? AbortSignal.timeout(15_000) });
  const data = response.status === 204 ? undefined : await response.json();
  sessionGuard(expected);
  return data as T;
}

export async function uploadFile<T>(path: string, data: FormData,
  progress: (fraction: number | null) => void, callerSignal?: AbortSignal): Promise<T> {
  const expected = epoch;
  const signal = sessionSignal(callerSignal);
  const result = await authenticated((token) => new Promise<{ status: number; text: string }>((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("POST", `${baseUrl}/api/v1${path}`);
    request.timeout = 120_000;
    request.withCredentials = true;
    request.setRequestHeader("Authorization", `Bearer ${token}`);
    request.upload.onprogress = (event) => progress(event.lengthComputable ? event.loaded / event.total : null);
    request.onload = () => resolve({ status: request.status, text: request.responseText });
    request.onabort = request.onerror = request.ontimeout = () => reject(new Error("Upload interrupted"));
    const abort = () => request.abort();
    request.onloadend = () => signal.removeEventListener("abort", abort);
    signal.addEventListener("abort", abort, { once: true });
    request.send(data);
  }), signal);
  if (result.status < 200 || result.status >= 300) throw apiFailure(result.status, result.text);
  sessionGuard(expected);
  return JSON.parse(result.text) as T;
}

export async function login(email: string, password: string): Promise<void> {
  const action = ++cookieAction;
  resetSession(true);
  await refreshInFlight?.promise.catch(() => undefined);
  return withSessionCookie(async () => {
    if (action !== cookieAction) throw new ApiError(401, "session_expired");
    const response = await fetch(`${baseUrl}/api/v1/auth/login`, {
      method: "POST", credentials: "include", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }), signal: AbortSignal.timeout(15_000),
    });
    if (!response.ok) throw apiFailure(response.status, await response.text());
    const received = await readCredential(response);
    if (action !== cookieAction) throw new ApiError(401, "session_expired");
    resetSession(false, received);
    channel?.postMessage("login");
  });
}

export async function register(email: string, password: string, full_name: string): Promise<void> {
  const response = await fetch(`${baseUrl}/api/v1/auth/register`, {
    method: "POST", headers: { "Content-Type": "application/json" }, cache: "no-store",
    body: JSON.stringify({ email, password, full_name }), signal: AbortSignal.timeout(15_000),
  });
  if (!response.ok) throw apiFailure(response.status, await response.text());
}

export function resendVerification(): Promise<{ delivery: "email" | "local_inbox" }> {
  return authRequest("/auth/verification/resend", { method: "POST", signal: AbortSignal.timeout(35_000) });
}

export function confirmVerification(code: string): Promise<void> {
  return authRequest("/auth/verification/confirm", { method: "POST", body: JSON.stringify({ code }) });
}

export async function logout(): Promise<void> {
  const action = ++cookieAction;
  resetSession(true);
  await refreshInFlight?.promise.catch(() => undefined);
  return withSessionCookie(async () => {
    if (action !== cookieAction) throw new ApiError(401, "session_expired");
    const response = await fetch(`${baseUrl}/api/v1/auth/logout`, {
      method: "POST", credentials: "include", signal: AbortSignal.timeout(12_000),
    });
    if (!response.ok) throw apiFailure(response.status, await response.text());
    if (action !== cookieAction) throw new ApiError(401, "session_expired");
    resetSession(true);
    channel?.postMessage("logout");
  });
}

export async function getBackendHealth(signal?: AbortSignal): Promise<Health> {
  const response = await fetch(`${baseUrl}/api/v1/health/ready`, { signal, cache: "no-store" });
  if (!response.ok) throw new ApiError(response.status);
  return response.json();
}
