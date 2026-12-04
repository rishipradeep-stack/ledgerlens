"use client";

import { CartesianGrid, Legend, Line, LineChart, Tooltip, XAxis, YAxis } from "recharts";
import type { Transaction } from "@/lib/api";
import { formatMonth, inrCompact, monthKey } from "@/lib/format";
import ChartCard, { ChartTooltip } from "@/components/dashboard/ChartCard";

export default function IncomeExpenseChart({ transactions }: { transactions: Transaction[] }) {
  const months = [...new Set(transactions.map((t) => monthKey(t.txn_date)))].sort();
  const data = months.map((m) => {
    const inMonth = transactions.filter((t) => monthKey(t.txn_date) === m);
    const total = (type: Transaction["txn_type"]) =>
      inMonth.filter((t) => t.txn_type === type).reduce((sum, t) => sum + t.amount, 0);
    return { month: formatMonth(m), Income: total("CREDIT"), Spend: total("DEBIT") };
  });

  return (
    <ChartCard title="Income vs spend by month">
      <LineChart data={data} margin={{ top: 8, right: 16, left: 0, bottom: 0 }} accessibilityLayer>
        <CartesianGrid vertical={false} stroke="var(--border)" />
        <XAxis dataKey="month" tickLine={false} axisLine={false} tick={{ fill: "var(--muted)", fontSize: 12 }} padding={{ left: 16, right: 16 }} />
        <YAxis tickFormatter={inrCompact} tickLine={false} axisLine={false} width={56} tick={{ fill: "var(--muted)", fontSize: 12 }} />
        <Tooltip content={<ChartTooltip />} cursor={{ stroke: "var(--muted)", strokeDasharray: "3 3" }} />
        <Legend verticalAlign="top" align="right" iconType="plainline" wrapperStyle={{ fontSize: 13, color: "var(--foreground)" }} />
        {(["Income", "Spend"] as const).map((key, i) => (
          <Line
            key={key}
            dataKey={key}
            stroke={`var(--series-${i + 1})`}
            strokeWidth={2}
            dot={{ r: 4, fill: `var(--series-${i + 1})`, stroke: "var(--card)", strokeWidth: 2 }}
            activeDot={{ r: 6, stroke: "var(--card)", strokeWidth: 2 }}
            isAnimationActive={false}
          />
        ))}
      </LineChart>
    </ChartCard>
  );
}
