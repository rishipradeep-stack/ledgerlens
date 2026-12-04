import type { Transaction } from "@/lib/api";
import { CATEGORIES, categoryColor, predictionNote, SOURCE_LABEL } from "@/lib/format";

export default function CategorySelect({ txn, onChange }: { txn: Transaction; onChange: (category: string) => void }) {
  const current = txn.effective_category ?? "";
  // The user's choice is kept apart from the model's guess: it is what retraining learns from.
  const badge = txn.user_corrected_category ? (txn.user_corrected_category === txn.category ? "Confirmed" : "Corrected") : null;

  return (
    <span className="flex items-center gap-2">
      <span className="size-2 shrink-0 rounded-sm" style={{ background: categoryColor(current) }} aria-hidden />
      <select
        aria-label={`Category for ${txn.clean_merchant}`}
        title={badge ? `Model guessed ${txn.category ?? "nothing"}` : `Chosen by ${predictionNote(txn)}`}
        value={current}
        onChange={(e) => onChange(e.target.value)}
        className="max-w-44 rounded border border-transparent bg-transparent py-0.5 hover:border-border focus:border-border"
      >
        {!current && <option value="">Uncategorised</option>}
        {CATEGORIES.map((c) => (
          <option key={c}>{c}</option>
        ))}
      </select>
      {badge ? (
        <span className="rounded-full border border-border px-2 text-xs text-muted">{badge}</span>
      ) : (
        txn.prediction_source && (
          <span className="rounded-full border border-border px-2 text-xs text-muted" title={`Chosen by ${predictionNote(txn)}`}>
            {SOURCE_LABEL[txn.prediction_source]}
          </span>
        )
      )}
    </span>
  );
}
