import { Repeat } from "lucide-react";
import type { SubscriptionSummary } from "@/lib/api";
import { categoryColor, formatDate, inr, inrExact } from "@/lib/format";

export default function SubscriptionsCard({ summary }: { summary: SubscriptionSummary | null }) {
  const subs = summary?.subscriptions ?? [];

  return (
    <section className="rounded-lg border border-border bg-card p-4" aria-labelledby="subs-title">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="subs-title" className="font-medium">
          Recurring subscriptions <span className="text-muted">({subs.length})</span>
        </h2>
        {summary && subs.length > 0 && (
          <p className="text-sm">
            <span className="font-medium tabular-nums">{inr(summary.monthly_total)}</span>
            <span className="text-muted">/month · {inr(summary.annual_total)}/year</span>
          </p>
        )}
      </div>
      {summary === null ? (
        <p className="mt-3 text-sm text-muted">Looking for recurring charges…</p>
      ) : subs.length === 0 ? (
        <p className="mt-3 text-sm text-muted">
          No recurring charges yet. A merchant shows up here after 3 monthly (or yearly) charges of about the same amount.
        </p>
      ) : (
        <ul className="mt-3 divide-y divide-border">
          {subs.map((s) => (
            <li key={`${s.merchant}-${s.cadence}-${s.amount}`} className="flex items-center gap-3 py-2">
              <Repeat size={16} className="shrink-0 text-muted" aria-hidden />
              <span className="size-2 shrink-0 rounded-sm" style={{ background: categoryColor(s.category ?? "") }} aria-hidden />
              <div className="min-w-0 flex-1">
                <p className="truncate font-medium">{s.merchant}</p>
                <p className="text-xs text-muted">
                  {s.category ?? "Uncategorised"} · {s.charges} charges · next about {formatDate(s.next_expected)}
                </p>
              </div>
              <p className="shrink-0 text-right tabular-nums">
                {inrExact(s.amount)}
                <span className="text-muted">/{s.cadence === "monthly" ? "month" : "year"}</span>
              </p>
            </li>
          ))}
        </ul>
      )}
      {summary?.as_of && subs.length > 0 && (
        <p className="mt-2 text-xs text-muted">Based on your statements up to {formatDate(summary.as_of)}.</p>
      )}
    </section>
  );
}
