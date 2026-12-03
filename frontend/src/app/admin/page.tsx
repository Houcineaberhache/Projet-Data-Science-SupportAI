"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { authFetch, getToken, getUser } from "@/lib/auth";

export default function Admin() {
  const router = useRouter();
  const [authorized, setAuthorized] = useState(false);
  const [msg, setMsg] = useState("");
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);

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
  }, [router]);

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
        setMsg(`Document "${data.title}" saved.`);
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
      </div>
    </main>
  );
}
