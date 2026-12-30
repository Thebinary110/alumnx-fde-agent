import type {
  AdminConversation, AdminConversationDetail, ConversationDetail, ConversationSummary, KbStatus, ObservabilityData, Overview, Rating,
  TraceDetail, TraceRow, TurnResponse, Usage, User, TraceStep, StageUsage,
} from "./types";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
  let response: Response;
  try {
    response = await fetch(path, { ...init, headers, credentials: "same-origin" });
  } catch {
    throw new ApiError(0, "Can't reach the server. Check your connection and try again.");
  }
  if (response.status === 204) return undefined as T;
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new ApiError(response.status, errorText(body));
  return body as T;
}

function errorText(body: { detail?: unknown } | null): string {
  const detail = body?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((d: { msg: string }) => d.msg).join(". ");
  return "Something went wrong.";
}

export interface Step {
  step: string;
  text: string;
}

const DROPPED = "The connection dropped before the reply arrived.";

/** One turn over server-sent events: `onStep` fires as the agent works, the promise resolves with the finished turn. */
async function streamTurn(path: string, init: RequestInit, onStep: (step: Step) => void): Promise<TurnResponse> {
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
  headers.set("Accept", "text/event-stream");
  let response: Response;
  try {
    response = await fetch(path, { ...init, headers, credentials: "same-origin" });
  } catch {
    throw new ApiError(0, "Can't reach the server. Check your connection and try again.");
  }
  if (!response.ok || !response.body) throw new ApiError(response.status, errorText(await response.json().catch(() => null)));
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    let chunk: ReadableStreamReadResult<Uint8Array>;
    try {
      chunk = await reader.read();
    } catch {
      throw new ApiError(0, DROPPED);
    }
    if (chunk.done) throw new ApiError(0, DROPPED);
    buffer += decoder.decode(chunk.value, { stream: true });
    let cut: number;
    while ((cut = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, cut);
      buffer = buffer.slice(cut + 2);
      let event = "";
      let data = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7);
        else if (line.startsWith("data: ")) data += line.slice(6);
      }
      if (!event || !data) continue; // keep-alive comment
      const payload = JSON.parse(data);
      if (event === "step") onStep(payload as Step);
      else if (event === "done") return payload as TurnResponse;
      else if (event === "error") throw new ApiError(payload.status ?? 500, payload.detail ?? "Something went wrong.");
    }
  }
}

const json = (value: unknown) => JSON.stringify(value);

export const api = {
  me: () => request<User>("/api/auth/me"),
  login: (email: string, password: string) => request<User>("/api/auth/login", { method: "POST", body: json({ email, password }) }),
  signup: (name: string, email: string, password: string) =>
    request<User>("/api/auth/signup", { method: "POST", body: json({ name, email, password }) }),
  logout: () => request<void>("/api/auth/logout", { method: "POST" }),

  conversations: () => request<ConversationSummary[]>("/api/conversations"),
  createConversation: () => request<ConversationSummary>("/api/conversations", { method: "POST" }),
  conversation: (id: string) => request<ConversationDetail>(`/api/conversations/${id}`),
  deleteConversation: (id: string) => request<void>(`/api/conversations/${id}`, { method: "DELETE" }),
  send: (id: string, text: string, onStep: (step: Step) => void) =>
    streamTurn(`/api/conversations/${id}/messages/stream`, { method: "POST", body: json({ text }) }, onStep),
  uploadResume: (id: string, file: File, onStep: (step: Step) => void) => {
    const form = new FormData();
    form.append("file", file);
    return streamTurn(`/api/conversations/${id}/resume/stream`, { method: "POST", body: form }, onStep);
  },
  deleteResume: () => request<void>("/api/resume", { method: "DELETE" }),
  feedback: (messageId: string, rating: Rating) =>
    request<{ rating: Rating }>(`/api/messages/${messageId}/feedback`, { method: "POST", body: json({ rating }) }),
  messageUsage: (messageId: string) =>
    request<Usage & { calls: (StageUsage & { model: string })[]; trace: TraceStep[] }>(`/api/messages/${messageId}/usage`),
  conversationUsage: (id: string) => request<Usage & { user_messages: number }>(`/api/conversations/${id}/usage`),

  overview: (days: number) => request<Overview>(`/api/admin/overview?days=${days}`),
  adminConversations: (days: number) => request<AdminConversation[]>(`/api/admin/conversations?days=${days}`),
  adminConversation: (id: string) => request<AdminConversationDetail>(`/api/admin/conversations/${id}`),
  kb: () => request<KbStatus>("/api/admin/kb"),
  observability: (days: number) => request<ObservabilityData>(`/api/admin/observability?days=${days}`),
  traces: (days: number, only: "all" | "errors" | "slow") => request<TraceRow[]>(`/api/admin/traces?days=${days}&only=${only}`),
  trace: (id: string) => request<TraceDetail>(`/api/admin/traces/${id}`),
  syncKb: () => request<{ changed: boolean; sections: number }>("/api/admin/kb/sync", { method: "POST" }),
};
