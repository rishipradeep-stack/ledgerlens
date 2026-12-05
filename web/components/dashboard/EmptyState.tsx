"use client";

import { useState } from "react";
import { LoaderCircle, Sparkles } from "lucide-react";
import { api, ApiError, type StatementSummary } from "@/lib/api";
import SmsImport from "@/components/upload/SmsImport";
import UploadZone from "@/components/upload/UploadZone";

type Props = {
  onImported: (summary: StatementSummary, label: string) => void;
  onAlreadyLoaded: () => void;
  onError: (e: unknown) => void;
};

export default function EmptyState({ onImported, onAlreadyLoaded, onError }: Props) {
  const [busy, setBusy] = useState(false);

  async function loadDemo() {
    setBusy(true);
    try {
      onImported(await api.seedDemo(), "Demo statement loaded");
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) onAlreadyLoaded();
      else onError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="grid gap-6 rounded-lg border border-border bg-card p-6 sm:p-8 lg:grid-cols-2">
      <div className="flex flex-col justify-center gap-4">
        <h2 className="text-xl font-semibold">See where your money goes</h2>
        <p className="text-muted">
          Upload an Indian bank statement (CSV or PDF) and LedgerLens categorises every transaction and flags anything
          unusual. Or try it first with three months of realistic sample data.
        </p>
        <button
          onClick={loadDemo}
          disabled={busy}
          className="inline-flex w-fit items-center gap-2 rounded bg-foreground px-4 py-2.5 font-medium text-background disabled:opacity-60"
        >
          {busy ? <LoaderCircle size={18} className="animate-spin" aria-hidden /> : <Sparkles size={18} aria-hidden />}
          Load demo statement (150 Indian bank rows)
        </button>
        <p className="text-xs text-muted">Synthetic data only. Nothing real is used.</p>
        <div className="flex flex-wrap items-center gap-2 text-sm text-muted">
          <span>No statement handy?</span>
          <SmsImport onImported={(s) => onImported(s, s.filename)} onError={onError} />
        </div>
      </div>
      <UploadZone onImported={(s) => onImported(s, s.filename)} onError={onError} />
    </section>
  );
}
