"use client";

import { useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Send, Sparkles } from "lucide-react";
import { api, ApiError, type AskResult } from "@/lib/api";
import { CATEGORIES, categoryColor, inrCompact, inrExact } from "@/lib/format";

const STARTERS = [
  "How much did I spend on Food & Dining this month?",
  "Top 5 merchants by total spend",
  "Show all flagged anomalies",
];

type Row = AskResult["rows"][number];
type Failure = { message: string; sql?: string };

// Categories keep their dashboard colour; any other label gets the next series colour.
const colorFor = (label: string, i: number) =>
  (CATEGORIES as readonly string[]).includes(label)
    ? categoryColor(label)
    : `var(--series-${(i % 7) + 1})`;

export default function AskPanel({
  onAuthError,
}: {
  onAuthError: (e: unknown) => void;
}) {
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<AskResult | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);

  async function ask(q: string) {
    const text = q.trim();
    if (text.length < 3 || busy) return;
    setQuestion(text);
    setBusy(true);
    setFailure(null);
    try {
      setResult(await api.ask(text));
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return onAuthError(e);
      const detail =
        e instanceof ApiError
          ? (e.detail as { sql?: string } | undefined)
          : undefined;
      setResult(null);
      setFailure({
        message: e instanceof Error ? e.message : String(e),
        sql: detail?.sql,
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section
      className="rounded-lg border border-border bg-card p-4"
      aria-labelledby="ask-title"
    >
      <h2 id="ask-title" className="flex items-center gap-2 font-medium">
        <Sparkles size={16} aria-hidden /> Ask your money
      </h2>
      <p className="text-xs text-muted">
        A local LLM writes one read-only query; it runs as you, so it only ever
        sees your own transactions.
      </p>

      <form
        className="mt-3 flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          ask(question);
        }}
      >
        <label htmlFor="ask-input" className="sr-only">
          Question about your transactions
        </label>
        <input
          id="ask-input"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          maxLength={300}
          placeholder="e.g. How much did I spend on Swiggy and Zomato in February?"
          className="min-w-0 flex-1 rounded border border-border bg-background px-3 py-1.5"
        />
        <button
          type="submit"
          disabled={busy || question.trim().length < 3}
          className="inline-flex items-center gap-1.5 rounded bg-foreground px-3 py-1.5 text-sm text-background disabled:opacity-50"
        >
          <Send size={14} aria-hidden /> {busy ? "Thinking…" : "Ask"}
        </button>
      </form>
      <div className="mt-2 flex flex-wrap gap-2">
        {STARTERS.map((s) => (
          <button
            key={s}
            onClick={() => ask(s)}
            disabled={busy}
            className="rounded-full border border-border px-3 py-1 text-xs text-muted hover:text-foreground disabled:opacity-50"
          >
            {s}
          </button>
        ))}
      </div>

      <div aria-live="polite" aria-busy={busy}>
        {failure && (
          <div role="alert" className="mt-4 text-sm">
            <p className="text-critical">{failure.message}</p>
            {failure.sql && (
              <SqlToggle
                sql={failure.sql}
                label="Show the query that was refused"
              />
            )}
          </div>
        )}
        {result && !failure && (
          <div className="mt-4 space-y-3">
            <p className="text-lg">{result.answer}</p>
            <ResultView result={result} />
            <SqlToggle sql={result.sql} label="Show Generated SQL" />
          </div>
        )}
      </div>
    </section>
  );
}

function SqlToggle({ sql, label }: { sql: string; label: string }) {
  return (
    <details className="mt-2 text-sm">
      <summary className="cursor-pointer text-muted">{label}</summary>
      <pre className="mt-2 overflow-x-auto rounded border border-border bg-background p-3 font-mono text-xs whitespace-pre-wrap">
        {sql}
      </pre>
    </details>
  );
}

function ResultView({ result }: { result: AskResult }) {
  const { rows, unit } = result;
  if (rows.length === 0) return null;
  const keys = Object.keys(rows[0]);
  const valueKey = keys.find((k) =>
    rows.every((r) => typeof r[k] === "number" || r[k] === null),
  );
  const labelKey = keys.find((k) => k !== valueKey);
  const format = (v: number) =>
    unit === "inr" ? inrExact(v) : v.toLocaleString("en-IN");

  // Charts only when the rows have the shape for one: a label column and a number column.
  if (result.chart_type === "metric" && rows.length === 1 && valueKey)
    return null; // the answer line already says it
  if (
    (result.chart_type === "bar_chart" || result.chart_type === "pie_chart") &&
    valueKey &&
    labelKey &&
    rows.length > 1
  ) {
    const data = rows.map((r, i) => ({
      label: String(r[labelKey] ?? "—"),
      value: Number(r[valueKey] ?? 0),
      fill: colorFor(String(r[labelKey]), i),
    }));
    const tooltip = (
      <Tooltip
        formatter={(v) => format(Number(v))}
        contentStyle={{
          background: "var(--background)",
          border: "1px solid var(--border)",
          fontSize: 12,
        }}
      />
    );
    return (
      <div>
        <div
          className="h-72"
          role="img"
          aria-label={`${result.title}: ${data.map((d) => `${d.label} ${format(d.value)}`).join(", ")}`}
        >
          <ResponsiveContainer width="100%" height="100%">
            {result.chart_type === "bar_chart" ? (
              <BarChart
                data={data}
                layout="vertical"
                margin={{ top: 4, right: 16, left: 8, bottom: 0 }}
              >
                <CartesianGrid horizontal={false} stroke="var(--border)" />
                <XAxis
                  type="number"
                  tickFormatter={unit === "inr" ? inrCompact : undefined}
                  tickLine={false}
                  axisLine={false}
                  tick={{ fill: "var(--muted)", fontSize: 12 }}
                />
                <YAxis
                  type="category"
                  dataKey="label"
                  width={140}
                  tickLine={false}
                  axisLine={false}
                  tick={{ fill: "var(--muted)", fontSize: 12 }}
                />
                {tooltip}
                <Bar
                  dataKey="value"
                  name={valueKey}
                  radius={[0, 4, 4, 0]}
                  maxBarSize={28}
                  isAnimationActive={false}
                >
                  {data.map((d, i) => (
                    <Cell key={i} fill={d.fill} />
                  ))}
                </Bar>
              </BarChart>
            ) : (
              <PieChart>
                {tooltip}
                <Pie
                  data={data}
                  dataKey="value"
                  nameKey="label"
                  innerRadius="55%"
                  outerRadius="85%"
                  stroke="var(--card)"
                  strokeWidth={2}
                  isAnimationActive={false}
                >
                  {data.map((d, i) => (
                    <Cell key={i} fill={d.fill} />
                  ))}
                </Pie>
              </PieChart>
            )}
          </ResponsiveContainer>
        </div>
        {result.chart_type === "pie_chart" && (
          <ul
            className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-sm"
            aria-hidden
          >
            {data.map((d, i) => (
              <li key={i} className="inline-flex items-center gap-1.5">
                <span
                  className="size-2.5 rounded-sm"
                  style={{ background: d.fill }}
                />
                {d.label}{" "}
                <span className="text-muted tabular-nums">
                  {format(d.value)}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
    );
  }
  return <ResultTable rows={rows} format={format} />;
}

function ResultTable({
  rows,
  format,
}: {
  rows: Row[];
  format: (v: number) => string;
}) {
  const keys = Object.keys(rows[0]);
  return (
    <div className="max-h-96 overflow-auto rounded border border-border">
      <table className="w-full text-sm">
        <thead className="sticky top-0 bg-card text-left text-muted">
          <tr>
            {keys.map((k) => (
              <th key={k} scope="col" className="px-3 py-2 font-medium">
                {k.replaceAll("_", " ")}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {rows.map((r, i) => (
            <tr key={i}>
              {keys.map((k) => (
                <td
                  key={k}
                  className={`px-3 py-1.5 ${typeof r[k] === "number" ? "text-right tabular-nums" : ""}`}
                >
                  {typeof r[k] === "number"
                    ? format(r[k])
                    : r[k] === null
                      ? "—"
                      : String(r[k])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
