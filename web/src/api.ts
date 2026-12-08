import type { ChatStreamDone, ChatStreamPacket } from "./types";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

let csrf = "";
export const setCsrf = (value: string) => {
  csrf = value;
};

export async function api<T = unknown>(
  path: string,
  method = "GET",
  body?: unknown,
  extraHeaders?: Record<string, string>,
): Promise<T> {
  const response = await fetch(path, {
    method,
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-Orbit-CSRF": csrf, ...(extraHeaders ?? {}) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const data = await response.json();
      detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    } catch {
      /* keep status text */
    }
    throw new ApiError(response.status, detail);
  }
  return (await response.json()) as T;
}

export async function apiStream(
  path: string,
  body: unknown,
  onPacket: (packet: ChatStreamPacket) => void,
  signal?: AbortSignal,
): Promise<ChatStreamDone> {
  const response = await fetch(path, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", "Accept": "text/event-stream", "X-Orbit-CSRF": csrf },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new ApiError(response.status, typeof data?.detail === "string" ? data.detail : response.statusText);
  }
  if (!response.body || !response.headers.get("Content-Type")?.includes("text/event-stream")) {
    throw new ApiError(502, "The chat response is not an event stream.");
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const part = await reader.read();
      buffer += decoder.decode(part.value, { stream: !part.done });
      let boundary = /\r?\n\r?\n/.exec(buffer);
      while (boundary) {
        const data = buffer.slice(0, boundary.index).split(/\r?\n/)
          .filter((line) => line.startsWith("data:"))
          .map((line) => line.slice(5).replace(/^ /, "")).join("\n");
        buffer = buffer.slice(boundary.index + boundary[0].length);
        if (data) {
          let packet: ChatStreamPacket;
          try {
            packet = JSON.parse(data) as ChatStreamPacket;
          } catch {
            throw new ApiError(502, "The chat stream returned an invalid event.");
          }
          if (packet.type === "error") throw new ApiError(packet.status, packet.detail);
          onPacket(packet);
          if (packet.type === "done") return packet;
        }
        boundary = /\r?\n\r?\n/.exec(buffer);
      }
      if (part.done) throw new ApiError(502, "The chat stream ended before completion.");
    }
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}
