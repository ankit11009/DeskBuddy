export type ServerEvent = { name: string; data: unknown };
export function isEventStream(contentType: string | null): boolean {
  return contentType?.split(";", 1)[0].trim().toLowerCase() === "text/event-stream";
}

const maxFrameSize = 1024 * 1024;

export class EventParser {
  private buffer = "";
  private name = "message";
  private lines: string[] = [];
  private size = 0;
  private skipLineFeed = false;

  *push(text: string): Generator<ServerEvent> {
    if (this.skipLineFeed && text) {
      if (text.startsWith("\n")) text = text.slice(1);
      this.skipLineFeed = false;
    }
    this.buffer += text;
    let start = 0;
    const breaks = /\r\n|[\r\n]/g;
    for (let match = breaks.exec(this.buffer); match; match = breaks.exec(this.buffer)) {
      const line = this.buffer.slice(start, match.index);
      start = breaks.lastIndex;
      this.skipLineFeed = match[0] === "\r" && start === this.buffer.length;
      this.size += line.length + 1;
      if (this.size > maxFrameSize) throw new Error("Stream frame too large");
      if (line === "") {
        const event = this.lines.length
          ? { name: this.name, data: JSON.parse(this.lines.join("\n")) } : null;
        this.name = "message";
        this.lines = [];
        this.size = 0;
        if (event) yield event;
      } else if (!line.startsWith(":")) {
        const colon = line.indexOf(":");
        const field = colon < 0 ? line : line.slice(0, colon);
        const value = colon < 0 ? "" : line.slice(colon + 1).replace(/^ /, "");
        if (field === "event") this.name = value;
        if (field === "data") this.lines.push(value);
      }
    }
    this.buffer = this.buffer.slice(start);
    if (this.size + this.buffer.length > maxFrameSize) throw new Error("Stream frame too large");
  }
}

export async function readEvents(
  body: ReadableStream<Uint8Array>, onEvent: (event: ServerEvent) => boolean | void,
  idleTimeoutMs = 30_000,
): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder("utf-8", { fatal: true });
  const parser = new EventParser();
  try {
    while (true) {
      let timer: ReturnType<typeof setTimeout> | undefined;
      const idle = new Promise<never>((_, reject) => {
        timer = setTimeout(() => reject(new Error("Stream timed out")), idleTimeoutMs);
      });
      const { value, done } = await Promise.race([reader.read(), idle])
        .finally(() => clearTimeout(timer));
      for (const event of parser.push(decoder.decode(value, { stream: !done }))) {
        if (onEvent(event) === false) return;
      }
      if (done) break;
    }
  } finally {
    void reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}
