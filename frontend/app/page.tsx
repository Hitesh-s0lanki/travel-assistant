"use client";

import {
  AssistantRuntimeProvider,
  AuiIf,
  ComposerPrimitive,
  ErrorPrimitive,
  MessagePrimitive,
  ThreadPrimitive,
  useAuiState,
  useLocalRuntime,
} from "@assistant-ui/react";
import { MarkdownTextPrimitive } from "@assistant-ui/react-markdown";
import {
  ArrowDown, ArrowUp, BusFront, Compass, FileText, Menu, PanelLeftClose, PanelLeftOpen,
  Plane, Route, Square, SquarePen, TrainFront, X,
} from "lucide-react";
import { useCallback, useEffect, useId, useRef, useState, type MouseEvent, type ReactNode, type RefObject } from "react";
import { flushSync } from "react-dom";
import remarkGfm from "remark-gfm";
import { createChatAdapter, type PlanProgress, type PromptFormat, type TurnUsage } from "./chat-adapter";
import { GlassLayer } from "./liquid-glass/glass-layer";
import { sweepFrom, sweepPage } from "./liquid-glass/glass-sweep";
import { formatLabels, TokenDetails } from "./token-details";
import suggestions from "./trip-suggestions.json";
import { InlinePlanProgress, WorkflowPanel, WorkflowReplies, type WorkflowStatus } from "./workflow-panel";

const suggestionIcons: Record<string, typeof Plane> = {
  suggestion_compare_train_flight: Plane,
  suggestion_goa_weekend: BusFront,
  suggestion_mysuru_coorg: TrainFront,
  suggestion_family_road_trip: Route,
};

const composerOptics = {
  refraction: 0.35,
  dispersion: 0,
  light: 0.3,
  inner: 0.2,
  reflection: 0.25,
  mirror: 0,
  cursorLight: false,
  shadow: 0.4,
  borderColor: "#ffffff",
  borderAlpha: 0.55,
};

const formatDescriptions = {
  og: "Loads the instructions relevant to your request to reduce prompt tokens.",
  md: "Loads the full set of Markdown instructions for each model call.",
};

function PromptFormatDialog({ dialog, format, onChange }: {
  dialog: RefObject<HTMLDialogElement | null>;
  format: PromptFormat;
  onChange: (format: PromptFormat) => void;
}) {
  const group = useId();

  return (
    <dialog className="format-dialog" ref={dialog} aria-labelledby={`${group}-title`} aria-describedby={`${group}-description`}>
      <h2 id={`${group}-title`}>Prompt format</h2>
      <p id={`${group}-description`}>Choose how the assistant loads instructions for your next message.</p>
      <fieldset className="format-options">
        <legend className="sr-only">Available prompt formats</legend>
        {(["og", "md"] as const).map((option) => (
          <label className="format-option" key={option}>
            <input
              type="radio" name={group} checked={format === option} onChange={() => onChange(option)}
              aria-labelledby={`${group}-${option}-name`} aria-describedby={`${group}-${option}-description`}
            />
            <span>
              <span className="format-option-name">
                <strong id={`${group}-${option}-name`}>{formatLabels[option]}</strong>
                <span className="format-tag" aria-hidden="true">{option.toUpperCase()}</span>
              </span>
              <span className="format-option-description" id={`${group}-${option}-description`}>{formatDescriptions[option]}</span>
            </span>
          </label>
        ))}
      </fieldset>
      <form method="dialog" className="format-dialog-actions">
        <button type="submit">Done</button>
      </form>
    </dialog>
  );
}

type ChatEntry = { id: number; title: string };

type ChatNavigationProps = {
  chats: ChatEntry[];
  activeId: number;
  collapsed?: boolean;
  format: PromptFormat;
  onNewChat: (event: MouseEvent<HTMLElement>) => void;
  onPromptFormat: () => void;
  onSelect: (id: number) => void;
};

function ChatNavigation({ chats, activeId, collapsed, format, onNewChat, onPromptFormat, onSelect }: ChatNavigationProps) {
  const startedChats = chats.filter((chat) => chat.title);

  return (
    <nav className="chat-navigation" aria-label="Chats">
      <div className="chat-actions">
        <button className="nav-item new-chat" onClick={onNewChat} type="button" aria-label="New chat" title={collapsed ? "New chat" : undefined}>
          <SquarePen aria-hidden="true" size={18} />
          {!collapsed && <span>New chat</span>}
        </button>
        <button
          className="nav-item prompt-format" onClick={onPromptFormat} type="button" aria-haspopup="dialog"
          aria-label={`Prompt format, ${formatLabels[format]} selected`} title={collapsed ? "Prompt format" : undefined}
        >
          {!collapsed && <><FileText aria-hidden="true" size={18} /><span>Prompt format</span></>}
          <span className="format-tag" aria-hidden="true">{format.toUpperCase()}</span>
        </button>
      </div>
      {!collapsed && startedChats.length > 0 && (
        <section className="chat-history" aria-label="Recent chats">
          <h2>Recent chats</h2>
          <ul>
            {startedChats.map(({ id, title }) => (
              <li key={id}>
                <button
                  aria-current={id === activeId ? "true" : undefined}
                  className="nav-item chat-link"
                  onClick={() => onSelect(id)}
                  title={title}
                  type="button"
                >
                  {title}
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </nav>
  );
}

function UserMessage() {
  return (
    <MessagePrimitive.Root className="message message-user">
      <div className="user-bubble"><MessagePrimitive.Parts /></div>
    </MessagePrimitive.Root>
  );
}

function MarkdownText() {
  return <MarkdownTextPrimitive className="markdown" remarkPlugins={[remarkGfm]} skipHtml />;
}

function AssistantMessage() {
  const status = useAuiState((state) => state.message.status);
  const empty = useAuiState((state) => state.message.content.length === 0);
  const metadata = useAuiState((state) => state.message.metadata.custom);
  const usage = metadata?.usage as TurnUsage | undefined;

  if (empty && metadata?.pendingWorkflow && !usage) return null;

  return (
    <MessagePrimitive.Root className="message message-assistant">
      <span className="assistant-icon"><Compass aria-hidden="true" size={18} /></span>
      <div className="reply">
        {empty && status?.type === "running" && <p className="message-status" role="status">Planning your reply…</p>}
        <div role={metadata?.workflowError ? "alert" : undefined} className={metadata?.workflowError ? "message-error" : undefined}>
          <MessagePrimitive.Parts components={{ Text: MarkdownText }} />
        </div>
        {usage && <TokenDetails usage={usage} />}
        {status?.type === "incomplete" && status.reason === "error" && (
          <ErrorPrimitive.Root className="message-error">
            <ErrorPrimitive.Message />
          </ErrorPrimitive.Root>
        )}
        {status?.type === "incomplete" && status.reason === "cancelled" && (
          <p className="message-status">Reply stopped.</p>
        )}
      </div>
    </MessagePrimitive.Root>
  );
}

function ChatThread({ id, onTitle, workflow, waiting, saved }: {
  id: number;
  onTitle: (id: number, title: string) => void;
  workflow: ReactNode;
  waiting: boolean;
  saved: boolean;
}) {
  const empty = useAuiState((state) => state.thread.isEmpty);
  const welcome = empty && !saved;
  const input = useRef<HTMLTextAreaElement>(null);
  const firstMessage = useAuiState((state) => state.thread.messages.find((message) => message.role === "user"));

  useEffect(() => {
    const title = firstMessage?.content
      .flatMap((part) => (part.type === "text" ? [part.text] : []))
      .join("")
      .replace(/\s+/g, " ")
      .trim();

    if (title) onTitle(id, title.length > 72 ? `${title.slice(0, 71)}…` : title);
  }, [firstMessage, id, onTitle]);

  return (
    <ThreadPrimitive.Root className="chat" data-empty={welcome}>
      {welcome ? (
        <section className="welcome">
          <h1>Where are you headed?</h1>
          <p>Share your destination, travel dates, or what matters most.</p>
        </section>
      ) : <h1 className="sr-only">Travel chat</h1>}
      <ThreadPrimitive.Viewport className="viewport">
        <div className="thread">
          <ThreadPrimitive.Messages components={{ UserMessage, AssistantMessage }} />
        </div>
      </ThreadPrimitive.Viewport>
      {workflow}
      <div className="composer-area">
        {!empty && (
          <ThreadPrimitive.ScrollToBottom className="scroll-bottom" aria-label="Scroll to latest message">
            <ArrowDown aria-hidden="true" size={18} />
          </ThreadPrimitive.ScrollToBottom>
        )}
        <ComposerPrimitive.Root className="composer" data-glass-host={welcome ? "" : undefined}>
          {welcome && <GlassLayer tint={0.8} blur={8} swell={false} optics={composerOptics} />}
          <label className="sr-only" htmlFor={`trip-message-${id}`}>Ask about your trip</label>
          <ComposerPrimitive.Input
            id={`trip-message-${id}`}
            ref={input}
            className="composer-input"
            placeholder={waiting ? "Waiting for the background plan…" : "Ask about your trip…"}
            rows={1}
            disabled={waiting}
          />
          <AuiIf condition={(state) => !state.thread.isRunning}>
            <ComposerPrimitive.Send className="send" aria-label="Send message" disabled={waiting}>
              <ArrowUp aria-hidden="true" size={20} />
            </ComposerPrimitive.Send>
          </AuiIf>
          <AuiIf condition={(state) => state.thread.isRunning}>
            <ComposerPrimitive.Cancel className="send" aria-label="Stop reply">
              <Square aria-hidden="true" size={14} fill="currentColor" />
            </ComposerPrimitive.Cancel>
          </AuiIf>
        </ComposerPrimitive.Root>
      </div>
      {welcome && (
        <section className="suggestions" aria-label="Trip ideas">
          <div className="suggestion-grid">
            {suggestions.map(({ id: suggestionId, label, prompt }) => {
              const Icon = suggestionIcons[suggestionId] ?? Route;
              return (
                <ThreadPrimitive.Suggestion
                  className="suggestion"
                  key={suggestionId}
                  prompt={prompt}
                  send={false}
                  onClick={() => input.current?.focus()}
                >
                  <Icon aria-hidden="true" size={16} />
                  <span>{label}</span>
                </ThreadPrimitive.Suggestion>
              );
            })}
          </div>
        </section>
      )}
    </ThreadPrimitive.Root>
  );
}

function Chat({ id, active, onTitle, getPromptFormat, header, initialConversation }: {
  id: number;
  active: boolean;
  onTitle: (id: number, title: string) => void;
  getPromptFormat: () => PromptFormat;
  header: ReactNode;
  initialConversation?: string;
}) {
  const [conversation, setConversation] = useState(initialConversation);
  const [workflow, setWorkflow] = useState<WorkflowStatus>();
  const [planRounds, setPlanRounds] = useState<PlanProgress[][]>([]);
  const [adapter] = useState(() => createChatAdapter(
    getPromptFormat, initialConversation, setConversation, setWorkflow,
    (event) => setPlanRounds((current) => {
      if (!event) return [];
      if (event.status === "created") return [...current, [event]];
      const round = current.at(-1);
      if (!round) return current;
      const existing = round.findIndex((task) => task.task_id === event.task_id);
      const updated = existing === -1
        ? [...round, event]
        : round.map((task, index) => index === existing ? event : task);
      return [...current.slice(0, -1), updated];
    }),
  ));
  const runtime = useLocalRuntime(adapter);

  useEffect(() => {
    if (!active || !conversation) return;
    const url = new URL(window.location.href);
    url.searchParams.set("conversation", conversation);
    window.history.replaceState(null, "", url);
  }, [active, conversation]);

  return (
    <section className="chat-panel" hidden={!active} aria-label="Conversation">
      <AssistantRuntimeProvider runtime={runtime}>
        {header}
        <WorkflowReplies runtime={runtime} updates={workflow?.updates} />
        <ChatThread
          id={id}
          onTitle={onTitle}
          waiting={workflow?.active ?? false}
          saved={Boolean(initialConversation)}
          workflow={
            <>
              <InlinePlanProgress rounds={planRounds} />
              <WorkflowPanel conversation={conversation} active={active} status={workflow} setStatus={setWorkflow} />
            </>
          }
        />
      </AssistantRuntimeProvider>
    </section>
  );
}

export default function Home() {
  const [chats, setChats] = useState<ChatEntry[]>([{ id: 0, title: "" }]);
  const [activeId, setActiveId] = useState(0);
  const [collapsed, setCollapsed] = useState(false);
  const [format, setFormat] = useState<PromptFormat>("og");
  const selectedFormat = useRef<PromptFormat>("og");
  const getPromptFormat = useCallback(() => selectedFormat.current, []);
  const nextId = useRef(1);
  const chatSelection = useRef(0);
  const drawer = useRef<HTMLDialogElement>(null);
  const formatDialog = useRef<HTMLDialogElement>(null);
  const [restored, setRestored] = useState<string>();

  useEffect(() => {
    const id = new URLSearchParams(window.location.search).get("conversation");
    if (!id || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(id)) return;
    setRestored(id);
    setChats([{ id: 0, title: "Saved trip" }]);
  }, []);

  useEffect(() => {
    const desktop = window.matchMedia("(min-width: 48rem)");
    const closeOnDesktop = () => {
      if (desktop.matches) drawer.current?.close();
    };
    desktop.addEventListener("change", closeOnDesktop);
    return () => desktop.removeEventListener("change", closeOnDesktop);
  }, []);

  const onTitle = useCallback((id: number, title: string) => {
    setChats((current) => current.map((chat) => chat.id === id ? { ...chat, title } : chat));
  }, []);

  function selectChat(id: number) {
    chatSelection.current++;
    if (id !== activeId) {
      const url = new URL(window.location.href);
      url.searchParams.delete("conversation");
      window.history.replaceState(null, "", url);
    }
    setActiveId(id);
    drawer.current?.close();
  }

  function newChat(event: MouseEvent<HTMLElement>) {
    const draft = chats.find((chat) => !chat.title);
    if (draft?.id === activeId) {
      drawer.current?.close();
      return;
    }

    const control = event.currentTarget;
    const fromDrawer = drawer.current?.contains(control);
    const origin = sweepFrom(control, "center");
    if (fromDrawer) drawer.current?.close();

    const selection = ++chatSelection.current;
    const openChat = () => {
      // A newer navigation can happen before the sweep commits the new draft.
      if (selection !== chatSelection.current) return;
      const id = draft?.id ?? nextId.current++;
      if (!draft) setChats((current) => [{ id, title: "" }, ...current]);
      selectChat(id);
    };

    if (!sweepPage({
      ...origin,
      keep: fromDrawer ? undefined : origin.keep,
      under: null,
      colors: ["#24604c", "#50a386", "#9cdbba", "#e5f8e3"],
      work: Promise.resolve(),
      change: () => flushSync(openChat),
    })) {
      openChat();
    }
  }

  function changePromptFormat(next: PromptFormat) {
    selectedFormat.current = next;
    setFormat(next);
  }

  const navigation = {
    chats, activeId, format, onNewChat: newChat, onSelect: selectChat,
    onPromptFormat: () => formatDialog.current?.showModal(),
  };
  const SidebarIcon = collapsed ? PanelLeftOpen : PanelLeftClose;
  const sidebarLabel = collapsed ? "Expand sidebar" : "Collapse sidebar";
  const header = (
    <header className="topbar">
      <button className="icon-button mobile-button" type="button" aria-label="Open chats" aria-haspopup="dialog" onClick={() => drawer.current?.showModal()}>
        <Menu aria-hidden="true" size={22} />
      </button>
      <span className="wordmark">Travel Assistant</span>
      <button className="icon-button mobile-button mobile-new-chat" type="button" aria-label="New chat" onClick={newChat}>
        <SquarePen aria-hidden="true" size={19} />
      </button>
    </header>
  );

  return (
    <div className="workspace">
      <a className="skip-link" href="#travel-chat">Skip to chat</a>
      <aside className="sidebar" data-collapsed={collapsed} aria-label="Chat sidebar">
        <div className="sidebar-header">
          {!collapsed && <span className="brand-icon"><Compass aria-hidden="true" size={25} /></span>}
          <button className="icon-button sidebar-toggle" type="button" aria-label={sidebarLabel} title={sidebarLabel} onClick={() => setCollapsed(!collapsed)}>
            <SidebarIcon aria-hidden="true" size={19} />
          </button>
        </div>
        <ChatNavigation {...navigation} collapsed={collapsed} />
      </aside>
      <main className="main" id="travel-chat" tabIndex={-1}>
        {chats.map(({ id }) => (
          <Chat key={id === 0 && restored ? restored : id} id={id} active={id === activeId} onTitle={onTitle} getPromptFormat={getPromptFormat} header={header} initialConversation={id === 0 ? restored : undefined} />
        ))}
      </main>
      <dialog
        className="drawer"
        aria-label="Chat sidebar"
        ref={drawer}
        onClick={(event) => {
          if (event.target === event.currentTarget) drawer.current?.close();
        }}
      >
        <div className="drawer-body">
          <div className="sidebar-header">
            <span className="brand-icon"><Compass aria-hidden="true" size={25} /></span>
            <button className="icon-button" type="button" aria-label="Close chats" onClick={() => drawer.current?.close()}>
              <X aria-hidden="true" size={20} />
            </button>
          </div>
          <ChatNavigation {...navigation} />
        </div>
      </dialog>
      <PromptFormatDialog dialog={formatDialog} format={format} onChange={changePromptFormat} />
    </div>
  );
}
