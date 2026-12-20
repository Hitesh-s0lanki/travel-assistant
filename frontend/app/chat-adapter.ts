import type { ChatModelAdapter } from "@assistant-ui/react";
import { EventSourceParserStream } from "eventsource-parser/stream";
import type { WorkflowStatus } from "./workflow-panel";

export type PromptFormat = "og" | "md";

export type AgentUsage = {
  agent: string;
  model_calls: number;
  reported_calls: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  compared_calls: number;
  instruction_characters: Record<PromptFormat, number>;
  estimated_instruction_tokens: Record<PromptFormat, number>;
};

export type TurnUsage = {
  prompt_format: PromptFormat;
  agents: AgentUsage[];
};

export type PlanProgress = {
  plan_id: string;
  title: string;
  status: "created" | "queued" | "running" | "done" | "failed";
  task_id?: string;
  task_title?: string;
};

export function createChatAdapter(
  getPromptFormat: () => PromptFormat,
  initialConversation?: string,
  onWorkflowConversation?: (id: string) => void,
  onWorkflow?: (status: WorkflowStatus) => void,
  onPlanProgress?: (progress: PlanProgress | null) => void,
): ChatModelAdapter {
  let conversationId = initialConversation;

  return {
    async *run({ messages, abortSignal }) {
      const lastMessage = messages.at(-1);
      if (lastMessage?.role !== "user") throw new Error("Expected a user message.");

      const message = lastMessage.content
        .flatMap((part) => (part.type === "text" ? [part.text] : []))
        .join("")
        .trim();
      if (!message) throw new Error("Enter a message to start.");
      onPlanProgress?.(null);

      const response = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
        body: JSON.stringify({
          message,
          conversation_id: conversationId,
          prompt_format: getPromptFormat(),
          include_usage: true,
        }),
        signal: abortSignal,
      });
      const requestId = response.headers.get("X-Request-ID");
      const chatError = (detail: string) =>
        new Error(requestId ? `${detail} (Request ID: ${requestId})` : detail);

      if (!response.ok) {
        if (response.status === 404 && conversationId) {
          throw chatError("This conversation is unavailable. Select New chat to start again.");
        }

        const payload = await response.json().catch(() => null);
        throw chatError(
          typeof payload?.detail === "string"
            ? payload.detail
            : `The travel API returned HTTP ${response.status}.`,
        );
      }

      if (!response.body || !response.headers.get("content-type")?.startsWith("text/event-stream")) {
        await response.body?.cancel();
        throw chatError("The travel API did not return a chat stream.");
      }

      const events = response.body
        .pipeThrough(new TextDecoderStream())
        .pipeThrough(new EventSourceParserStream())
        .getReader();
      let reply = "";
      let usage: TurnUsage | undefined;
      let pendingWorkflow = false;

      try {
        while (true) {
          const { value, done } = await events.read();
          if (done) throw chatError("The connection closed before the agent finished.");

          switch (value.event) {
            case "session": {
              const { conversation_id: id, workflows } = JSON.parse(value.data);
              if (typeof id !== "string" || !id) throw chatError("Invalid conversation ID.");
              conversationId = id;
              if (workflows === true) onWorkflowConversation?.(id);
              break;
            }
            case "text": {
              const { text } = JSON.parse(value.data);
              if (typeof text !== "string") throw chatError("Invalid reply from the travel API.");
              reply += text;
              yield { content: [{ type: "text", text: reply }] };
              break;
            }
            case "error": {
              onPlanProgress?.(null);
              const { message: detail } = JSON.parse(value.data);
              throw chatError(detail || "The assistant could not complete this turn.");
            }
            case "usage":
              usage = JSON.parse(value.data);
              break;
            case "workflow":
              pendingWorkflow = true;
              onWorkflow?.(JSON.parse(value.data));
              break;
            case "plan_progress":
              onPlanProgress?.(JSON.parse(value.data));
              break;
            case "done":
              if (!reply.trim() && !pendingWorkflow) throw chatError("The agent returned no reply text.");
              if (usage || pendingWorkflow) yield { metadata: { custom: { usage, pendingWorkflow } } };
              return;
          }
        }
      } finally {
        if (abortSignal.aborted) onPlanProgress?.(null);
        await events.cancel().catch(() => {});
        events.releaseLock();
      }
    },
  };
}
