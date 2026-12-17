import type { Agent, Message } from "./types";

// Keep the existing account, avatar and thread. Old seat keys remain valid
// provenance for records and are never reassigned in storage.
export const ASSISTANT_SLUG = "navi";
export const ASSISTANT_CHAT = { mode: "router", target: ASSISTANT_SLUG, single_agent: true } as const;

export function assistantOf(agents: Agent[]) {
  return agents.find((agent) => agent.slug === ASSISTANT_SLUG);
}

export function assistantForSource(agents: Agent[], source: string) {
  return agents.some((agent) => agent.slug === source) ? assistantOf(agents) : undefined;
}

// The newest visible answer can differ from the last row in storage. Private
// conversations and the extra evidence in older replies are separate.
export function mainReply(replies: Message[]) {
  return [...replies].reverse().find((message) => message.action || message.meta?.ui_intents?.length
    || message.meta?.trip_archive_candidates?.length || message.action_results?.length) ?? replies[replies.length - 1];
}

export function latestReplyId(messages: Message[]) {
  const replies: Message[] = [];
  for (let i = messages.length - 1; i >= 0; --i) {
    const message = messages[i];
    if (message.mode !== ASSISTANT_CHAT.mode) continue;
    if (message.sender === "user") {
      if (replies.length) break;
    } else if (message.id > 0) replies.unshift(message);
  }
  return mainReply(replies)?.id;
}
