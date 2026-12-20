import assert from "node:assert/strict";
import test from "node:test";

const response = (value, status = 200) => Response.json(value, { status });
const token = (subject, label) => `e30.${Buffer.from(JSON.stringify({ sub: subject, type: "access" })).toString("base64url")}.${label}`;
const old = token("owner", "old");
const rotated = token("owner", "rotated");

test("simultaneous expired access requests rotate the token once and retry once each", async (t) => {
  const { authRequest, login } = await import("../src/lib/api.ts?parallel-refresh");
  let refreshes = 0;
  const attempts = [];
  let release;
  let bothFailed;
  const failTogether = new Promise((resolve) => { bothFailed = resolve; });
  const waitForRefresh = new Promise((resolve) => { release = resolve; });
  t.mock.method(globalThis, "fetch", async (url, options) => {
    if (url.endsWith("/auth/login")) return response({ access_token: old, token_type: "bearer" });
    if (url.endsWith("/auth/refresh")) {
      refreshes += 1;
      await waitForRefresh;
      return response({ access_token: rotated, token_type: "bearer" });
    }
    const token = options.headers.get("Authorization");
    attempts.push(token);
    if (attempts.filter((value) => value === `Bearer ${old}`).length === 2) bothFailed();
    return token === `Bearer ${old}` ? response({}, 401) : response({ ok: true });
  });
  await login("owner@example.com", "test-password");
  const first = authRequest("/tasks");
  const second = authRequest("/overview");
  await failTogether;
  release();
  assert.deepEqual(await Promise.all([first, second]), [{ ok: true }, { ok: true }]);
  assert.equal(refreshes, 1);
  assert.deepEqual(attempts, [`Bearer ${old}`, `Bearer ${old}`, `Bearer ${rotated}`, `Bearer ${rotated}`]);
});

test("logout rejects responses from the previous session even if transport completes", async (t) => {
  const { authRequest, login, logout, subscribeSession } = await import("../src/lib/api.ts?logout");
  let release;
  let began;
  const pendingResponse = new Promise((resolve) => { release = resolve; });
  const requestBegan = new Promise((resolve) => { began = resolve; });
  let activeSignal;
  t.mock.method(globalThis, "fetch", async (url, options) => {
    if (url.endsWith("/auth/login")) return response({ access_token: old, token_type: "bearer" });
    if (url.endsWith("/auth/logout")) return new Response(null, { status: 204 });
    activeSignal = options.signal;
    began();
    await pendingResponse;
    return response({ private: true });
  });
  let cache = [];
  const unsubscribe = subscribeSession(() => { cache = []; });
  await login("owner@example.com", "test-password");
  cache = ["owner cache"];
  const privateData = authRequest("/tasks");
  const rejected = assert.rejects(privateData, { status: 401, code: "session_expired" });
  await requestBegan;
  await logout();
  assert.equal(activeSignal.aborted, true);
  assert.deepEqual(cache, []);
  release();
  await rejected;
  await assert.rejects(authRequest("/tasks"), { status: 401, code: "session_expired" });
  unsubscribe();
});


test("a different account returned by refresh cannot replay the previous account's write", async (t) => {
  const { authRequest, login, subscribeSession } = await import("../src/lib/api.ts?different-subject");
  const replacement = token("other", "replacement");
  const writes = [];
  let cacheClears = 0;
  const unsubscribe = subscribeSession(() => { cacheClears += 1; });
  t.mock.method(globalThis, "fetch", async (url, options) => {
    if (url.endsWith("/auth/login")) return response({ access_token: old });
    if (url.endsWith("/auth/refresh")) return response({ access_token: replacement });
    const auth = options.headers.get("Authorization");
    if (options.method === "POST") {
      writes.push(auth);
      return response({}, 401);
    }
    assert.equal(auth, `Bearer ${replacement}`);
    return response({ account: "other" });
  });

  await login("owner@example.com", "test-password");
  const before = cacheClears;
  await assert.rejects(authRequest("/tasks", { method: "POST" }), { status: 401, code: "session_expired" });
  assert.deepEqual(writes, [`Bearer ${old}`]);
  assert.equal(cacheClears, before + 1);
  assert.deepEqual(await authRequest("/users/me"), { account: "other" });
  unsubscribe();
});

test("verification uses the server delivery destination and surfaces provider failures", async (t) => {
  const { login, resendVerification } = await import("../src/lib/api.ts?verification");
  let accepted = true;
  t.mock.method(globalThis, "fetch", async (url, options) => {
    if (url.endsWith("/auth/login")) return response({ access_token: old });
    assert.ok(url.endsWith("/auth/verification/resend"));
    assert.equal(options.method, "POST");
    assert.equal(options.headers.get("Authorization"), `Bearer ${old}`);
    assert.equal(options.body, undefined);
    if (accepted) return response({ delivery: "email" }, 202);
    return response({ error: { code: "email_delivery_rejected" } }, 503);
  });
  await login("owner@example.com", "test-password");
  assert.deepEqual(await resendVerification(), { delivery: "email" });
  accepted = false;
  await assert.rejects(resendVerification(), { status: 503, code: "email_delivery_rejected" });
});
