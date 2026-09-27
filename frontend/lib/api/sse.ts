export interface SseMessage {
  event: string;
  data: string;
  id?: string;
}

/**
 * Incremental Server-Sent Events parser (WHATWG event-stream format).
 * Handles events split across chunk boundaries, multi-line `data:` fields,
 * CRLF / CR / LF line endings, comments and a UTF-8 BOM.
 */
export class SseParser {
  private buffer = "";
  private eventName = "";
  private dataLines: string[] = [];
  private lastId: string | undefined;
  private started = false;
  private pendingCR = false;

  /** Feed a decoded text chunk; returns the complete events it finished. */
  push(chunk: string): SseMessage[] {
    let text = chunk;
    if (!this.started) {
      if (text.length === 0) return [];
      this.started = true;
      if (text.charCodeAt(0) === 0xfeff) text = text.slice(1);
    }
    if (this.pendingCR && text.startsWith("\n")) text = text.slice(1);
    this.pendingCR = false;
    this.buffer += text;

    const messages: SseMessage[] = [];
    let start = 0;
    for (let index = 0; index < this.buffer.length; index += 1) {
      const char = this.buffer[index];
      if (char !== "\n" && char !== "\r") continue;
      const line = this.buffer.slice(start, index);
      if (char === "\r") {
        if (index + 1 < this.buffer.length) {
          if (this.buffer[index + 1] === "\n") index += 1;
        } else {
          this.pendingCR = true;
        }
      }
      start = index + 1;
      const message = this.processLine(line);
      if (message) messages.push(message);
    }
    this.buffer = this.buffer.slice(start);
    return messages;
  }

  /** Flush a trailing event when the stream ends without a blank line. */
  finish(): SseMessage[] {
    const messages: SseMessage[] = [];
    if (this.buffer.length > 0) {
      const message = this.processLine(this.buffer);
      if (message) messages.push(message);
      this.buffer = "";
    }
    const trailing = this.dispatch();
    if (trailing) messages.push(trailing);
    return messages;
  }

  private processLine(line: string): SseMessage | null {
    if (line === "") return this.dispatch();
    if (line.startsWith(":")) return null;
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") this.eventName = value;
    else if (field === "data") this.dataLines.push(value);
    else if (field === "id" && !value.includes("\0")) this.lastId = value;
    return null;
  }

  private dispatch(): SseMessage | null {
    if (this.dataLines.length === 0) {
      this.eventName = "";
      return null;
    }
    const message: SseMessage = {
      event: this.eventName || "message",
      data: this.dataLines.join("\n"),
      ...(this.lastId !== undefined ? { id: this.lastId } : {}),
    };
    this.eventName = "";
    this.dataLines = [];
    return message;
  }
}

/** Read a byte stream and yield parsed SSE messages as they arrive. */
export async function* readSse(stream: ReadableStream<Uint8Array>): AsyncGenerator<SseMessage> {
  const reader = stream.getReader();
  const decoder = new TextDecoder("utf-8");
  const parser = new SseParser();
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      for (const message of parser.push(decoder.decode(value, { stream: true }))) yield message;
    }
    for (const message of parser.push(decoder.decode())) yield message;
    for (const message of parser.finish()) yield message;
  } finally {
    reader.releaseLock();
  }
}
