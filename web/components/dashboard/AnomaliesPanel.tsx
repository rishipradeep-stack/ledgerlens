import { TriangleAlert } from "lucide-react";
import type { Transaction } from "@/lib/api";
import { formatDate, inrExact } from "@/lib/format";

export default function AnomaliesPanel({ transactions, onShowAll }: { transactions: Transaction[]; onShowAll: () => void }) {
  const flagged = transactions
    .filter((t) => t.is_anomaly)
    .sort((a, b) => b.txn_date.localeCompare(a.txn_date));

  return (
    <section className="rounded-lg border border-border bg-card p-4" aria-labelledby="anomalies-title">
      <div className="flex items-baseline justify-between gap-2">
        <h2 id="anomalies-title" className="font-medium">
          Flagged transactions <span className="text-muted">({flagged.length})</span>
        </h2>
        {flagged.length > 0 && (
          <button onClick={onShowAll} className="text-sm text-muted underline">
            Show in table
          </button>
        )}
      </div>
      {flagged.length === 0 ? (
        <p className="mt-3 text-sm text-muted">Nothing unusual. Spikes and duplicate charges show up here, each with a reason.</p>
      ) : (
        <ol className="mt-3 max-h-80 space-y-3 overflow-y-auto pr-3">
          {flagged.map((t) => (
            <li key={t.id} className="flex gap-3 border-l-2 border-critical pl-3">
              <TriangleAlert size={16} className="mt-0.5 shrink-0 text-critical" aria-label="Anomaly" />
              <div className="min-w-0 flex-1">
                <p className="flex justify-between gap-2">
                  <span className="truncate font-medium" title={t.raw_narration}>
                    {t.clean_merchant}
                  </span>
                  <span className="shrink-0 tabular-nums">{inrExact(t.amount)}</span>
                </p>
                <p className="text-sm">{t.anomaly_reason ?? "Unusual transaction"}</p>
                <p className="text-xs text-muted">
                  {formatDate(t.txn_date)} · {t.effective_category ?? "Uncategorised"} · {t.payment_mode}
                </p>
              </div>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
