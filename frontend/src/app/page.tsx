"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  AuthUser,
  authFetch,
  clearAuth,
  getToken,
  getUser,
} from "@/lib/auth";

type Source = { doc_name: string; snippet: string; score: number };

type Message = {
  role: "user" | "bot";
  text: string;
  sources?: Source[];
};

type Conversation = {
  id: number;
  title: string;
  created_at: string;
};

const EXAMPLE_QUESTIONS = [
  {
    icon: "📦",
    label: "Returns",
    query: "What is your return policy?",
  },
  {
    icon: "🚚",
    label: "Delivery",
    query: "How long does delivery take?",
  },
  {
    icon: "🛡️",
    label: "Warranty",
    query: "What is your warranty policy?",
  },
];

export default function Home() {
  const router = useRouter();
  const [authReady, setAuthReady] = useState(false);
  const [user, setUser] = useState<AuthUser | null>(null);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [activeConversationId, setActiveConversationId] = useState<number | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  const loadConversations = useCallback(async () => {
    try {
      const res = await authFetch("/api/conversations");
      if (res.ok) {
        const data = (await res.json()) as Conversation[];
        setConversations(data);
      }
    } catch {
      // Ignore transient sidebar fetch error
    }
  }, []);

  useEffect(() => {
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    setUser(getUser());
    setAuthReady(true);
    loadConversations();
  }, [router, loadConversations]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading]);

  function handleNewChat() {
    setActiveConversationId(null);
    setMessages([]);
    setSidebarOpen(false);
  }

  async function handleSelectConversation(convId: number) {
    setActiveConversationId(convId);
    setSidebarOpen(false);
    try {
      const res = await authFetch(`/api/conversations/${convId}/messages`);
      if (res.ok) {
        const data = (await res.json()) as Message[];
        setMessages(data);
      }
    } catch {
      // Keep current view on error
    }
  }

  function handleLogout() {
    clearAuth();
    window.location.replace("/login");
  }

  async function handleSend(textToSend?: string) {
    const text = (textToSend ?? input).trim();
    if (!text || loading) return;

    setMessages((m) => [...m, { role: "user", text }]);
    if (!textToSend) setInput("");
    setLoading(true);

    try {
      const body =
        activeConversationId !== null
          ? { message: text, conversation_id: activeConversationId }
          : { message: text };

      const res = await authFetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!res.ok) throw new Error("Server error");
      const data = await res.json();

      setMessages((m) => [
        ...m,
        {
          role: "bot",
          text: data.answer,
          sources: data.sources,
        },
      ]);

      if (typeof data.conversation_id === "number") {
        setActiveConversationId(data.conversation_id);
        loadConversations();
      }
    } catch {
      setMessages((m) => [
        ...m,
        {
          role: "bot",
          text: "We encountered a temporary server error. Please try again.",
        },
      ]);
    } finally {
      setLoading(false);
    }
  }

  if (!authReady) {
    return null;
  }

  return (
    <div className="h-screen flex overflow-hidden text-[var(--text-primary)]">
      {/* Mobile Sidebar Backdrop */}
      {sidebarOpen && (
        <div
          onClick={() => setSidebarOpen(false)}
          className="fixed inset-0 z-30 bg-black/20 backdrop-blur-[1px] md:hidden"
        />
      )}

      {/* Left Sidebar */}
      <aside
        className={`fixed inset-y-0 left-0 z-40 w-72 flex flex-col bg-[var(--sidebar-bg)] backdrop-blur-md border-r border-[var(--border-soft)] transition-transform duration-200 md:static md:translate-x-0 shrink-0 ${
          sidebarOpen ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        {/* Top New Chat Button */}
        <div className="p-4">
          <button
            type="button"
            onClick={handleNewChat}
            className="w-full flex items-center gap-2.5 px-4 py-2.5 rounded-2xl bg-[var(--new-chat-bg)] hover:bg-[var(--bot-bubble-bg)] border border-[var(--border-soft)] text-sm font-medium text-[var(--text-primary)] shadow-xs transition cursor-pointer"
          >
            <span className="text-base leading-none">+</span>
            <span>New Chat</span>
          </button>
        </div>

        {/* Conversations List */}
        <div className="flex-1 overflow-y-auto px-3 space-y-1">
          {conversations.length === 0 ? (
            <p className="px-3 py-2 text-xs text-[var(--text-muted)]">
              No conversations yet
            </p>
          ) : (
            conversations.map((conv) => {
              const isActive = conv.id === activeConversationId;
              return (
                <button
                  key={conv.id}
                  type="button"
                  onClick={() => handleSelectConversation(conv.id)}
                  className={`w-full flex items-center gap-2.5 px-3.5 py-2.5 rounded-2xl text-left text-sm transition cursor-pointer ${
                    isActive
                      ? "bg-[var(--sidebar-active)] border border-[var(--border-soft)] text-[var(--text-primary)] font-medium shadow-xs"
                      : "text-[var(--text-secondary)] hover:bg-white/50 border border-transparent"
                  }`}
                >
                  <svg
                    className="w-4 h-4 shrink-0 text-[var(--text-muted)]"
                    fill="none"
                    viewBox="0 0 24 24"
                    stroke="currentColor"
                    strokeWidth={1.75}
                  >
                    <path
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      d="M8 10h8M8 14h5m-7 6l3.5-3H19a2 2 0 002-2V6a2 2 0 00-2-2H5a2 2 0 00-2 2v9a2 2 0 002 2h1v3z"
                    />
                  </svg>
                  <span className="truncate">{conv.title || "Untitled chat"}</span>
                </button>
              );
            })
          )}
        </div>

        {/* Bottom User Controls */}
        <div className="p-4 border-t border-[var(--border-soft)] space-y-2.5">
          {user?.role === "admin" && (
            <Link
              href="/admin"
              className="block w-full text-center px-3.5 py-2 rounded-2xl bg-[var(--bot-bubble-bg)] hover:bg-[var(--sidebar-active)] border border-[var(--border-soft)] text-xs font-medium text-[var(--text-primary)] transition"
            >
              Admin Dashboard
            </Link>
          )}
          <div className="flex items-center justify-between gap-2 px-1">
            <span className="text-xs font-medium text-[var(--text-secondary)] truncate">
              {user?.name || "Account"}
            </span>
            <button
              type="button"
              onClick={handleLogout}
              className="text-xs font-medium text-[var(--text-muted)] hover:text-[var(--text-primary)] px-2.5 py-1 rounded-xl hover:bg-white/60 transition cursor-pointer shrink-0"
            >
              Logout
            </button>
          </div>
        </div>
      </aside>

      {/* Main Chat Area */}
      <main className="flex-1 flex flex-col min-w-0">
        {/* Header */}
        <header className="px-4 sm:px-8 py-4 flex items-center gap-3 shrink-0">
          <button
            type="button"
            onClick={() => setSidebarOpen(true)}
            aria-label="Open menu"
            className="md:hidden w-9 h-9 rounded-2xl bg-[var(--bot-bubble-bg)] border border-[var(--border-soft)] flex items-center justify-center text-[var(--text-primary)] shadow-xs cursor-pointer"
          >
            <svg
              className="w-5 h-5"
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
              strokeWidth={1.75}
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M4 6h16M4 12h16M4 18h16"
              />
            </svg>
          </button>
          <h1 className="text-base sm:text-lg font-semibold text-[var(--text-secondary)]">
            NovaShop Support
          </h1>
        </header>

        {/* Chat Stream */}
        <div className="flex-1 overflow-y-auto px-4 sm:px-8 py-2">
          <div className="max-w-3xl mx-auto space-y-4">
            {messages.length === 0 && (
              <div className="min-h-[55vh] flex flex-col justify-center items-center text-center max-w-md mx-auto py-8">
                <div className="w-14 h-14 rounded-3xl bg-[var(--bot-bubble-bg)] border border-[var(--border-soft)] flex items-center justify-center text-2xl mb-3 shadow-xs">
                  💬
                </div>
                <h2 className="text-base sm:text-lg font-semibold text-[var(--text-primary)] mb-1">
                  How can we help you today?
                </h2>
                <p className="text-xs sm:text-sm text-[var(--text-muted)] mb-6">
                  Ask about returns, delivery, warranties, or store policies.
                </p>

                <div className="w-full space-y-2">
                  <p className="text-[11px] font-semibold tracking-wider text-[var(--text-muted)] uppercase text-left pl-1">
                    Suggested queries
                  </p>
                  <div className="grid grid-cols-1 gap-2">
                    {EXAMPLE_QUESTIONS.map((ex, idx) => (
                      <button
                        key={idx}
                        type="button"
                        onClick={() => handleSend(ex.query)}
                        className="w-full flex items-center gap-3 p-3.5 rounded-2xl border border-[var(--border-soft)] bg-[var(--bot-bubble-bg)] hover:bg-[var(--sidebar-active)] text-left transition text-xs sm:text-sm shadow-xs group cursor-pointer"
                      >
                        <span className="text-base p-1.5 rounded-xl bg-[var(--new-chat-bg)]">
                          {ex.icon}
                        </span>
                        <div className="flex-1 min-w-0">
                          <span className="font-medium text-[var(--text-primary)] block truncate">
                            {ex.query}
                          </span>
                          <span className="text-[11px] text-[var(--text-muted)]">
                            {ex.label}
                          </span>
                        </div>
                        <span className="text-[var(--text-muted)] group-hover:text-[var(--text-primary)] transition font-mono">
                          →
                        </span>
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            )}

            {messages.map((m, i) => (
              <div
                key={i}
                className={`flex ${m.role === "user" ? "justify-end" : "justify-start"}`}
              >
                <div
                  className={
                    "max-w-[85%] sm:max-w-[76%] rounded-3xl px-5 py-3.5 text-sm " +
                    (m.role === "user"
                      ? "pastel-user-bubble text-[var(--text-primary)] rounded-br-md shadow-xs"
                      : "bg-[var(--bot-bubble-bg)] text-[var(--text-secondary)] border border-[var(--bot-bubble-border)] rounded-bl-md shadow-[0_2px_12px_rgba(52,49,42,0.04)]")
                  }
                >
                  <p className="leading-relaxed whitespace-pre-wrap">{m.text}</p>

                  {m.sources && m.sources.length > 0 && (
                    <div className="mt-3 pt-2.5 border-t border-[var(--border-soft)] space-y-2">
                      <p className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                        Sources & Evidence
                      </p>
                      <div className="space-y-1.5">
                        {m.sources.map((s, j) => (
                          <div
                            key={j}
                            className="p-2.5 rounded-2xl bg-[var(--sidebar-active)] border border-[var(--border-soft)] text-xs text-[var(--text-secondary)]"
                          >
                            <div className="flex items-center justify-between gap-2 mb-1">
                              <span className="font-medium text-[var(--text-primary)] flex items-center gap-1.5 truncate">
                                📄 {s.doc_name}
                              </span>
                              <span className="text-[10px] font-mono px-2 py-0.5 rounded-full bg-[var(--bg-lavender)] text-[var(--text-secondary)] border border-[var(--border-soft)] shrink-0">
                                {Math.round(s.score * 100)}% match
                              </span>
                            </div>
                            <p className="text-[var(--text-muted)] leading-normal line-clamp-2">
                              {s.snippet}
                            </p>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              </div>
            ))}

            {/* Typing Indicator */}
            {loading && (
              <div className="flex justify-start">
                <div className="bg-[var(--bot-bubble-bg)] border border-[var(--bot-bubble-border)] rounded-3xl rounded-bl-md px-5 py-3.5 shadow-[0_2px_12px_rgba(52,49,42,0.04)]">
                  <div className="flex items-center gap-1.5">
                    <span
                      className="w-2 h-2 rounded-full bg-[var(--send-btn-blue)] animate-bounce"
                      style={{ animationDelay: "0ms" }}
                    />
                    <span
                      className="w-2 h-2 rounded-full bg-[var(--send-btn-blue)] animate-bounce"
                      style={{ animationDelay: "150ms" }}
                    />
                    <span
                      className="w-2 h-2 rounded-full bg-[var(--send-btn-peach)] animate-bounce"
                      style={{ animationDelay: "300ms" }}
                    />
                  </div>
                </div>
              </div>
            )}

            <div ref={messagesEndRef} />
          </div>
        </div>

        {/* Bottom Input Area */}
        <div className="px-4 sm:px-8 pb-4 pt-2 shrink-0">
          <div className="max-w-3xl mx-auto">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                handleSend();
              }}
              className="flex items-center gap-2 bg-[var(--input-bg)] border border-[var(--border-soft)] rounded-full pl-5 pr-2 py-1.5 shadow-[0_8px_28px_rgba(52,49,42,0.07)] focus-within:ring-2 focus-within:ring-[var(--send-btn-blue)] transition"
            >
              <input
                className="flex-1 bg-transparent py-2 text-sm text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:outline-none"
                placeholder="Ask anything..."
                value={input}
                onChange={(e) => setInput(e.target.value)}
                disabled={loading}
              />
              <button
                type="submit"
                disabled={!input.trim() || loading}
                aria-label="Send"
                className="w-10 h-10 rounded-full pastel-send-btn text-white flex items-center justify-center shrink-0 shadow-xs hover:opacity-95 disabled:opacity-40 disabled:cursor-not-allowed transition cursor-pointer"
              >
                <svg
                  className="w-4 h-4 translate-x-[1px]"
                  fill="none"
                  viewBox="0 0 24 24"
                  stroke="currentColor"
                  strokeWidth={2}
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    d="M5 12h14M13 5l7 7-7 7"
                  />
                </svg>
              </button>
            </form>
            <div className="mt-2 text-center text-[11px] text-[var(--text-muted)]">
              SupportAI prototype
            </div>
          </div>
        </div>
      </main>
    </div>
  );
}
