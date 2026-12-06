"use client";

import { useRouter } from "next/navigation";
import { FormEvent, useState } from "react";
import { API_URL, AuthUser, saveAuth } from "@/lib/auth";

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  function switchMode(next: "login" | "register") {
    setMode(next);
    setError("");
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError("");

    if (mode === "register" && password.length < 8) {
      setError("Password must be at least 8 characters.");
      return;
    }

    setSubmitting(true);
    try {
      const endpoint = mode === "login" ? "/api/auth/login" : "/api/auth/register";
      const payload =
        mode === "login" ? { email, password } : { name, email, password };

      const res = await fetch(`${API_URL}${endpoint}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });

      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setError(
          typeof data.detail === "string" ? data.detail : "Authentication failed."
        );
        return;
      }

      saveAuth(data.token as string, data.user as AuthUser);
      router.push("/");
    } catch {
      setError("Network error. Please try again.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="min-h-screen flex items-center justify-center p-4 sm:p-6">
      <div className="w-full max-w-md bg-[var(--bot-bubble-bg)] border border-[var(--border-soft)] rounded-3xl shadow-[0_12px_40px_rgba(52,49,42,0.08)] p-6 sm:p-8 space-y-6">
        <div className="text-center space-y-1">
          <h1 className="text-xl sm:text-2xl font-semibold text-[var(--text-primary)]">
            NovaShop Support
          </h1>
          <p className="text-xs sm:text-sm text-[var(--text-muted)]">
            {mode === "login"
              ? "Sign in to continue your support conversations"
              : "Create an account to start chatting with support"}
          </p>
        </div>

        {/* Mode Switch */}
        <div className="grid grid-cols-2 gap-1 p-1 rounded-2xl bg-[var(--new-chat-bg)] border border-[var(--border-soft)]">
          <button
            type="button"
            onClick={() => switchMode("login")}
            className={`py-2 text-sm font-medium rounded-xl transition cursor-pointer ${
              mode === "login"
                ? "bg-[var(--bot-bubble-bg)] text-[var(--text-primary)] shadow-xs"
                : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
            }`}
          >
            Login
          </button>
          <button
            type="button"
            onClick={() => switchMode("register")}
            className={`py-2 text-sm font-medium rounded-xl transition cursor-pointer ${
              mode === "register"
                ? "bg-[var(--bot-bubble-bg)] text-[var(--text-primary)] shadow-xs"
                : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
            }`}
          >
            Register
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          {mode === "register" && (
            <div className="space-y-1.5">
              <label
                htmlFor="name"
                className="block text-xs font-medium text-[var(--text-secondary)]"
              >
                Name
              </label>
              <input
                id="name"
                type="text"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Your full name"
                className="w-full px-4 py-2.5 text-sm rounded-2xl bg-[var(--input-bg)] border border-[var(--border-soft)] text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:outline-none focus:ring-2 focus:ring-[var(--send-btn-blue)]"
              />
            </div>
          )}

          <div className="space-y-1.5">
            <label
              htmlFor="email"
              className="block text-xs font-medium text-[var(--text-secondary)]"
            >
              Email
            </label>
            <input
              id="email"
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@example.com"
              className="w-full px-4 py-2.5 text-sm rounded-2xl bg-[var(--input-bg)] border border-[var(--border-soft)] text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:outline-none focus:ring-2 focus:ring-[var(--send-btn-blue)]"
            />
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="password"
              className="block text-xs font-medium text-[var(--text-secondary)]"
            >
              Password
            </label>
            <input
              id="password"
              type="password"
              required
              minLength={mode === "register" ? 8 : undefined}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder={
                mode === "register" ? "At least 8 characters" : "Enter your password"
              }
              className="w-full px-4 py-2.5 text-sm rounded-2xl bg-[var(--input-bg)] border border-[var(--border-soft)] text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:outline-none focus:ring-2 focus:ring-[var(--send-btn-blue)]"
            />
          </div>

          {error && (
            <div className="px-3.5 py-2.5 rounded-2xl bg-red-50 border border-red-200 text-xs text-red-700">
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={submitting}
            className="w-full py-2.5 rounded-2xl pastel-send-btn text-white text-sm font-medium shadow-sm hover:opacity-95 disabled:opacity-50 disabled:cursor-not-allowed transition cursor-pointer"
          >
            {submitting
              ? mode === "login"
                ? "Signing in..."
                : "Creating account..."
              : mode === "login"
                ? "Sign In"
                : "Create Account"}
          </button>
        </form>

        <p className="text-center text-[11px] text-[var(--text-muted)]">
          SupportAI prototype
        </p>
      </div>
    </main>
  );
}
