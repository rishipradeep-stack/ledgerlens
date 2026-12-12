"use client";

import { useEffect, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Send, Sparkles } from "lucide-react";
import { api, ApiError, type AskResult, type Transaction } from "@/lib/api";
import { CATEGORIES, categoryColor, inrCompact, inrExact } from "@/lib/format";

const STARTERS = [
  "How much did I spend on Food & Dining this month?",
  "Top 5 merchants by total spend",
  "Show all flagged anomalies",
];

// Each choice builds a sentence the API is known to understand, so picking can't be misread.
const KINDS = [
  { label: "Total spent", ask: "spend" },
  { label: "Total income", ask: "income" },
  { label: "Number of transactions", ask: "how many transactions" },
  { label: "Largest payments", ask: "largest spend" },
  { label: "Spending by category", ask: "spending by category" },
  { label: "Top merchants", ask: "top 5 merchants" },
  { label: "Flagged transactions", ask: "flagged transactions" },
];

type Row = AskResult["rows"][number];

const SELECT = "max-w-48 rounded-sm border border-border bg-background px-2 py-1.5";

// Categories keep their dashboard colour; any other label gets the next series colour.
const colorFor = (label: string, i: number) =>
  (CATEGORIES as readonly string[]).includes(label)
    ? categoryColor(label)
    : `var(--series-${(i % 7) + 1})`;

export default function AskPanel({
  transactions,
  onAuthError,
}: {
  transactions: Transaction[];
  onAuthError: (e: unknown) => void;
}) {
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<AskResult | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [instead, setInstead] = useState<string[]>([]); // offered when a question isn't understood
  const [typeahead, setTypeahead] = useState<string[]>([]);

  useEffect(() => {
    api.askSuggestions().then(setTypeahead, () => {}); // the box works without them
  }, [transactions]);

  const [kind, setKind] = useState(KINDS[0].ask);
  const [where, setWhere] = useState("");
  const [when, setWhen] = useState("");
  const merchants = [...new Set(transactions.map((t) => t.clean_merchant))].sort();
  const months = [...new Set(transactions.map((t) => t.txn_date.slice(0, 7)))].sort().reverse();

  async function ask(q: string) {
    const text = q.trim();
    if (text.length < 3 || busy) return;
    setQuestion(text);
    setBusy(true);
    setFailure(null);
    setInstead([]);
    try {
      setResult(await api.ask(text));
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return onAuthError(e);
      setFailure(e instanceof Error ? e.message : String(e));
      setInstead((e instanceof ApiError && (e.detail as { suggestions?: string[] } | null)?.suggestions) || []);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section
      className="border-t border-border pt-4"
      aria-labelledby="ask-title"
    >
      <h2 id="ask-title" className="flex items-center gap-2 font-medium">
        <Sparkles size={16} aria-hidden /> Ask your money
      </h2>
      <p className="text-sm text-muted">Answers come only from your own transactions.</p>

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
          list="ask-suggestions"
          autoComplete="off"
          placeholder="e.g. How much did I spend on Swiggy and Zomato in February?"
          className="min-w-0 flex-1 rounded-sm border border-border bg-background px-3 py-1.5"
        />
        <datalist id="ask-suggestions">
          {typeahead.map((s) => (
            <option key={s} value={s} />
          ))}
        </datalist>
        <button
          type="submit"
          disabled={busy || question.trim().length < 3}
          className="inline-flex items-center gap-1.5 rounded-sm bg-foreground px-3 py-1.5 text-sm text-background disabled:opacity-50"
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
            className="border border-border px-3 py-1 text-xs text-muted hover:text-foreground disabled:opacity-50"
          >
            {s}
          </button>
        ))}
      </div>

      <form
        className="mt-3 flex flex-wrap items-center gap-2 text-sm"
        onSubmit={(e) => {
          e.preventDefault();
          ask([kind, where, when].filter(Boolean).join(" "));
        }}
      >
        <span className="text-muted">Or pick:</span>
        <select aria-label="What to show" value={kind} onChange={(e) => setKind(e.target.value)} className={SELECT}>
          {KINDS.map((k) => (
            <option key={k.ask} value={k.ask}>{k.label}</option>
          ))}
        </select>
        <select aria-label="Category or merchant" value={where} onChange={(e) => setWhere(e.target.value)} className={SELECT}>
          <option value="">Everything</option>
          <optgroup label="Categories">
            {CATEGORIES.filter((c) => c !== "Salary & Income").map((c) => (
              <option key={c} value={c}>{c}</option>
            ))}
          </optgroup>
          <optgroup label="Your merchants">
            {merchants.map((m) => (
              <option key={m} value={m}>{m}</option>
            ))}
          </optgroup>
        </select>
        <select aria-label="Period" value={when} onChange={(e) => setWhen(e.target.value)} className={SELECT}>
          <option value="">All time</option>
          {months.map((m) => {
            const label = new Date(`${m}-01T00:00:00Z`).toLocaleDateString("en-GB", { month: "long", year: "numeric", timeZone: "UTC" });
            return <option key={m} value={`in ${label}`}>{label}</option>;
          })}
        </select>
        <button type="submit" disabled={busy} className="rounded-sm border border-border px-3 py-1.5 disabled:opacity-50">
          Show
        </button>
      </form>

      <div aria-live="polite" aria-busy={busy}>
        {failure && (
          <div role="alert" className="mt-4 text-sm">
            <p className="text-critical">{failure}</p>
            {instead.length > 0 && (
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <span className="text-muted">Try one of these:</span>
                {instead.map((s) => (
                  <button key={s} onClick={() => ask(s)} disabled={busy} className="border border-border px-3 py-1 text-xs hover:text-foreground">
                    {s}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
        {result && !failure && (
          <div className="mt-4 space-y-3">
            <p className="text-lg">{result.answer}</p>
            <ResultView result={result} />
            <p className="text-sm text-muted">{result.basis}</p>
          </div>
        )}
      </div>
    </section>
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
    result.chart_type === "bar_chart" &&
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
          </ResponsiveContainer>
        </div>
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
    <div className="max-h-96 overflow-auto rounded-sm border border-border">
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
