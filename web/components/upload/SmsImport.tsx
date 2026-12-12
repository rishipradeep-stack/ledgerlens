"use client";

import { useEffect, useRef, useState } from "react";
import { LoaderCircle, MessageSquareText, X } from "lucide-react";
import { api, ApiError, type ParseResult, type StatementSummary } from "@/lib/api";
import PreviewDialog from "@/components/upload/PreviewDialog";

const MAX_CHARS = 50_000; // same limit as the API
const EXAMPLE = `Rs.450.00 debited from a/c **1234 on 04-12-26 to VPA swiggy@okicici (UPI Ref No 418293841). Not you? Call 18002586161 - HDFC Bank

Dear Customer, Rs.649.00 has been debited from your A/c XX5678 on 05Dec26 for UPI/P2M/512345678901/NETFLIX. -Axis Bank`;

type Props = { onImported: (summary: StatementSummary) => void; onError: (e: unknown) => void };

// Paste bank SMS alerts -> preview (nothing saved) -> the same PreviewDialog confirm as a statement file.
export default function SmsImport({ onImported, onError }: Props) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [preview, setPreview] = useState<ParseResult | null>(null);

  return (
    <>
      <button
        onClick={() => setOpen(true)}
        className="inline-flex items-center gap-1.5 rounded-sm border border-border px-3 py-1.5 text-sm text-foreground"
      >
        <MessageSquareText size={16} aria-hidden /> Paste bank SMS
      </button>
      {open && !preview && (
        <PasteDialog
          text={text}
          setText={setText}
          onClose={() => setOpen(false)}
          onParsed={setPreview}
          onError={onError}
        />
      )}
      {preview && (
        <PreviewDialog
          name="Pasted bank SMS"
          result={preview}
          onCancel={() => setPreview(null)} // back to the text, so it can be fixed
          onConfirm={async (bankName) => {
            const summary = await api.importSms(text, bankName);
            setPreview(null);
            setOpen(false);
            setText("");
            onImported(summary);
          }}
        />
      )}
    </>
  );
}

function PasteDialog({
  text,
  setText,
  onClose,
  onParsed,
  onError,
}: {
  text: string;
  setText: (t: string) => void;
  onClose: () => void;
  onParsed: (r: ParseResult) => void;
  onError: (e: unknown) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [skipped, setSkipped] = useState<string[]>([]);

  useEffect(() => {
    if (dialog.current && !dialog.current.open) dialog.current.showModal(); // effects run twice in dev
  }, []);

  async function preview() {
    setBusy(true);
    setError(null);
    setSkipped([]);
    try {
      const result = await api.parseSms(text);
      if (result.count === 0) {
        setError("None of these messages is a debit or credit alert.");
        setSkipped(result.warnings);
      } else onParsed(result);
    } catch (e) {
      if (e instanceof ApiError && e.status !== 401 && e.status !== 0) setError(e.message);
      else onError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <dialog
      ref={dialog}
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) onClose();
      }}
      aria-labelledby="sms-title"
      className="m-auto w-[min(40rem,calc(100vw-2rem))]  border border-border bg-background p-0 text-foreground"
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          preview();
        }}
        className="flex max-h-[85vh] flex-col"
      >
        <header className="flex items-start justify-between gap-4 border-b border-border p-4">
          <div>
            <h2 id="sms-title" className="font-semibold">
              Paste bank SMS
            </h2>
            <p className="text-sm text-muted">
              Debit and credit alerts from HDFC, SBI, ICICI, Axis and similar banks. One per line, or separate them with a
              blank line. OTPs and offers are skipped.
            </p>
          </div>
          <button type="button" onClick={onClose} disabled={busy} aria-label="Close" className="rounded-sm p-1">
            <X size={18} aria-hidden />
          </button>
        </header>
        <div className="space-y-2 overflow-y-auto p-4">
          <label htmlFor="sms-text" className="sr-only">
            Bank SMS alerts
          </label>
          <textarea
            id="sms-text"
            value={text}
            onChange={(e) => setText(e.target.value)}
            maxLength={MAX_CHARS}
            rows={10}
            placeholder={EXAMPLE}
            className="w-full rounded-sm border border-border bg-background p-3 font-mono text-xs"
          />
          {error && (
            <div role="alert" className="text-sm text-critical">
              <p>{error}</p>
              {skipped.length > 0 && (
                <ul className="mt-1 list-disc pl-5 text-muted">
                  {skipped.map((w, i) => (
                    <li key={i}>{w}</li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
        <footer className="flex justify-end gap-3 border-t border-border p-4">
          <button type="button" onClick={onClose} disabled={busy} className="rounded-sm border border-border px-4 py-2 text-sm">
            Cancel
          </button>
          <button
            type="submit"
            disabled={busy || !text.trim()}
            className="inline-flex items-center gap-2 rounded-sm bg-foreground px-4 py-2 text-sm font-medium text-background disabled:opacity-60"
          >
            {busy && <LoaderCircle size={16} className="animate-spin" aria-hidden />}
            Preview
          </button>
        </footer>
      </form>
    </dialog>
  );
}
