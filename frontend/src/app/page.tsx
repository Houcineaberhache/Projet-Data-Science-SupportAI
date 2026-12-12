"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { NovaShopLogoSidebar } from "@/components/NovaShopLogo";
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

  const userInitial = (user?.name?.trim()?.[0] || "U").toUpperCase();

  return (
    <div className="h-screen flex overflow-hidden bg-[#F5F7FB] text-[#14243D]">
      {/* Mobile Sidebar Backdrop */}
      {sidebarOpen && (
        <div
          onClick={() => setSidebarOpen(false)}
          className="fixed inset-0 z-30 bg-[#14243D]/40 backdrop-blur-[1px] md:hidden"
        />
      )}

      {/* Left Sidebar (Midnight Navy) */}
      <aside
        className={`fixed inset-y-0 left-0 z-40 w-72 flex flex-col bg-[#14243D] text-white transition-transform duration-200 md:static md:translate-x-0 shrink-0 ${
          sidebarOpen ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        {/* Brand Logo */}
        <div className="px-4 pt-5 pb-3">
          <NovaShopLogoSidebar />
        </div>

        {/* New Chat Button */}
        <div className="px-4 pb-4">
          <button
            type="button"
            onClick={handleNewChat}
            className="w-full flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl bg-[#2563EB] hover:bg-[#1D4ED8] text-sm font-semibold text-white shadow-xs transition cursor-pointer"
          >
            <span className="text-base leading-none">+</span>
            <span>New Chat</span>
          </button>
        </div>

        {/* Conversations Label */}
        <div className="px-5 pb-2">
          <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            Conversations
          </p>
        </div>

        {/* Conversations List */}
        <div className="flex-1 overflow-y-auto px-3 space-y-1">
          {conversations.length === 0 ? (
            <div className="px-3 py-8 text-center space-y-2">
              <div className="w-9 h-9 mx-auto rounded-full bg-white/5 border border-white/10 flex items-center justify-center text-slate-400">
                <svg
                  className="w-4 h-4"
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
              </div>
              <p className="text-xs text-slate-400">No conversations yet</p>
            </div>
          ) : (
            conversations.map((conv) => {
              const isActive = conv.id === activeConversationId;
              return (
                <button
                  key={conv.id}
                  type="button"
                  onClick={() => handleSelectConversation(conv.id)}
                  className={`w-full flex items-center gap-2.5 px-3.5 py-2.5 rounded-xl text-left text-sm transition cursor-pointer ${
                    isActive
                      ? "bg-white/15 border border-white/15 text-white font-medium"
                      : "text-slate-300 hover:bg-white/10 hover:text-white border border-transparent"
                  }`}
                >
                  <svg
                    className={`w-4 h-4 shrink-0 ${
                      isActive ? "text-[#14B8A6]" : "text-slate-400"
                    }`}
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
        <div className="p-4 border-t border-white/10 space-y-3">
          {user?.role === "admin" && (
            <Link
              href="/admin"
              className="block w-full text-center px-3.5 py-2 rounded-xl bg-white/10 hover:bg-white/15 border border-white/15 text-xs font-semibold text-white transition"
            >
              Admin Dashboard
            </Link>
          )}
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2.5 min-w-0">
              <div className="w-8 h-8 rounded-full bg-white/15 border border-white/15 flex items-center justify-center text-xs font-semibold text-white shrink-0">
                {userInitial}
              </div>
              <span className="text-xs font-medium text-slate-100 truncate">
                {user?.name || "Account"}
              </span>
            </div>
            <button
              type="button"
              onClick={handleLogout}
              className="text-xs font-medium text-slate-300 hover:text-white px-2.5 py-1 rounded-lg hover:bg-white/10 transition cursor-pointer shrink-0"
            >
              Logout
            </button>
          </div>
        </div>
      </aside>

      {/* Main Chat Area */}
      <main className="flex-1 flex flex-col min-w-0 bg-[#F5F7FB]">
        {/* Header */}
        <header className="px-4 sm:px-8 py-4 border-b border-[#E2E8F0] bg-white/70 backdrop-blur-xs flex items-center gap-3 shrink-0">
          <button
            type="button"
            onClick={() => setSidebarOpen(true)}
            aria-label="Open menu"
            className="md:hidden w-9 h-9 rounded-xl bg-white border border-[#E2E8F0] flex items-center justify-center text-[#14243D] shadow-xs cursor-pointer"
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
          <h1 className="text-base sm:text-lg font-semibold text-[#14243D]">
            NovaShop Support
          </h1>
        </header>

        {/* Chat Stream */}
        <div className="flex-1 overflow-y-auto px-4 sm:px-8 py-6">
          <div className="max-w-3xl mx-auto space-y-5">
            {messages.length === 0 && (
              <div className="min-h-[55vh] flex flex-col justify-center items-center text-center max-w-lg mx-auto py-6">
                <div className="w-14 h-14 rounded-full bg-white border border-[#E2E8F0] flex items-center justify-center text-[#14243D] mb-4 shadow-xs">
                  <svg
                    className="w-6 h-6"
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
                </div>
                <h2 className="text-lg sm:text-xl font-bold text-[#14243D] mb-1.5">
                  How can we help you today?
                </h2>
                <p className="text-xs sm:text-sm text-[#64748B] mb-7">
                  Get instant answers about returns, delivery, warranty, or our store policies.
                </p>

                <div className="w-full space-y-2.5">
                  <p className="text-[11px] font-semibold tracking-wider text-[#64748B] uppercase text-left pl-1">
                    Suggested questions
                  </p>
                  <div className="grid grid-cols-1 gap-2.5">
                    {EXAMPLE_QUESTIONS.map((ex, idx) => (
                      <button
                        key={idx}
                        type="button"
                        onClick={() => handleSend(ex.query)}
                        className="w-full flex items-center gap-3.5 p-3.5 rounded-2xl border border-[#E2E8F0] bg-white hover:border-[#2563EB]/50 hover:shadow-sm text-left transition text-xs sm:text-sm shadow-xs group cursor-pointer"
                      >
                        <span className="text-base p-2 rounded-xl bg-[#F5F7FB] border border-[#E2E8F0]">
                          {ex.icon}
                        </span>
                        <div className="flex-1 min-w-0">
                          <span className="font-semibold text-[#14243D] block truncate">
                            {ex.query}
                          </span>
                          <span className="text-[11px] text-[#64748B]">
                            {ex.label}
                          </span>
                        </div>
                        <span className="text-[#64748B] group-hover:text-[#2563EB] transition font-mono">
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
                className={`flex items-start gap-2.5 ${
                  m.role === "user" ? "justify-end" : "justify-start"
                }`}
              >
                {m.role === "bot" && (
                  <div className="w-7 h-7 rounded-full bg-[#14B8A6] text-white flex items-center justify-center shrink-0 mt-1 shadow-xs">
                    <svg
                      className="w-4 h-4"
                      fill="none"
                      viewBox="0 0 24 24"
                      stroke="currentColor"
                      strokeWidth={2}
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        d="M9.75 17L9 20l-1 1h8l-1-1-.75-3M3 13h18M5 17h14a2 2 0 002-2V5a2 2 0 00-2-2H5a2 2 0 00-2 2v10a2 2 0 002 2z"
                      />
                    </svg>
                  </div>
                )}

                <div
                  className={
                    "max-w-[85%] sm:max-w-[78%] rounded-2xl px-4 py-3 text-sm " +
                    (m.role === "user"
                      ? "bg-[#E8F0FE] text-[#14243D] rounded-br-sm border border-[#D3E3FD]"
                      : "bg-white text-[#14243D] border border-[#E2E8F0] rounded-bl-sm shadow-[0_2px_10px_rgba(20,36,61,0.04)]")
                  }
                >
                  <p className="leading-relaxed whitespace-pre-wrap">{m.text}</p>

                  {m.sources && m.sources.length > 0 && (
                    <div className="mt-3.5 pt-3 border-t border-[#E2E8F0] space-y-2">
                      <p className="text-[11px] font-semibold uppercase tracking-wider text-[#64748B]">
                        Sources & Evidence
                      </p>
                      <div className="space-y-2">
                        {m.sources.map((s, j) => (
                          <div
                            key={j}
                            className="p-3 rounded-xl bg-[#F8FAFC] border border-[#E2E8F0] text-xs text-[#334155]"
                          >
                            <div className="flex items-center justify-between gap-2 mb-1">
                              <span className="font-semibold text-[#14243D] flex items-center gap-1.5 truncate">
                                📄 {s.doc_name}
                              </span>
                              <span className="text-[10px] font-semibold px-2 py-0.5 rounded-full bg-[#14B8A6]/15 text-[#0F766E] border border-[#14B8A6]/30 shrink-0">
                                {Math.round(s.score * 100)}% match
                              </span>
                            </div>
                            <p className="text-[#64748B] leading-normal line-clamp-2">
                              {s.snippet}
                            </p>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </div>

                {m.role === "user" && (
                  <div className="w-7 h-7 rounded-full bg-[#E8F0FE] border border-[#BFDBFE] text-[#2563EB] flex items-center justify-center text-xs font-semibold shrink-0 mt-1">
                    {userInitial}
                  </div>
                )}
              </div>
            ))}

            {/* Typing Indicator */}
            {loading && (
              <div className="flex items-start gap-2.5 justify-start">
                <div className="w-7 h-7 rounded-full bg-[#14B8A6] text-white flex items-center justify-center shrink-0 mt-1 shadow-xs">
                  <svg
                    className="w-4 h-4"
                    fill="none"
                    viewBox="0 0 24 24"
                    stroke="currentColor"
                    strokeWidth={2}
                  >
                    <path
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      d="M9.75 17L9 20l-1 1h8l-1-1-.75-3M3 13h18M5 17h14a2 2 0 002-2V5a2 2 0 00-2-2H5a2 2 0 00-2 2v10a2 2 0 002 2z"
                    />
                  </svg>
                </div>
                <div className="bg-white border border-[#E2E8F0] rounded-2xl rounded-bl-sm px-4 py-3.5 shadow-[0_2px_10px_rgba(20,36,61,0.04)]">
                  <div className="flex items-center gap-1.5">
                    <span
                      className="w-2 h-2 rounded-full bg-[#2563EB] animate-bounce"
                      style={{ animationDelay: "0ms" }}
                    />
                    <span
                      className="w-2 h-2 rounded-full bg-[#2563EB] animate-bounce"
                      style={{ animationDelay: "150ms" }}
                    />
                    <span
                      className="w-2 h-2 rounded-full bg-[#14B8A6] animate-bounce"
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
              className="flex items-center gap-2 bg-white border border-[#E2E8F0] rounded-full pl-5 pr-2 py-1.5 shadow-[0_6px_24px_rgba(20,36,61,0.06)] focus-within:ring-2 focus-within:ring-[#2563EB] focus-within:border-transparent transition"
            >
              <input
                className="flex-1 bg-transparent py-2 text-sm text-[#14243D] placeholder-[#64748B] focus:outline-none"
                placeholder="Ask anything about NovaShop..."
                value={input}
                onChange={(e) => setInput(e.target.value)}
                disabled={loading}
              />
              <button
                type="submit"
                disabled={!input.trim() || loading}
                aria-label="Send"
                className="w-10 h-10 rounded-full bg-[#2563EB] hover:bg-[#1D4ED8] text-white flex items-center justify-center shrink-0 shadow-xs disabled:opacity-40 disabled:cursor-not-allowed transition cursor-pointer"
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
            <div className="mt-2 text-center text-[11px] text-[#64748B]">
              SupportAI prototype
            </div>
          </div>
        </div>
      </main>
    </div>
  );
}
