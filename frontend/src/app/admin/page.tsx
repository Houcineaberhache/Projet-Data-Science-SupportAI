"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { authFetch, getToken, getUser } from "@/lib/auth";

type AdminDocument = {
  id: number;
  title: string;
  uploaded_at: string | null;
  text_length: number;
  indexed: boolean;
};

type IntentStat = {
  intent: string;
  count: number;
  percentage: number;
};

type AdminStats = {
  total: number;
  intents: IntentStat[];
};

function formatIntentLabel(intent: string): string {
  const spaced = intent.replace(/_/g, " ").trim();
  if (!spaced) return intent;
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

export default function Admin() {
  const router = useRouter();
  const [authorized, setAuthorized] = useState(false);
  const [msg, setMsg] = useState("");
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [documents, setDocuments] = useState<AdminDocument[]>([]);
  const [loadingDocs, setLoadingDocs] = useState(false);
  const [docsError, setDocsError] = useState("");
  const [stats, setStats] = useState<AdminStats | null>(null);
  const [loadingStats, setLoadingStats] = useState(false);
  const [statsError, setStatsError] = useState("");
  const [deletingId, setDeletingId] = useState<number | null>(null);

  const loadDocuments = useCallback(async () => {
    setLoadingDocs(true);
    setDocsError("");
    try {
      const res = await authFetch("/api/admin/documents");
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        setDocsError(
          typeof err.detail === "string"
            ? err.detail
            : "Failed to load documents."
        );
        return;
      }
      const data = (await res.json()) as AdminDocument[];
      setDocuments(data);
    } catch {
      setDocsError("Network error loading documents.");
    } finally {
      setLoadingDocs(false);
    }
  }, []);

  const loadStats = useCallback(async () => {
    setLoadingStats(true);
    setStatsError("");
    try {
      const res = await authFetch("/api/admin/stats");
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        setStatsError(
          typeof err.detail === "string"
            ? err.detail
            : "Failed to load question intents."
        );
        return;
      }
      const data = (await res.json()) as AdminStats;
      setStats(data);
    } catch {
      setStatsError("Network error loading question intents.");
    } finally {
      setLoadingStats(false);
    }
  }, []);

  useEffect(() => {
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    const user = getUser();
    if (!user || user.role !== "admin") {
      router.replace("/");
      return;
    }
    setAuthorized(true);
    loadDocuments();
    loadStats();
  }, [router, loadDocuments, loadStats]);

  async function upload(file: File) {
    setUploading(true);
    setMsg("Uploading document...");
    const form = new FormData();
    form.append("file", file);
    try {
      const res = await authFetch("/api/admin/upload", {
        method: "POST",
        body: form,
      });
      if (res.ok) {
        const data = await res.json();
        if (data.indexed === false) {
          setMsg(
            "Saved, but not searchable (no text found or search service unavailable)."
          );
        } else {
          setMsg(`Document "${data.title}" saved.`);
        }
        loadDocuments();
      } else {
        const err = await res.json().catch(() => ({}));
        setMsg(`❌ ${err.detail || "Upload failed"}`);
      }
    } catch {
      setMsg("❌ Network error uploading document");
    } finally {
      setUploading(false);
    }
  }

  async function handleDelete(doc: AdminDocument) {
    if (!window.confirm(`Delete "${doc.title}"?`)) {
      return;
    }
    setDeletingId(doc.id);
    setDocsError("");
    try {
      const res = await authFetch(`/api/admin/documents/${doc.id}`, {
        method: "DELETE",
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        setDocsError(
          typeof err.detail === "string"
            ? err.detail
            : "Failed to delete document."
        );
        return;
      }
      loadDocuments();
    } catch {
      setDocsError("Network error deleting document.");
    } finally {
      setDeletingId(null);
    }
  }

  if (!authorized) {
    return null;
  }

  return (
    <main className="min-h-screen p-4 sm:p-8 text-[var(--text-primary)]">
      <div className="max-w-3xl mx-auto space-y-6">
        {/* Navigation / Header */}
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-4 border-b border-[var(--border-soft)]">
          <div>
            <Link
              href="/"
              className="text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:underline inline-flex items-center gap-1 mb-2"
            >
              ← Back to Support Chat
            </Link>
            <h1 className="text-xl sm:text-2xl font-bold tracking-tight flex items-center gap-2 text-[var(--text-primary)]">
              🛠️ Document Administration
            </h1>
            <p className="text-xs sm:text-sm text-[var(--text-muted)]">
              Upload documents to index into the knowledge base
            </p>
          </div>
        </div>

        {/* Document Ingestion Card */}
        <div className="bg-[var(--bot-bubble-bg)] border border-[var(--border-soft)] rounded-3xl p-6 sm:p-8 shadow-[0_10px_32px_rgba(52,49,42,0.06)] space-y-4">
          <h2 className="text-base font-semibold flex items-center gap-2 text-[var(--text-primary)]">
            <span>📥</span> Upload Document
          </h2>
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              const f = e.dataTransfer.files[0];
              if (f) upload(f);
            }}
            className={`border-2 border-dashed rounded-2xl p-8 sm:p-12 text-center transition-all ${
              dragging
                ? "border-[var(--send-btn-blue)] bg-[var(--bg-lavender)]"
                : "border-[var(--border-soft)] bg-[var(--sidebar-active)]"
            }`}
          >
            <div className="text-4xl mb-3">📄</div>
            <p className="text-sm font-medium text-[var(--text-primary)] mb-1">
              Drag and drop knowledge base documents here, or browse files
            </p>
            <p className="text-xs text-[var(--text-muted)] mb-5">
              Supported formats: .PDF, .DOCX, .TXT
            </p>
            <label className="inline-flex items-center px-5 py-2.5 rounded-full text-xs font-medium pastel-send-btn text-white cursor-pointer transition shadow-xs hover:opacity-95">
              {uploading ? "Uploading..." : "Choose File"}
              <input
                type="file"
                accept=".pdf,.docx,.txt"
                disabled={uploading}
                onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])}
                className="hidden"
              />
            </label>
            {msg && (
              <p className="mt-4 text-xs sm:text-sm font-medium text-[var(--text-primary)]">
                {msg}
              </p>
            )}
          </div>
        </div>

        {/* Documents Card */}
        <div className="bg-[var(--bot-bubble-bg)] border border-[var(--border-soft)] rounded-3xl p-6 sm:p-8 shadow-[0_10px_32px_rgba(52,49,42,0.06)] space-y-4">
          <h2 className="text-base font-semibold flex items-center gap-2 text-[var(--text-primary)]">
            <span>📚</span> Documents
          </h2>

          {docsError ? (
            <div className="px-4 py-3 rounded-2xl bg-red-50 border border-red-200 text-xs sm:text-sm text-red-700">
              {docsError}
            </div>
          ) : loadingDocs && documents.length === 0 ? (
            <p className="text-xs sm:text-sm text-[var(--text-muted)]">
              Loading documents...
            </p>
          ) : documents.length === 0 ? (
            <p className="text-xs sm:text-sm text-[var(--text-muted)]">
              No documents uploaded yet.
            </p>
          ) : (
            <div className="divide-y divide-[var(--border-soft)] border border-[var(--border-soft)] rounded-2xl bg-[var(--sidebar-active)] overflow-hidden">
              {documents.map((doc) => (
                <div
                  key={doc.id}
                  className="px-4 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2 sm:gap-4"
                >
                  <span className="text-sm font-medium text-[var(--text-primary)] truncate">
                    📄 {doc.title}
                  </span>
                  <div className="flex items-center flex-wrap gap-2.5 shrink-0">
                    <span
                      className={`text-[11px] font-medium px-2.5 py-0.5 rounded-full border ${
                        doc.indexed
                          ? "bg-emerald-50 text-emerald-700 border-emerald-200"
                          : "bg-amber-50 text-amber-700 border-amber-200"
                      }`}
                    >
                      {doc.indexed ? "Indexed" : "Not searchable"}
                    </span>
                    <span className="text-xs text-[var(--text-muted)]">
                      {doc.uploaded_at
                        ? new Date(doc.uploaded_at).toLocaleString()
                        : "Unknown date"}
                    </span>
                    <button
                      type="button"
                      disabled={deletingId === doc.id}
                      onClick={() => handleDelete(doc)}
                      className="px-2.5 py-1 rounded-xl text-xs font-medium border border-[var(--border-soft)] bg-[var(--bot-bubble-bg)] text-[var(--text-secondary)] hover:bg-red-50 hover:text-red-700 hover:border-red-200 disabled:opacity-50 transition cursor-pointer"
                    >
                      {deletingId === doc.id ? "Deleting..." : "Delete"}
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Question Intents Card */}
        <div className="bg-[var(--bot-bubble-bg)] border border-[var(--border-soft)] rounded-3xl p-6 sm:p-8 shadow-[0_10px_32px_rgba(52,49,42,0.06)] space-y-4">
          <h2 className="text-base font-semibold flex items-center gap-2 text-[var(--text-primary)]">
            <span>📊</span> Question intents
          </h2>

          {statsError ? (
            <div className="px-4 py-3 rounded-2xl bg-red-50 border border-red-200 text-xs sm:text-sm text-red-700">
              {statsError}
            </div>
          ) : loadingStats && stats === null ? (
            <p className="text-xs sm:text-sm text-[var(--text-muted)]">
              Loading question intents...
            </p>
          ) : !stats || stats.intents.length === 0 ? (
            <p className="text-xs sm:text-sm text-[var(--text-muted)]">
              No classified questions yet
            </p>
          ) : (
            <>
              <div className="border border-[var(--border-soft)] rounded-2xl bg-[var(--sidebar-active)] p-4 space-y-3">
                {stats.intents.map((item) => (
                  <div key={item.intent} className="space-y-1.5">
                    <div className="flex items-center justify-between gap-3 text-xs sm:text-sm">
                      <span className="font-medium text-[var(--text-primary)] truncate">
                        {formatIntentLabel(item.intent)}
                      </span>
                      <span className="text-xs text-[var(--text-muted)] shrink-0 tabular-nums">
                        {item.percentage}% ({item.count})
                      </span>
                    </div>
                    <div className="h-2.5 w-full rounded-full bg-[var(--bg-ice)] overflow-hidden">
                      <div
                        className="h-full rounded-full pastel-send-btn transition-all"
                        style={{
                          width: `${Math.min(100, Math.max(0, item.percentage))}%`,
                        }}
                      />
                    </div>
                  </div>
                ))}
              </div>
              <p className="text-xs text-[var(--text-muted)]">
                Based on {stats.total} classified questions
              </p>
            </>
          )}
        </div>
      </div>
    </main>
  );
}
