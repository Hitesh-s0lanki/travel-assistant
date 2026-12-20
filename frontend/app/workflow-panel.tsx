"use client";

import { useAuiState, type AssistantRuntime } from "@assistant-ui/react";
import { EventSourceParserStream } from "eventsource-parser/stream";
import { useEffect, useRef, useState, type FormEvent } from "react";
import type { PlanProgress } from "./chat-adapter";

export type WorkflowStatus = {
  active: boolean;
  requests: {
    id: string;
    question: string;
    choices: string[];
    expires_at: number | null;
  }[];
  plans: {
    id: string;
    title: string;
    status: string;
    tasks: { key: string; title: string; specialist: string; status: string }[];
    events?: { task_id: string | null; status: string; at: number }[];
  }[];
  updates: { id: string; answer?: string; error?: string }[];
};

const specialistLabels: Record<string, string> = {
  railway_assistant: "Train",
  bus_agent: "Bus",
  flight_agent: "Flight",
  roadway_agent: "Road",
};

const statusLabels: Record<string, string> = {
  running: "In progress",
  queued: "Queued",
  waiting: "Waiting for an answer",
  done: "Complete",
  failed: "Unavailable",
  cancelled: "Cancelled",
  completed: "Complete",
  created: "Plan created",
};

export function InlinePlanProgress({ rounds }: { rounds: PlanProgress[][] }) {
  if (!rounds.length) return null;
  return (
    <section className="workflow-panel" aria-label="Trip plan progress">
      {rounds.map(([plan, ...tasks], index) => {
        const running = !tasks.length || tasks.some((task) => task.status === "queued" || task.status === "running");
        const incomplete = tasks.some((task) => task.status === "failed");
        return (
          <details key={`${plan.plan_id}-${index}`} open={running}>
            <summary>
              {index === 0 ? plan.title : `Follow-up ${index}`} · {running ? "In progress" : incomplete ? "Finished with gaps" : "Complete"}
            </summary>
            <ul>
              {tasks.map((task) => (
                <li key={task.task_id}>{task.task_title} · {statusLabels[task.status]}</li>
              ))}
            </ul>
          </details>
        );
      })}
    </section>
  );
}

export function WorkflowReplies({ runtime, updates }: {
  runtime: AssistantRuntime;
  updates?: WorkflowStatus["updates"];
}) {
  const running = useAuiState((state) => state.thread.isRunning);
  const shown = useRef(new Set<string>());

  useEffect(() => {
    if (running) return;
    for (const update of updates ?? []) {
      const text = update.answer || update.error;
      if (!text || shown.current.has(update.id)) continue;
      shown.current.add(update.id);
      runtime.thread.append({
        role: "assistant",
        content: [{ type: "text", text }],
        metadata: { custom: { workflowError: Boolean(update.error) } },
        startRun: false,
      });
    }
  }, [runtime, running, updates]);
  return null;
}

function InputRequest({ request, resolve, disabled }: {
  request: WorkflowStatus["requests"][number];
  resolve: (id: string, status: "answered" | "cancelled", value?: string) => Promise<void>;
  disabled: boolean;
}) {
  const [value, setValue] = useState("");
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void resolve(request.id, "answered", value.trim());
  }

  return (
    <form className="workflow-form" onSubmit={submit}>
      <label htmlFor={request.id}>{request.question}</label>
      {request.expires_at !== null && (
        <small>Respond by {new Date(request.expires_at * 1000).toLocaleString()}.</small>
      )}
      {request.choices.length ? (
        <select id={request.id} required value={value} onChange={(event) => setValue(event.target.value)}>
          <option value="">Choose an answer</option>
          {request.choices.map((choice) => <option key={choice}>{choice}</option>)}
        </select>
      ) : (
        <input id={request.id} required maxLength={4000} value={value} onChange={(event) => setValue(event.target.value)} />
      )}
      <div className="workflow-actions">
        <button type="submit" disabled={disabled || !value.trim()}>Send answer</button>
        <button type="button" disabled={disabled} onClick={() => void resolve(request.id, "cancelled")}>Cancel request</button>
      </div>
    </form>
  );
}

async function watchWorkflow(
  url: string, signal: AbortSignal, update: (status: WorkflowStatus) => void,
) {
  const response = await fetch(`${url}/events`, { signal, cache: "no-store" });
  if (!response.ok || !response.body || !response.headers.get("content-type")?.startsWith("text/event-stream")) {
    await response.body?.cancel();
    throw new Error("Workflow stream unavailable.");
  }
  const reader = response.body.pipeThrough(new TextDecoderStream())
    .pipeThrough(new EventSourceParserStream()).getReader();
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) throw new Error("Workflow stream disconnected.");
      if (value.event === "done") return;
      if (value.event === "workflow" && !signal.aborted) update(JSON.parse(value.data));
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

export function WorkflowPanel({ conversation, active, status, setStatus }: {
  conversation?: string;
  active: boolean;
  status?: WorkflowStatus;
  setStatus: (value: WorkflowStatus) => void;
}) {
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [disconnected, setDisconnected] = useState(false);
  const [submitting, setSubmitting] = useState<string>();
  const [submitted, setSubmitted] = useState<string>();
  const submittingRef = useRef<string | undefined>(undefined);
  const waiting = status?.active ?? false;
  useEffect(() => {
    if (!conversation || !active) return;
    const controller = new AbortController();
    const { signal } = controller;
    const url = `/api/chat/${conversation}/workflows`;
    let timer: ReturnType<typeof setTimeout>;
    function publish(snapshot: WorkflowStatus) {
      setStatus(snapshot);
      setDisconnected(false);
      if (!snapshot.active) setNotice("");
    }
    async function loadStatus() {
      const response = await fetch(url, { signal, cache: "no-store" });
      if (!response.ok) throw new Error("Workflow status unavailable.");
      const snapshot: WorkflowStatus = await response.json();
      if (!signal.aborted) publish(snapshot);
    }
    async function refresh() {
      try {
        if (waiting) {
          try {
            await watchWorkflow(url, signal, publish);
          } catch {
            if (!signal.aborted) await loadStatus();
          }
        } else {
          await loadStatus();
        }
      } catch {
        if (!signal.aborted && waiting) setDisconnected(true);
      } finally {
        if (!signal.aborted) timer = setTimeout(refresh, waiting ? 2000 : 10000);
      }
    }
    void refresh();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [conversation, active, waiting, setStatus]);

  async function resolve(id: string, decision: "answered" | "cancelled", value?: string) {
    if (submittingRef.current || submitted === id) return;
    submittingRef.current = id;
    setSubmitting(id);
    setError("");
    setNotice("");
    try {
      const response = await fetch(`/api/chat/${conversation}/workflows/${id}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: decision, value }),
      });
      if (!response.ok) {
        const payload = await response.json().catch(() => null);
        throw new Error(typeof payload?.detail === "string" ? payload.detail : "Could not save your response.");
      }
      const saved = await response.json();
      setSubmitted(id);
      if (saved.status === "expired") setNotice("This request expired.");
      else if (saved.status === "answered") setNotice("Answer saved.");
      else if (saved.status === "cancelled") setNotice("Cancellation saved.");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not save your response.");
    } finally {
      submittingRef.current = undefined;
      setSubmitting(undefined);
    }
  }

  if (!status || !(status.plans.length || status.requests.length || status.active || error)) return null;
  return (
    <section className="workflow-panel" aria-label="Background trip planning">
      {status.plans.map((plan) => (
        <details key={plan.id} open={plan.status === "running"}>
          <summary>
            {plan.title} · {plan.status === "completed" && plan.tasks.some((task) => task.status === "failed") ? "Finished with gaps" : statusLabels[plan.status]}
          </summary>
          <ul>
            {plan.tasks.map((task) => (
              <li key={task.key}>{specialistLabels[task.specialist]} · {task.title} · {statusLabels[task.status]}</li>
            ))}
          </ul>
          {!!plan.events?.length && (
            <details className="workflow-activity">
              <summary>Activity</summary>
              <ol>
                {plan.events.map((event, index) => (
                  <li key={index}>
                    <time dateTime={new Date(event.at * 1000).toISOString()}>
                      {new Date(event.at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
                    </time>
                    {" · "}
                    {event.task_id && `${plan.tasks.find((task) => task.key === event.task_id)?.title ?? event.task_id} · `}
                    {statusLabels[event.status]}
                  </li>
                ))}
              </ol>
            </details>
          )}
          {plan.status === "running" && (
            <button type="button" disabled={Boolean(submitting) || submitted === plan.id} onClick={() => void resolve(plan.id, "cancelled")}>Cancel plan</button>
          )}
        </details>
      ))}
      {status.requests.map((request) => (
        <InputRequest key={request.id} request={request} resolve={resolve} disabled={Boolean(submitting) || submitted === request.id} />
      ))}
      {status.active && !status.requests.length && status.plans.every((plan) => plan.status !== "running") && (
        <p role="status">Preparing your reply…</p>
      )}
      {disconnected && <p role="status">Reconnecting to trip progress…</p>}
      {notice && status.active && <p role="status">{notice}</p>}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}
