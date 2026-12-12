"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { NovaShopLogoIcon } from "@/components/NovaShopLogo";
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
    <main className="min-h-screen bg-[#F5F7FB] p-4 sm:p-8 text-[#14243D]">
      <div className="max-w-3xl mx-auto space-y-6">
        {/* Navigation / Header */}
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-4 border-b border-[#E2E8F0]">
          <div className="space-y-2">
            <Link
              href="/"
              className="text-xs font-semibold text-[#2563EB] hover:text-[#1D4ED8] hover:underline inline-flex items-center gap-1"
            >
              ← Back to Support Chat
            </Link>
            <div className="flex items-center gap-3">
              <NovaShopLogoIcon className="w-9 h-9 shrink-0" />
              <div>
                <h1 className="text-xl sm:text-2xl font-bold tracking-tight text-[#14243D]">
                  Document Administration
                </h1>
                <p className="text-xs sm:text-sm text-[#64748B]">
                  Upload documents to index into the knowledge base
                </p>
              </div>
            </div>
          </div>
        </div>

        {/* Document Ingestion Card */}
        <div className="bg-white border border-[#E2E8F0] rounded-3xl p-6 sm:p-8 shadow-[0_6px_24px_rgba(20,36,61,0.05)] space-y-4">
          <h2 className="text-base font-semibold flex items-center gap-2 text-[#14243D]">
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
                ? "border-[#2563EB] bg-[#EFF6FF]"
                : "border-[#E2E8F0] bg-[#F8FAFC]"
            }`}
          >
            <div className="text-4xl mb-3">📄</div>
            <p className="text-sm font-semibold text-[#14243D] mb-1">
              Drag and drop knowledge base documents here, or browse files
            </p>
            <p className="text-xs text-[#64748B] mb-5">
              Supported formats: .PDF, .DOCX, .TXT
            </p>
            <label className="inline-flex items-center px-5 py-2.5 rounded-xl text-xs font-semibold bg-[#2563EB] hover:bg-[#1D4ED8] text-white cursor-pointer transition shadow-xs">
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
              <p className="mt-4 text-xs sm:text-sm font-medium text-[#14243D]">
                {msg}
              </p>
            )}
          </div>
        </div>

        {/* Documents Card */}
        <div className="bg-white border border-[#E2E8F0] rounded-3xl p-6 sm:p-8 shadow-[0_6px_24px_rgba(20,36,61,0.05)] space-y-4">
          <h2 className="text-base font-semibold flex items-center gap-2 text-[#14243D]">
            <span>📚</span> Documents
          </h2>

          {docsError ? (
            <div className="px-4 py-3 rounded-2xl bg-red-50 border border-red-200 text-xs sm:text-sm text-red-700">
              {docsError}
            </div>
          ) : loadingDocs && documents.length === 0 ? (
            <p className="text-xs sm:text-sm text-[#64748B]">
              Loading documents...
            </p>
          ) : documents.length === 0 ? (
            <p className="text-xs sm:text-sm text-[#64748B]">
              No documents uploaded yet.
            </p>
          ) : (
            <div className="divide-y divide-[#E2E8F0] border border-[#E2E8F0] rounded-2xl bg-[#F8FAFC] overflow-hidden">
              {documents.map((doc) => (
                <div
                  key={doc.id}
                  className="px-4 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2 sm:gap-4"
                >
                  <span className="text-sm font-medium text-[#14243D] truncate">
                    📄 {doc.title}
                  </span>
                  <div className="flex items-center flex-wrap gap-2.5 shrink-0">
                    <span
                      className={`text-[11px] font-semibold px-2.5 py-0.5 rounded-full border ${
                        doc.indexed
                          ? "bg-[#14B8A6]/15 text-[#0F766E] border-[#14B8A6]/30"
                          : "bg-amber-50 text-amber-700 border-amber-200"
                      }`}
                    >
                      {doc.indexed ? "Indexed" : "Not searchable"}
                    </span>
                    <span className="text-xs text-[#64748B]">
                      {doc.uploaded_at
                        ? new Date(doc.uploaded_at).toLocaleString()
                        : "Unknown date"}
                    </span>
                    <button
                      type="button"
                      disabled={deletingId === doc.id}
                      onClick={() => handleDelete(doc)}
                      className="px-2.5 py-1 rounded-xl text-xs font-medium border border-[#E2E8F0] bg-white text-[#334155] hover:bg-red-50 hover:text-red-700 hover:border-red-200 disabled:opacity-50 transition cursor-pointer"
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
        <div className="bg-white border border-[#E2E8F0] rounded-3xl p-6 sm:p-8 shadow-[0_6px_24px_rgba(20,36,61,0.05)] space-y-4">
          <h2 className="text-base font-semibold flex items-center gap-2 text-[#14243D]">
            <span>📊</span> Question intents
          </h2>

          {statsError ? (
            <div className="px-4 py-3 rounded-2xl bg-red-50 border border-red-200 text-xs sm:text-sm text-red-700">
              {statsError}
            </div>
          ) : loadingStats && stats === null ? (
            <p className="text-xs sm:text-sm text-[#64748B]">
              Loading question intents...
            </p>
          ) : !stats || stats.intents.length === 0 ? (
            <p className="text-xs sm:text-sm text-[#64748B]">
              No classified questions yet
            </p>
          ) : (
            <>
              <div className="border border-[#E2E8F0] rounded-2xl bg-[#F8FAFC] p-4 space-y-3">
                {stats.intents.map((item) => (
                  <div key={item.intent} className="space-y-1.5">
                    <div className="flex items-center justify-between gap-3 text-xs sm:text-sm">
                      <span className="font-medium text-[#14243D] truncate">
                        {formatIntentLabel(item.intent)}
                      </span>
                      <span className="text-xs text-[#64748B] shrink-0 tabular-nums">
                        {item.percentage}% ({item.count})
                      </span>
                    </div>
                    <div className="h-2.5 w-full rounded-full bg-[#E2E8F0] overflow-hidden">
                      <div
                        className="h-full rounded-full bg-gradient-to-r from-[#2563EB] to-[#14B8A6] transition-all"
                        style={{
                          width: `${Math.min(100, Math.max(0, item.percentage))}%`,
                        }}
                      />
                    </div>
                  </div>
                ))}
              </div>
              <p className="text-xs text-[#64748B]">
                Based on {stats.total} classified questions
              </p>
            </>
          )}
        </div>
      </div>
    </main>
  );
}
