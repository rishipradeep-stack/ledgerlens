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
    { label: "Net savings", value: `${net < 0 ? "−" : ""}${inr(Math.abs(net))}`, note: income ? `${Math.round((net / income) * 100)}% of income` : undefined },
    { label: "Total income", value: inr(income) },
    { label: "Total spend", value: inr(spend) },
    { label: "Flagged anomalies", value: String(anomalies), alert: anomalies > 0 },
  ];

  return (
    <section aria-label="Summary">
      <p className="mb-2 text-sm text-muted">
        {transactions.length} transactions · {period}
      </p>
      {/* one figure leads; the rest support it */}
      <dl className="flex flex-wrap items-end gap-x-12 gap-y-4">
        {tiles.map((t, i) => (
          <div key={t.label} className={i === 0 ? "w-full" : ""}>
            <dt className="flex items-center gap-1.5 text-sm text-muted">
              {t.alert && <TriangleAlert size={15} className="text-critical" aria-hidden />}
              {t.label}
            </dt>
            <dd className={`font-semibold tabular-nums ${i === 0 ? "text-4xl" : "text-xl"}`}>{t.value}</dd>
            {t.note && <dd className="text-sm text-muted">{t.note}</dd>}
          </div>
        ))}
      </dl>
    </section>
  );
}
