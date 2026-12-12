"use client";

import { Bar, BarChart, CartesianGrid, Tooltip, XAxis, YAxis } from "recharts";
import type { Transaction } from "@/lib/api";
import { CATEGORIES, categoryColor, formatMonth, inr, inrCompact, monthKey } from "@/lib/format";
import ChartCard, { ChartTooltip } from "@/components/dashboard/ChartCard";

type Props = { transactions: Transaction[]; selected: string | null; onSelect: (category: string | null) => void };

export default function SpendByCategoryChart({ transactions, selected, onSelect }: Props) {
  const debits = transactions.filter((t) => t.txn_type === "DEBIT");
  const months = [...new Set(debits.map((t) => monthKey(t.txn_date)))].sort();
  const totals = new Map<string, number>();
  const data = months.map((m) => {
    const row: Record<string, string | number> = { month: formatMonth(m) };
    for (const t of debits.filter((d) => monthKey(d.txn_date) === m)) {
      const c = t.effective_category ?? "Uncategorised";
      row[c] = ((row[c] as number) ?? 0) + t.amount;
      totals.set(c, (totals.get(c) ?? 0) + t.amount);
    }
    return row;
  });
  // Fixed category order (never by size), so each category keeps its colour as data changes.
  const shown = [...CATEGORIES, "Uncategorised"].filter((c) => totals.has(c));

  const legend = (
    <ul className="mt-3 flex flex-wrap gap-x-3 gap-y-1.5 text-sm" aria-label="Categories (click to filter)">
      {shown.map((c) => (
        <li key={c}>
          <button
            onClick={() => onSelect(selected === c ? null : c)}
            aria-pressed={selected === c}
            className={`inline-flex items-center gap-1.5 rounded-sm px-1.5 py-0.5 ${
              selected === c ? "bg-border font-medium" : selected ? "opacity-50" : ""
            }`}
          >
            <span className="size-2.5 rounded-sm" style={{ background: categoryColor(c) }} aria-hidden />
            {c} <span className="text-muted tabular-nums">{inr(totals.get(c) ?? 0)}</span>
          </button>
        </li>
      ))}
    </ul>
  );

  return (
    <ChartCard title="Monthly spend by category" hint="Click a bar or a category to filter the table" legend={legend}>
      <BarChart data={data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }} accessibilityLayer>
        <CartesianGrid vertical={false} stroke="var(--border)" />
        <XAxis dataKey="month" tickLine={false} axisLine={false} tick={{ fill: "var(--muted)", fontSize: 12 }} />
        <YAxis tickFormatter={inrCompact} tickLine={false} axisLine={false} width={56} tick={{ fill: "var(--muted)", fontSize: 12 }} />
        <Tooltip cursor={{ fill: "var(--border)", opacity: 0.4 }} content={<ChartTooltip />} />
        {shown.map((c, i) => (
          <Bar
            key={c}
            dataKey={c}
            stackId="spend"
            fill={categoryColor(c)}
            fillOpacity={!selected || selected === c ? 1 : 0.25}
            stroke="var(--card)"
            strokeWidth={2}
            maxBarSize={56}
            radius={i === shown.length - 1 ? [4, 4, 0, 0] : 0}
            cursor="pointer"
            onClick={() => onSelect(selected === c ? null : c)}
            isAnimationActive={false}
          />
        ))}
      </BarChart>
    </ChartCard>
  );
}
