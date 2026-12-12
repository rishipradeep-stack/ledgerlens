"use client";

import { useEffect, useId, useRef, useState } from "react";
import { Eye, EyeOff, FileText, LoaderCircle, Lock, Upload, X } from "lucide-react";
import { api, ApiError, type ParseResult, type StatementSummary } from "@/lib/api";
import PreviewDialog from "@/components/upload/PreviewDialog";

const MAX_BYTES = 5 * 1024 * 1024; // same limit as the API

type Props = { compact?: boolean; onImported: (summary: StatementSummary) => void; onError: (e: unknown) => void };
type Preview = { file: File; password?: string; result: ParseResult };

// Step 1: parse the file for a preview (nothing saved). Step 2: the dialog's "Confirm & import" saves it.
export default function UploadZone({ compact, onImported, onError }: Props) {
  const input = useRef<HTMLInputElement>(null);
  const upfrontPasswordId = useId();
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [needsPassword, setNeedsPassword] = useState<File | null>(null);
  const [passwordError, setPasswordError] = useState<string | null>(null);
  const [password, setPassword] = useState("");
  const [showUpfrontPassword, setShowUpfrontPassword] = useState(false);
  const [preview, setPreview] = useState<Preview | null>(null);

  async function parse(file: File, pdfPassword?: string) {
    setError(null);
    setPasswordError(null);
    if (!/\.(csv|pdf)$/i.test(file.name)) return setError("Only .csv and .pdf statements are supported.");
    if (file.size > MAX_BYTES) return setError("File too large (max 5 MB).");
    const activePassword = pdfPassword !== undefined ? pdfPassword : password || undefined;
    setBusy(true);
    try {
      const result = await api.parseStatement(file, activePassword);
      if (result.count === 0) return setError("No transactions found in this file.");
      setNeedsPassword(null);
      setPasswordError(null);
      setPreview({ file, password: activePassword, result });
    } catch (e) {
      if (e instanceof ApiError && e.status === 400 && /password/i.test(e.message) && file.name.toLowerCase().endsWith(".pdf")) {
        setNeedsPassword(file);
        setPasswordError(activePassword ? "That password didn't work. Please check it and try again." : null);
      } else if (e instanceof ApiError && e.status !== 401 && e.status !== 0) {
        setNeedsPassword(null);
        setError(e.message);
      } else {
        setNeedsPassword(null);
        onError(e);
      }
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
        setPassword("");
        onImported(summary);
      }}
    />
  );

  const passwordModal = needsPassword && (
    <PasswordDialog
      filename={needsPassword.name}
      busy={busy}
      initialPassword={password}
      error={passwordError}
      onCancel={() => {
        setNeedsPassword(null);
        setPasswordError(null);
        setPassword("");
      }}
      onSubmit={(entered) => {
        setPassword(entered);
        parse(needsPassword, entered);
      }}
    />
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
            setPasswordError(null);
            input.current?.click();
          }}
          disabled={busy}
          className="inline-flex items-center gap-1.5 rounded-sm bg-foreground px-3 py-1.5 text-sm text-background disabled:opacity-60"
        >
          {busy ? <LoaderCircle size={16} className="animate-spin" aria-hidden /> : <Upload size={16} aria-hidden />}
          Upload statement
        </button>
        {error && (
          <div className="absolute right-0 z-10 mt-2 w-72 rounded-sm border border-border bg-background p-3 shadow-sm">
            {errorText}
          </div>
        )}
        {passwordModal}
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
        className={`flex h-full min-h-48 flex-col items-center justify-center gap-3  border-2 border-dashed p-6 text-center ${
          dragging ? "border-foreground bg-background" : "border-border"
        }`}
      >
        {busy ? <LoaderCircle size={28} className="animate-spin text-muted" aria-hidden /> : <FileText size={28} className="text-muted" aria-hidden />}
        <p>
          {busy ? "Reading your statement…" : "Drop a statement here"}
          <span className="block text-sm text-muted">CSV or PDF, up to 5 MB. You see a preview before anything is saved.</span>
        </p>
        <div className="flex w-full max-w-xs items-center gap-1.5 rounded-sm border border-border bg-background px-2.5 py-1.5 text-left">
          <Lock size={14} className="shrink-0 text-muted" aria-hidden />
          <label className="sr-only" htmlFor={upfrontPasswordId}>
            PDF password (optional)
          </label>
          <input
            id={upfrontPasswordId}
            type={showUpfrontPassword ? "text" : "password"}
            autoComplete="off"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="PDF password (if protected)"
            className="min-w-0 flex-1 bg-transparent text-xs outline-none"
          />
          <button
            type="button"
            onClick={() => setShowUpfrontPassword((v) => !v)}
            aria-label={showUpfrontPassword ? "Hide password" : "Show password"}
            className="rounded-sm p-0.5 text-muted hover:text-foreground"
          >
            {showUpfrontPassword ? <EyeOff size={14} aria-hidden /> : <Eye size={14} aria-hidden />}
          </button>
        </div>
        <button
          onClick={() => input.current?.click()}
          disabled={busy}
          className="rounded-sm border border-border bg-background px-4 py-2 text-sm font-medium disabled:opacity-50"
        >
          Choose a file
        </button>
      </div>
      {errorText}
      {passwordModal}
      {dialog}
    </div>
  );
}

function PasswordDialog({
  filename,
  busy,
  initialPassword,
  error,
  onCancel,
  onSubmit,
}: {
  filename: string;
  busy: boolean;
  initialPassword: string;
  error: string | null;
  onCancel: () => void;
  onSubmit: (password: string) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const inputId = useId();
  const [value, setValue] = useState(initialPassword);
  const [show, setShow] = useState(false);

  useEffect(() => {
    if (dialog.current && !dialog.current.open) dialog.current.showModal();
  }, []);

  return (
    <dialog
      ref={dialog}
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) onCancel();
      }}
      aria-labelledby="pdf-unlock-title"
      className="m-auto w-[min(28rem,calc(100vw-2rem))]  border border-border bg-background p-0 text-foreground"
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (value) onSubmit(value);
        }}
        className="flex flex-col"
      >
        <header className="flex items-start justify-between gap-4 border-b border-border p-4">
          <div>
            <h2 id="pdf-unlock-title" className="font-semibold">
              Unlock password-protected PDF
            </h2>
            <p className="mt-0.5 break-all text-xs text-muted">{filename}</p>
          </div>
          <button type="button" onClick={onCancel} disabled={busy} aria-label="Close" className="rounded-sm p-1">
            <X size={18} aria-hidden />
          </button>
        </header>
        <div className="space-y-3 p-4 text-sm">
          <p className="text-muted">Enter the PDF password to read this statement (often your date of birth, PAN, or customer ID).</p>
          <label htmlFor={inputId} className="sr-only">
            PDF password
          </label>
          <div className="flex items-center gap-2 rounded-sm border border-border bg-background px-3 py-2">
            <input
              id={inputId}
              type={show ? "text" : "password"}
              autoComplete="off"
              autoFocus
              value={value}
              onChange={(e) => setValue(e.target.value)}
              placeholder="Enter PDF password"
              className="min-w-0 flex-1 bg-transparent text-sm outline-none"
            />
            <button
              type="button"
              onClick={() => setShow((v) => !v)}
              aria-label={show ? "Hide password" : "Show password"}
              className="rounded-sm p-0.5 text-muted hover:text-foreground"
            >
              {show ? <EyeOff size={16} aria-hidden /> : <Eye size={16} aria-hidden />}
            </button>
          </div>
          {error && (
            <p role="alert" className="text-sm text-critical">
              {error}
            </p>
          )}
        </div>
        <footer className="flex justify-end gap-3 border-t border-border p-4">
          <button type="button" onClick={onCancel} disabled={busy} className="rounded-sm border border-border px-4 py-2 text-sm">
            Cancel
          </button>
          <button
            type="submit"
            disabled={busy || !value}
            className="inline-flex items-center gap-2 rounded-sm bg-foreground px-4 py-2 text-sm font-medium text-background disabled:opacity-60"
          >
            {busy && <LoaderCircle size={16} className="animate-spin" aria-hidden />}
            Unlock & preview
          </button>
        </footer>
      </form>
    </dialog>
  );
}
