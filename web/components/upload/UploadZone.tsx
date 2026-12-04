"use client";

import { useRef, useState } from "react";
import { FileText, LoaderCircle, Upload } from "lucide-react";
import { api, ApiError, type ParseResult, type StatementSummary } from "@/lib/api";
import PreviewDialog from "@/components/upload/PreviewDialog";

const MAX_BYTES = 5 * 1024 * 1024; // same limit as the API

type Props = { compact?: boolean; onImported: (summary: StatementSummary) => void; onError: (e: unknown) => void };
type Preview = { file: File; password?: string; result: ParseResult };

// Step 1: parse the file for a preview (nothing saved). Step 2: the dialog's "Confirm & import" saves it.
export default function UploadZone({ compact, onImported, onError }: Props) {
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [needsPassword, setNeedsPassword] = useState<File | null>(null);
  const [password, setPassword] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);

  async function parse(file: File, pdfPassword?: string) {
    setError(null);
    if (!/\.(csv|pdf)$/i.test(file.name)) return setError("Only .csv and .pdf statements are supported.");
    if (file.size > MAX_BYTES) return setError("File too large (max 5 MB).");
    setBusy(true);
    try {
      const result = await api.parseStatement(file, pdfPassword);
      if (result.count === 0) return setError("No transactions found in this file.");
      setNeedsPassword(null);
      setPreview({ file, password: pdfPassword, result });
    } catch (e) {
      if (e instanceof ApiError && e.status === 400 && /password/i.test(e.message) && file.name.toLowerCase().endsWith(".pdf")) {
        setNeedsPassword(file);
        setError(pdfPassword ? "That password didn't work." : "This PDF is password-protected.");
      } else if (e instanceof ApiError && e.status !== 401 && e.status !== 0) setError(e.message);
      else onError(e);
    } finally {
      setBusy(false);
      if (input.current) input.current.value = ""; // picking the same file again still triggers a change
    }
  }

  const picker = (
    <input
      ref={input}
      type="file"
      accept=".csv,.pdf,text/csv,application/pdf"
      className="sr-only"
      tabIndex={-1}
      aria-hidden
      onChange={(e) => e.target.files?.[0] && parse(e.target.files[0])}
    />
  );

  const dialog = preview && (
    <PreviewDialog
      name={preview.file.name}
      result={preview.result}
      onCancel={() => setPreview(null)}
      onConfirm={async (bankName) => {
        const summary = await api.uploadStatement(preview.file, { password: preview.password, bankName });
        setPreview(null);
        onImported(summary);
      }}
    />
  );

  const passwordForm = needsPassword && (
    <form
      className="mt-3 flex gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        parse(needsPassword, password);
      }}
    >
      <label className="sr-only" htmlFor="pdf-password">
        PDF password
      </label>
      <input
        id="pdf-password"
        type="password"
        autoComplete="off"
        value={password}
        onChange={(e) => setPassword(e.target.value)}
        placeholder="PDF password"
        className="min-w-0 flex-1 rounded border border-border bg-background px-3 py-1.5 text-sm"
      />
      <button disabled={busy || !password} className="rounded border border-border px-3 py-1.5 text-sm disabled:opacity-50">
        Unlock
      </button>
    </form>
  );

  const errorText = error && (
    <p role="alert" className="mt-2 text-sm text-critical">
      {error}
    </p>
  );

  if (compact) {
    return (
      <div className="relative">
        {picker}
        <button
          onClick={() => {
            setError(null);
            setNeedsPassword(null);
            input.current?.click();
          }}
          disabled={busy}
          className="inline-flex items-center gap-1.5 rounded bg-foreground px-3 py-1.5 text-sm text-background disabled:opacity-60"
        >
          {busy ? <LoaderCircle size={16} className="animate-spin" aria-hidden /> : <Upload size={16} aria-hidden />}
          Upload statement
        </button>
        {(error || needsPassword) && (
          <div className="absolute right-0 z-10 mt-2 w-72 rounded border border-border bg-background p-3 shadow-sm">
            {errorText}
            {passwordForm}
          </div>
        )}
        {dialog}
      </div>
    );
  }

  return (
    <div>
      {picker}
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          const file = e.dataTransfer.files[0];
          if (file) parse(file);
        }}
        className={`flex h-full min-h-48 flex-col items-center justify-center gap-3 rounded-lg border-2 border-dashed p-6 text-center ${
          dragging ? "border-foreground bg-background" : "border-border"
        }`}
      >
        {busy ? <LoaderCircle size={28} className="animate-spin text-muted" aria-hidden /> : <FileText size={28} className="text-muted" aria-hidden />}
        <p>
          {busy ? "Reading your statement…" : "Drop a statement here"}
          <span className="block text-sm text-muted">CSV or PDF, up to 5 MB. You see a preview before anything is saved.</span>
        </p>
        <button
          onClick={() => input.current?.click()}
          disabled={busy}
          className="rounded border border-border bg-background px-4 py-2 text-sm font-medium disabled:opacity-50"
        >
          Choose a file
        </button>
      </div>
      {errorText}
      {passwordForm}
      {dialog}
    </div>
  );
}
