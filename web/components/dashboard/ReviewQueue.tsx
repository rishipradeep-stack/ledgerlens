"use client";

import { useEffect, useState } from "react";
import { Check, ListChecks } from "lucide-react";
import { api, type ModelInfo, type Transaction } from "@/lib/api";
import { CATEGORIES, categoryColor, formatDate, inrExact, LOW_CONFIDENCE } from "@/lib/format";

type Props = { transactions: Transaction[]; onCorrect: (txn: Transaction, category: string) => Promise<void> };

export default function ReviewQueue({ transactions, onCorrect }: Props) {
  const [skipped, setSkipped] = useState<Set<string>>(new Set());
  const [model, setModel] = useState<ModelInfo | null>(null);

  useEffect(() => {
    api.modelInfo().then(setModel).catch(() => setModel(null)); // nice to have; the queue works without it
  }, []);

  // Least confident first. A row leaves the queue as soon as the user confirms or corrects it.
  const queue = transactions
    .filter((t) => !t.user_corrected_category && (t.confidence_score ?? 0) < LOW_CONFIDENCE && !skipped.has(t.id))
    .sort((a, b) => (a.confidence_score ?? 0) - (b.confidence_score ?? 0));
  const current = queue[0];

  function choose(category: string) {
    if (current) onCorrect(current, category);
  }

  function onKeyDown(e: React.KeyboardEvent) {
    if (!current || e.ctrlKey || e.metaKey || e.altKey) return;
    const n = Number(e.key);
    if (n >= 1 && n <= CATEGORIES.length) choose(CATEGORIES[n - 1]);
    else if (e.key === "Enter" && current.category) choose(current.category);
    else if (e.key.toLowerCase() === "s") setSkipped((s) => new Set(s).add(current.id));
    else return;
    e.preventDefault();
  }

  return (
    <section
      className="rounded-lg border border-border bg-card p-4 outline-none focus-visible:ring-2 focus-visible:ring-[var(--series-1)]"
      aria-labelledby="review-title"
      tabIndex={0}
      onKeyDown={onKeyDown}
    >
      <div className="flex items-baseline justify-between gap-2">
        <h2 id="review-title" className="flex items-center gap-1.5 font-medium">
          <ListChecks size={16} aria-hidden /> Review queue <span className="text-muted">({queue.length})</span>
        </h2>
        {model && (
          <span className="text-xs text-muted" title={`Trained ${model.trained_at} on ${model.n_train} examples`}>
            Model F1 {model.macro_f1.toFixed(2)} on unseen merchants
          </span>
        )}
      </div>

      {!current ? (
        <p className="mt-3 text-sm text-muted">
          All caught up. Transactions the model is less than {Math.round(LOW_CONFIDENCE * 100)}% sure about appear here.
        </p>
      ) : (
        <div className="mt-3 space-y-3">
          <div>
            <p className="flex justify-between gap-2">
              <span className="font-medium">{current.clean_merchant}</span>
              <span className="tabular-nums">
                {current.txn_type === "CREDIT" ? "+" : "−"}
                {inrExact(current.amount)}
              </span>
            </p>
            <p className="break-all font-mono text-xs text-muted">{current.raw_narration}</p>
            <p className="mt-1 text-sm">
              Model guess: <strong>{current.category ?? "none"}</strong>{" "}
              <span className="text-muted">({Math.round((current.confidence_score ?? 0) * 100)}% sure) · {formatDate(current.txn_date)}</span>
            </p>
          </div>
          <div className="grid grid-cols-2 gap-2">
            {CATEGORIES.map((c, i) => (
              <button
                key={c}
                onClick={() => choose(c)}
                className={`flex items-center gap-2 rounded border px-2 py-1.5 text-left text-sm ${
                  c === current.category ? "border-foreground" : "border-border"
                }`}
              >
                <kbd className="rounded border border-border px-1 font-mono text-xs">{i + 1}</kbd>
                <span className="size-2 shrink-0 rounded-sm" style={{ background: categoryColor(c) }} aria-hidden />
                <span className="truncate">{c}</span>
                {c === current.category && <Check size={14} className="ml-auto shrink-0" aria-label="model guess" />}
              </button>
            ))}
            <button
              onClick={() => setSkipped((s) => new Set(s).add(current.id))}
              className="rounded border border-dashed border-border px-2 py-1.5 text-sm text-muted"
            >
              <kbd className="mr-1 font-mono text-xs">S</kbd> Skip
            </button>
          </div>
          <p className="text-xs text-muted">Click inside this box, then press 1–7 to pick, Enter to accept the guess, S to skip.</p>
        </div>
      )}
    </section>
  );
}
