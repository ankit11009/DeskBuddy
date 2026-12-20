import test from "node:test";
import assert from "node:assert/strict";
import { isEventStream, readEvents } from "../src/lib/sse.ts";

test("SSE reassembles frames, CRLF, multiple data lines and UTF-8 across byte chunks", async () => {
  const bytes = new TextEncoder().encode(
    ': heartbeat\n\nevent: delta\r\ndata: {"text":\r\ndata: "é"}\r\n\r\nevent: done\ndata: {}\n\n',
  );
  const stream = new ReadableStream({
    start(controller) {
      for (const byte of bytes) controller.enqueue(Uint8Array.of(byte));
      controller.close();
    },
  });
  const events = [];
  await readEvents(stream, (event) => events.push(event));
  assert.deepEqual(events, [
    { name: "delta", data: { text: "é" } },
    { name: "done", data: {} },
  ]);
});

test("SSE does not dispatch an unfinished event", async () => {
  const stream = new ReadableStream({
    start(controller) {
      controller.enqueue(new TextEncoder().encode('event: done\ndata: {}\n'));
      controller.close();
    },
  });
  const events = [];
  await readEvents(stream, (event) => events.push(event));
  assert.deepEqual(events, []);
});

test("SSE supports CR-only separators and stops reading after a terminal callback", async () => {
  const encoder = new TextEncoder();
  let cancelled = false;
  const stream = new ReadableStream({
    start(controller) {
      controller.enqueue(encoder.encode("event: done\rdata: {}\r\revent: delta\rdata: broken\r\r"));
    },
    cancel() { cancelled = true; },
  });
  const events = [];
  await readEvents(stream, (event) => { events.push(event); return false; });
  assert.deepEqual(events, [{ name: "done", data: {} }]);
  assert.equal(cancelled, true);
});

test("SSE rejects a frame with no bounded terminator", async () => {
  const stream = new ReadableStream({
    start(controller) {
      controller.enqueue(new TextEncoder().encode("x".repeat(1024 * 1024 + 1)));
      controller.close();
    },
  });
  await assert.rejects(readEvents(stream, () => {}), /frame too large/);
});

test("SSE cancels a connection that stops sending bytes", async () => {
  let cancelled = false;
  const stream = new ReadableStream({ cancel() { cancelled = true; } });
  await assert.rejects(readEvents(stream, () => {}, 5), /timed out/);
  assert.equal(cancelled, true);
});


test("SSE requires the exact event stream media type", () => {
  assert.equal(isEventStream("Text/Event-Stream; charset=utf-8"), true);
  assert.equal(isEventStream("text/event-streaming"), false);
  assert.equal(isEventStream(null), false);
});

test("an invalid UTF-8 sequence interrupts the stream instead of changing the text", async () => {
  const stream = new ReadableStream({
    start(controller) {
      controller.enqueue(Uint8Array.from([0x80]));
      controller.close();
    },
  });
  await assert.rejects(readEvents(stream, () => assert.fail("Unexpected event")), TypeError);
});
