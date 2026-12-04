import { TriangleAlert } from "lucide-react";
import type { Transaction } from "@/lib/api";
import { formatDate, inr } from "@/lib/format";

export default function KpiCards({ transactions }: { transactions: Transaction[] }) {
  const sum = (type: Transaction["txn_type"]) =>
    transactions.filter((t) => t.txn_type === type).reduce((total, t) => total + t.amount, 0);
  const income = sum("CREDIT");
  const spend = sum("DEBIT");
  const net = income - spend;
  const anomalies = transactions.filter((t) => t.is_anomaly).length;
  const dates = transactions.map((t) => t.txn_date).sort();
  const period = `${formatDate(dates[0])} – ${formatDate(dates[dates.length - 1])}`;

  const tiles = [
    { label: "Total income", value: inr(income) },
    { label: "Total spend", value: inr(spend) },
    { label: "Net savings", value: `${net < 0 ? "−" : ""}${inr(Math.abs(net))}`, note: income ? `${Math.round((net / income) * 100)}% of income` : undefined },
    { label: "Flagged anomalies", value: String(anomalies), alert: anomalies > 0 },
  ];

  return (
    <section aria-label="Summary">
      <p className="mb-2 text-sm text-muted">
        {transactions.length} transactions · {period}
      </p>
      <dl className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {tiles.map((t) => (
          <div key={t.label} className="rounded-lg border border-border bg-card p-4">
            <dt className="flex items-center gap-1.5 text-sm text-muted">
              {t.alert && <TriangleAlert size={15} className="text-critical" aria-hidden />}
              {t.label}
            </dt>
            <dd className="mt-1 text-2xl font-semibold tabular-nums">{t.value}</dd>
            {t.note && <dd className="text-xs text-muted">{t.note}</dd>}
          </div>
        ))}
      </dl>
    </section>
  );
}
