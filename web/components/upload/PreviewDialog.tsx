"use client";

import { useEffect, useRef, useState } from "react";
import { LoaderCircle, TriangleAlert, X } from "lucide-react";
import type { ParseResult } from "@/lib/api";
import { formatDate, inrExact } from "@/lib/format";

type Props = {
  name: string; // what is being imported: a file name, or "Pasted bank SMS"
  result: ParseResult;
  onCancel: () => void;
  onConfirm: (bankName?: string) => Promise<void>;
};

export default function PreviewDialog({ name, result, onCancel, onConfirm }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [bankName, setBankName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // A native modal <dialog>: focus is trapped inside and Escape closes it.
  useEffect(() => {
    if (dialog.current && !dialog.current.open) dialog.current.showModal(); // effects run twice in dev
  }, []);

  const rows = result.transactions;
  const total = (type: "DEBIT" | "CREDIT") => rows.filter((t) => t.txn_type === type).reduce((s, t) => s + t.amount, 0);
  const modes = Object.entries(
    rows.reduce<Record<string, number>>((acc, t) => ({ ...acc, [t.payment_mode]: (acc[t.payment_mode] ?? 0) + 1 }), {}),
  ).sort((a, b) => b[1] - a[1]);
  const dates = rows.map((t) => t.txn_date).sort();

  async function confirm() {
    setBusy(true);
    setError(null);
    try {
      await onConfirm(bankName.trim() || undefined);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e)); // the API's 409 says what was already imported
      setBusy(false);
    }
  }

  return (
    <dialog
      ref={dialog}
      onCancel={(e) => {
        e.preventDefault(); // Escape: unmount through React instead of waiting for the async close event
        if (!busy) onCancel();
      }}
      aria-labelledby="preview-title"
      className="m-auto w-[min(56rem,calc(100vw-2rem))] rounded-lg border border-border bg-background p-0 text-foreground"
    >
      <div className="flex max-h-[85vh] flex-col">
        <header className="flex items-start justify-between gap-4 border-b border-border p-4">
          <div>
            <h2 id="preview-title" className="font-semibold">
              Preview: {name}
            </h2>
            <p className="text-sm text-muted">Nothing is saved until you confirm.</p>
          </div>
          <button onClick={onCancel} disabled={busy} aria-label="Close preview" className="rounded p-1">
            <X size={18} aria-hidden />
          </button>
        </header>

        <div className="space-y-4 overflow-y-auto p-4">
          <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
            {[
              ["Transactions", String(result.count)],
              ["Money in", inrExact(total("CREDIT"))],
              ["Money out", inrExact(total("DEBIT"))],
              ["Dates", `${formatDate(dates[0])} – ${formatDate(dates[dates.length - 1])}`],
            ].map(([label, value]) => (
              <div key={label} className="rounded border border-border bg-card p-3">
                <dt className="text-muted">{label}</dt>
                <dd className="font-medium tabular-nums">{value}</dd>
              </div>
            ))}
          </dl>

          <p className="flex flex-wrap gap-2 text-sm" aria-label="Payment modes found">
            {modes.map(([mode, n]) => (
              <span key={mode} className="rounded-full border border-border px-2.5 py-0.5">
                {mode} <span className="text-muted">{n}</span>
              </span>
            ))}
          </p>

          {result.warnings.length > 0 && (
            <div className="rounded border border-border p-3 text-sm">
              <p className="flex items-center gap-1.5 font-medium">
                <TriangleAlert size={15} className="text-critical" aria-hidden />
                {result.warnings.length} row{result.warnings.length > 1 ? "s" : ""} could not be read and will be skipped
              </p>
              <ul className="mt-1 list-disc pl-5 text-muted">
                {result.warnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </div>
          )}

          <div className="overflow-x-auto rounded border border-border">
            <table className="w-full text-left text-sm">
              <thead className="sticky top-0 bg-card">
                <tr>
                  <th className="px-3 py-2 font-medium">Date</th>
                  <th className="px-3 py-2 font-medium">Merchant</th>
                  <th className="px-3 py-2 font-medium">Mode</th>
                  <th className="px-3 py-2 text-right font-medium">Amount</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((t, i) => (
                  <tr key={i} className="border-t border-border">
                    <td className="whitespace-nowrap px-3 py-1.5">{formatDate(t.txn_date)}</td>
                    <td className="px-3 py-1.5" title={t.raw_narration}>
                      {t.clean_merchant}
                    </td>
                    <td className="px-3 py-1.5">{t.payment_mode}</td>
                    <td className={`whitespace-nowrap px-3 py-1.5 text-right tabular-nums ${t.txn_type === "CREDIT" ? "text-good" : ""}`}>
                      {t.txn_type === "CREDIT" ? "+" : "−"}
                      {inrExact(t.amount)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <footer className="flex flex-wrap items-center justify-end gap-3 border-t border-border p-4">
          {error && (
            <p role="alert" className="mr-auto text-sm text-critical">
              {error}
            </p>
          )}
          <label className="flex items-center gap-2 text-sm">
            Bank <span className="text-muted">(optional)</span>
            <input
              value={bankName}
              onChange={(e) => setBankName(e.target.value)}
              maxLength={100}
              placeholder="e.g. HDFC Bank"
              className="w-36 rounded border border-border bg-background px-2 py-1.5"
            />
          </label>
          <button onClick={onCancel} disabled={busy} className="rounded border border-border px-4 py-2 text-sm">
            Cancel
          </button>
          <button
            onClick={confirm}
            disabled={busy}
            className="inline-flex items-center gap-2 rounded bg-foreground px-4 py-2 text-sm font-medium text-background disabled:opacity-60"
          >
            {busy && <LoaderCircle size={16} className="animate-spin" aria-hidden />}
            Confirm & import {result.count} rows
          </button>
        </footer>
      </div>
    </dialog>
  );
}
