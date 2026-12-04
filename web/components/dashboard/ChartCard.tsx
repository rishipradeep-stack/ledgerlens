"use client";

import { ResponsiveContainer } from "recharts";
import { inr } from "@/lib/format";

type Props = { title: string; hint?: string; legend?: React.ReactNode; children: React.ReactElement };

export default function ChartCard({ title, hint, legend, children }: Props) {
  return (
    <section className="rounded-lg border border-border bg-card p-4" aria-label={title}>
      <h2 className="font-medium">{title}</h2>
      {hint && <p className="text-xs text-muted">{hint}</p>}
      <div className="mt-3 h-64">
        <ResponsiveContainer width="100%" height="100%">
          {children}
        </ResponsiveContainer>
      </div>
      {legend}
    </section>
  );
}

type TooltipProps = {
  active?: boolean;
  label?: string;
  payload?: { name?: string; value?: number; color?: string; fill?: string }[];
};

// Values in text colour; the swatch carries the series identity.
export function ChartTooltip({ active, label, payload }: TooltipProps) {
  if (!active || !payload?.length) return null;
  const rows = payload.filter((p) => p.value).reverse(); // top of the stack first
  return (
    <div className="rounded border border-border bg-background px-3 py-2 text-xs shadow-sm">
      <p className="mb-1 font-medium">{label}</p>
      {rows.map((p) => (
        <p key={p.name} className="flex items-center gap-2">
          <span className="size-2 rounded-sm" style={{ background: p.color ?? p.fill }} aria-hidden />
          <span className="flex-1">{p.name}</span>
          <span className="tabular-nums">{inr(p.value ?? 0)}</span>
        </p>
      ))}
    </div>
  );
}
