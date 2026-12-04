"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import { BrainCircuit, LogOut } from "lucide-react";
import { api, ApiError, type StatementSummary, type SubscriptionSummary, type Transaction } from "@/lib/api";
import { supabase } from "@/lib/supabase";
import AnomaliesPanel from "@/components/dashboard/AnomaliesPanel";
import AskPanel from "@/components/dashboard/AskPanel";
import DeleteMyData from "@/components/dashboard/DeleteMyData";
import EmptyState from "@/components/dashboard/EmptyState";
import IncomeExpenseChart from "@/components/dashboard/IncomeExpenseChart";
import KpiCards from "@/components/dashboard/KpiCards";
import ReviewQueue from "@/components/dashboard/ReviewQueue";
import SpendByCategoryChart from "@/components/dashboard/SpendByCategoryChart";
import SubscriptionsCard from "@/components/dashboard/SubscriptionsCard";
import TransactionsTable from "@/components/transactions/TransactionsTable";
import SmsImport from "@/components/upload/SmsImport";
import UploadZone from "@/components/upload/UploadZone";

type Notice = { kind: "ok" | "error"; text: string };

export default function Dashboard() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const [all, setAll] = useState<Transaction[] | null>(null); // every row: feeds totals, charts and queues
  const [subs, setSubs] = useState<SubscriptionSummary | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [version, setVersion] = useState(0); // bumped after an import so the table refetches

  const fail = useCallback(
    (e: unknown) => {
      if (e instanceof ApiError && e.status === 401) return router.replace("/login");
      setNotice({ kind: "error", text: e instanceof Error ? e.message : String(e) });
    },
    [router],
  );

  const reload = useCallback(async () => {
    try {
      const [rows, recurring] = await Promise.all([api.allTransactions(), api.subscriptions()]);
      setAll(rows);
      setSubs(recurring);
      setLoadError(null);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return router.replace("/login");
      setLoadError(e instanceof Error ? e.message : String(e));
    }
  }, [router]);

  useEffect(() => {
    supabase.auth.getSession().then(({ data }) => {
      // Redirect is for UX only; real protection is the API + row-level security.
      if (!data.session) return router.replace("/login");
      reload();
    });
  }, [router, reload]);

  function imported(summary: StatementSummary, label: string) {
    const parts = [`${summary.inserted} new transactions`];
    if (summary.duplicates_skipped) parts.push(`${summary.duplicates_skipped} already saved, skipped`);
    parts.push(`${summary.anomalies} flagged`);
    if (summary.warnings.length) parts.push(`${summary.warnings.length} unreadable row${summary.warnings.length > 1 ? "s" : ""} skipped`);
    setNotice({ kind: "ok", text: `${label}: ${parts.join(" · ")}` });
    setVersion((v) => v + 1);
    reload();
  }

  // One place changes a category, so the table, charts and queues always agree.
  // Optimistic: the screen updates at once and rolls back if the API refuses.
  const correct = useCallback(
    async (txn: Transaction, category: string) => {
      const optimistic = { ...txn, user_corrected_category: category, effective_category: category };
      setAll((rows) => rows?.map((r) => (r.id === txn.id ? optimistic : r)) ?? rows);
      try {
        const saved = await api.setCategory(txn.id, category);
        setAll((rows) => rows?.map((r) => (r.id === txn.id ? saved : r)) ?? rows);
      } catch (e) {
        setAll((rows) => rows?.map((r) => (r.id === txn.id ? txn : r)) ?? rows);
        fail(e);
      }
    },
    [fail],
  );

  // Filters live in the URL, so back/forward and shared links keep them. Discrete changes push a history entry.
  const setFilters = useCallback(
    (changes: Record<string, string | null>, mode: "push" | "replace" = "push") => {
      const next = new URLSearchParams(params);
      for (const [key, value] of Object.entries(changes)) {
        if (value) next.set(key, value);
        else next.delete(key);
      }
      if (!("page" in changes)) next.delete("page"); // a new filter starts at page 1
      const url = next.size ? `${pathname}?${next}` : pathname;
      if (mode === "push") router.push(url, { scroll: false });
      else router.replace(url, { scroll: false });
    },
    [params, pathname, router],
  );

  const byId = useMemo(() => new Map(all?.map((t) => [t.id, t])), [all]);

  async function signOut() {
    await supabase.auth.signOut();
    router.replace("/login");
  }

  return (
    <main className="mx-auto w-full max-w-6xl flex-1 space-y-6 p-4 sm:p-6">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">LedgerLens</h1>
        <div className="flex items-center gap-2">
          {all && all.length > 0 && (
            <>
              <SmsImport onImported={(s) => imported(s, s.filename)} onError={fail} />
              <UploadZone compact onImported={(s) => imported(s, s.filename)} onError={fail} />
            </>
          )}
          <Link href="/model" className="inline-flex items-center gap-1.5 rounded border border-border px-3 py-1.5 text-sm">
            <BrainCircuit size={16} aria-hidden /> Model
          </Link>
          <DeleteMyData
            onDeleted={(d) => {
              setNotice({
                kind: "ok",
                text: `Deleted ${d.statements_deleted} statement${d.statements_deleted === 1 ? "" : "s"} and ${d.transactions_deleted} transaction${d.transactions_deleted === 1 ? "" : "s"}, with your category corrections.`,
              });
              setVersion((v) => v + 1);
              reload();
            }}
            onError={fail}
          />
          <button onClick={signOut} className="inline-flex items-center gap-1.5 rounded border border-border px-3 py-1.5 text-sm">
            <LogOut size={16} aria-hidden /> Sign out
          </button>
        </div>
      </header>

      {notice && (
        <div
          role={notice.kind === "error" ? "alert" : "status"}
          className={`flex items-start justify-between gap-4 rounded border px-4 py-3 text-sm ${
            notice.kind === "error" ? "border-critical text-critical" : "border-border bg-card"
          }`}
        >
          <span>{notice.text}</span>
          <button onClick={() => setNotice(null)} className="text-muted underline">
            Dismiss
          </button>
        </div>
      )}

      {loadError && (
        <p role="alert" className="text-critical">
          {loadError}{" "}
          <button onClick={reload} className="underline">
            Retry
          </button>
        </p>
      )}
      {!all && !loadError && <p className="text-muted">Loading your transactions…</p>}

      {all?.length === 0 && (
        <EmptyState
          onImported={imported}
          onError={fail}
          onAlreadyLoaded={() => {
            setNotice({ kind: "ok", text: "Demo data is already in your account." });
            reload();
          }}
        />
      )}

      {all && all.length > 0 && (
        <>
          <KpiCards transactions={all} />
          <AskPanel onAuthError={fail} />
          <div className="grid gap-6 lg:grid-cols-2">
            <SpendByCategoryChart
              transactions={all}
              selected={params.get("category")}
              onSelect={(category) => setFilters({ category })}
            />
            <IncomeExpenseChart transactions={all} />
          </div>
          <div className="grid gap-6 lg:grid-cols-2">
            <AnomaliesPanel
              transactions={all}
              onShowAll={() => {
                setFilters({ anomaly: "1", q: null, category: null, type: null });
                document.getElementById("txn-title")?.scrollIntoView({ behavior: "smooth" });
              }}
            />
            <ReviewQueue transactions={all} onCorrect={correct} />
          </div>
          <SubscriptionsCard summary={subs} />
          <TransactionsTable
            params={params}
            setFilters={setFilters}
            version={version}
            latest={byId}
            onCorrect={correct}
            onError={fail}
          />
        </>
      )}
    </main>
  );
}
