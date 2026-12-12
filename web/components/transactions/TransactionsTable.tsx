"use client";

import { useEffect, useState } from "react";
import type { ReadonlyURLSearchParams } from "next/navigation";
import { ChevronLeft, ChevronRight, Download, Search, TriangleAlert } from "lucide-react";
import { api, ApiError, type Transaction, type TransactionPage, type TxnType } from "@/lib/api";
import { buildSafeCsv } from "@/lib/csv";
import { CATEGORIES, formatDate, inrExact } from "@/lib/format";
import CategorySelect from "@/components/transactions/CategorySelect";

const PAGE_SIZE = 25;

type Props = {
  params: ReadonlyURLSearchParams;
  setFilters: (changes: Record<string, string | null>, mode?: "push" | "replace") => void;
  version: number; // changes after an import, to refetch
  latest: Map<string, Transaction>; // the dashboard's copy of each row, so edits made anywhere show here at once
  onCorrect: (txn: Transaction, category: string) => Promise<void>;
  onError: (e: unknown) => void;
};

export default function TransactionsTable({ params, setFilters, version, latest, onCorrect, onError }: Props) {
  // Every filter comes from the URL: back/forward and shared links restore the same view.
  const q = params.get("q") ?? "";
  const category = params.get("category") ?? "";
  const type = (params.get("type") ?? "") as TxnType | "";
  const anomaly = params.get("anomaly") === "1";
  const page = Math.max(1, Number(params.get("page")) || 1);
  const key = JSON.stringify([q, category, type, anomaly, page, version]);

  const [data, setData] = useState<{ key: string; page: TransactionPage } | null>(null);
  const [failedKey, setFailedKey] = useState<string | null>(null);
  const loading = data?.key !== key && failedKey !== key;

  useEffect(() => {
    let current = true; // ignore answers to filters the user has already moved past
    api
      .listTransactions({
        limit: PAGE_SIZE,
        offset: (page - 1) * PAGE_SIZE,
        category: category || undefined,
        txn_type: type || undefined,
        is_anomaly: anomaly || undefined,
        search: q || undefined,
      })
      .then((result) => current && setData({ key, page: result }))
      .catch((e) => {
        if (!current) return;
        if (e instanceof ApiError && e.status === 416) return setFilters({ page: null }, "replace"); // page past the end
        setFailedKey(key);
        onError(e);
      });
    return () => {
      current = false;
    };
  }, [key, q, category, type, anomaly, page, setFilters, onError]);

  // The search box types freely and writes to the URL after a pause; back/forward writes it back.
  const [query, setQuery] = useState(q);
  const [seenQ, setSeenQ] = useState(q);
  if (q !== seenQ) {
    setSeenQ(q);
    setQuery(q);
  }
  useEffect(() => {
    if (query.trim() === q) return;
    const timer = setTimeout(() => setFilters({ q: query.trim() || null }, "replace"), 300);
    return () => clearTimeout(timer);
  }, [query, q, setFilters]);

  const result = data?.page;
  const rows = result?.items.map((r) => latest.get(r.id) ?? r) ?? [];
  const from = result && result.total ? result.offset + 1 : 0;
  const to = result ? result.offset + result.items.length : 0;
  const filtered = Boolean(q || category || type || anomaly);

  return (
    <section className="border-t border-border" aria-labelledby="txn-title">
      <div className="flex flex-wrap items-center gap-2 border-b border-border p-4">
        <h2 id="txn-title" className="mr-auto font-medium">
          Transactions
        </h2>
        <label className="relative">
          <span className="sr-only">Search merchant or narration</span>
          <Search size={15} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-muted" aria-hidden />
          <input
            type="search"
            value={query}
            maxLength={100}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search merchant or narration"
            className="w-60 rounded-sm border border-border bg-background py-1.5 pl-8 pr-2 text-sm"
          />
        </label>
        <select
          aria-label="Filter by category"
          value={category}
          onChange={(e) => setFilters({ category: e.target.value || null })}
          className="rounded-sm border border-border bg-background px-2 py-1.5 text-sm"
        >
          <option value="">All categories</option>
          {CATEGORIES.map((c) => (
            <option key={c}>{c}</option>
          ))}
        </select>
        <select
          aria-label="Filter by direction"
          value={type}
          onChange={(e) => setFilters({ type: e.target.value || null })}
          className="rounded-sm border border-border bg-background px-2 py-1.5 text-sm"
        >
          <option value="">Money in and out</option>
          <option value="DEBIT">Money out</option>
          <option value="CREDIT">Money in</option>
        </select>
        <label className="flex items-center gap-1.5 text-sm">
          <input type="checkbox" checked={anomaly} onChange={(e) => setFilters({ anomaly: e.target.checked ? "1" : null })} />
          Flagged only
        </label>
        {filtered && (
          <button
            onClick={() => {
              setQuery("");
              setFilters({ q: null, category: null, type: null, anomaly: null });
            }}
            className="text-sm text-muted underline"
          >
            Clear filters
          </button>
        )}
        <button
          type="button"
          disabled={rows.length === 0}
          onClick={() => {
            const csv = buildSafeCsv(rows, ["txn_date", "clean_merchant", "raw_narration", "payment_mode", "txn_type", "amount", "effective_category"]);
            const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
            const url = URL.createObjectURL(blob);
            const a = document.createElement("a");
            a.href = url;
            a.download = "ledgerlens-transactions.csv";
            a.click();
            URL.revokeObjectURL(url);
          }}
          className="inline-flex items-center gap-1 rounded-sm border border-border bg-background px-2.5 py-1.5 text-sm disabled:opacity-40"
        >
          <Download size={14} aria-hidden /> Export CSV
        </button>
      </div>

      <div className="overflow-x-auto" aria-busy={loading}>
        <table className={`w-full text-left text-sm ${loading ? "opacity-60" : ""}`}>
          <thead>
            <tr className="text-muted">
              <th className="px-4 py-2 font-medium">Date</th>
              <th className="px-4 py-2 font-medium">Merchant</th>
              <th className="px-4 py-2 font-medium">Mode</th>
              <th className="px-4 py-2 font-medium">Category</th>
              <th className="px-4 py-2 text-right font-medium">Amount</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((t) => (
              <tr key={t.id} className="border-t border-border">
                <td className="whitespace-nowrap px-4 py-2">{formatDate(t.txn_date)}</td>
                <td className="max-w-64 px-4 py-2">
                  <span className="flex items-center gap-1.5">
                    {t.is_anomaly && (
                      <TriangleAlert size={14} className="shrink-0 text-critical" aria-label={`Flagged: ${t.anomaly_reason ?? "unusual"}`}>
                        <title>{t.anomaly_reason ?? "Flagged as unusual"}</title>
                      </TriangleAlert>
                    )}
                    <span className="truncate" title={t.raw_narration}>
                      {t.clean_merchant}
                    </span>
                  </span>
                </td>
                <td className="px-4 py-2">{t.payment_mode}</td>
                <td className="px-4 py-2">
                  <CategorySelect txn={t} onChange={(c) => onCorrect(t, c)} />
                </td>
                <td className={`whitespace-nowrap px-4 py-2 text-right tabular-nums ${t.txn_type === "CREDIT" ? "text-good" : ""}`}>
                  {t.txn_type === "CREDIT" ? "+" : "−"}
                  {inrExact(t.amount)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {result && rows.length === 0 && (
          <p className="px-4 py-8 text-center text-sm text-muted">No transactions match these filters.</p>
        )}
      </div>

      <div className="flex items-center justify-between border-t border-border px-4 py-3 text-sm">
        <span className="text-muted" aria-live="polite">
          {result ? `${from}–${to} of ${result.total}` : loading ? "Loading…" : ""}
        </span>
        <div className="flex gap-2">
          <button
            onClick={() => setFilters({ page: page > 2 ? String(page - 1) : null })}
            disabled={page <= 1 || loading}
            className="inline-flex items-center gap-1 rounded-sm border border-border px-2.5 py-1 disabled:opacity-40"
          >
            <ChevronLeft size={15} aria-hidden /> Previous
          </button>
          <button
            onClick={() => setFilters({ page: String(page + 1) })}
            disabled={!result || to >= result.total || loading}
            className="inline-flex items-center gap-1 rounded-sm border border-border px-2.5 py-1 disabled:opacity-40"
          >
            Next <ChevronRight size={15} aria-hidden />
          </button>
        </div>
      </div>
    </section>
  );
}
