"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Bar, BarChart, CartesianGrid, Cell, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowLeft, LoaderCircle, RefreshCw } from "lucide-react";
import { api, ApiError, type ModelInfo, type RetrainResult } from "@/lib/api";
import { supabase } from "@/lib/supabase";
import { categoryColor, SOURCE_LABEL } from "@/lib/format";
import ChartCard from "@/components/dashboard/ChartCard";

const TIERS = ["rule", "ml", "llm"] as const;
const TIER_NOTE: Record<string, string> = {
  rule: "Known brands (Swiggy, Netflix, salary credits…) matched by the merchant normalizer",
  ml: "TF-IDF + linear classifier, for everything the rules don't know",
  llm: "Local Ollama model, only when the classifier's confidence is below 65%",
};
const pct = (x: number) => `${Math.round(x * 100)}%`;

export default function ModelPage() {
  const router = useRouter();
  const [info, setInfo] = useState<ModelInfo | null>(null);
  const [tiers, setTiers] = useState<Record<string, number> | null>(null);
  const [isAdmin, setIsAdmin] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fail = useCallback(
    (e: unknown) => {
      if (e instanceof ApiError && e.status === 401) return router.replace("/login");
      setError(e instanceof Error ? e.message : String(e));
    },
    [router],
  );

  useEffect(() => {
    supabase.auth.getSession().then(async ({ data }) => {
      if (!data.session) return router.replace("/login");
      // Only hides the button; the API checks the admin role itself.
      setIsAdmin(data.session.user.app_metadata?.role === "admin");
      try {
        const [model, rows] = await Promise.all([api.modelInfo(), api.allTransactions()]);
        setInfo(model);
        const counts: Record<string, number> = { rule: 0, ml: 0, llm: 0 };
        for (const t of rows) if (t.prediction_source) counts[t.prediction_source] += 1;
        setTiers(counts);
      } catch (e) {
        fail(e);
      }
    });
  }, [router, fail]);

  const perCategory = Object.entries(info?.per_category_f1 ?? {})
    .map(([category, f1]) => ({ category, f1 }))
    .sort((a, b) => b.f1 - a.f1);
  const tierTotal = tiers ? TIERS.reduce((s, t) => s + tiers[t], 0) : 0;

  return (
    <main className="mx-auto w-full max-w-4xl flex-1 space-y-6 p-4 sm:p-6">
      <header className="space-y-1">
        <Link href="/dashboard" className="inline-flex items-center gap-1 text-sm text-muted hover:text-foreground">
          <ArrowLeft size={14} aria-hidden /> Dashboard
        </Link>
        <h1 className="text-2xl font-semibold">How the categorizer works</h1>
        <p className="text-muted">
          Every transaction goes through three tiers in order, and the first one that is sure decides. These numbers are
          measured, not claimed.
        </p>
      </header>

      {error && (
        <p role="alert" className="text-critical">
          {error}
        </p>
      )}
      {!info && !error && <p className="text-muted">Loading model details…</p>}

      {info && (
        <>
          <section className="rounded-lg border border-border bg-card p-4" aria-labelledby="f1-title">
            <h2 id="f1-title" className="font-medium">
              Accuracy: honest vs. flattering
            </h2>
            <p className="text-xs text-muted">
              Macro F1 of the ML tier. A random split lets the model see the same merchants in training and testing, so it
              mostly measures memory. Splitting by merchant measures what matters: merchants it has never seen.
            </p>
            <dl className="mt-4 space-y-3">
              {[
                { label: "Unseen merchants (merchant-grouped 4-fold CV)", value: info.macro_f1, strong: true },
                ...(info.random_split_f1 !== null
                  ? [{ label: "Random 75/25 split (inflated)", value: info.random_split_f1, strong: false }]
                  : []),
              ].map((m) => (
                <div key={m.label}>
                  <dt className="flex justify-between text-sm">
                    <span>{m.label}</span>
                    <span className="font-medium tabular-nums">{m.value.toFixed(2)}</span>
                  </dt>
                  <dd className="mt-1 h-3 rounded-sm bg-background" aria-hidden>
                    <div
                      className="h-full rounded-sm"
                      style={{ width: pct(m.value), background: m.strong ? "var(--series-1)" : "var(--muted)" }}
                    />
                  </dd>
                </div>
              ))}
            </dl>
          </section>

          {perCategory.length > 0 && (
            <ChartCard title="F1 by category" hint="On unseen merchants. Higher is better; 1.0 is perfect.">
              <BarChart data={perCategory} layout="vertical" margin={{ top: 4, right: 16, left: 8, bottom: 0 }}>
                <CartesianGrid horizontal={false} stroke="var(--border)" />
                <XAxis
                  type="number"
                  domain={[0, 1]}
                  tickLine={false}
                  axisLine={false}
                  tick={{ fill: "var(--muted)", fontSize: 12 }}
                />
                <YAxis
                  type="category"
                  dataKey="category"
                  width={130}
                  tickLine={false}
                  axisLine={false}
                  tick={{ fill: "var(--muted)", fontSize: 12 }}
                />
                <Tooltip
                  formatter={(v) => Number(v).toFixed(2)}
                  contentStyle={{ background: "var(--background)", border: "1px solid var(--border)", fontSize: 12 }}
                />
                <Bar dataKey="f1" name="F1" radius={[0, 4, 4, 0]} maxBarSize={24} isAnimationActive={false}>
                  {perCategory.map((d) => (
                    <Cell key={d.category} fill={categoryColor(d.category)} />
                  ))}
                </Bar>
              </BarChart>
            </ChartCard>
          )}

          <section className="rounded-lg border border-border bg-card p-4" aria-labelledby="tiers-title">
            <h2 id="tiers-title" className="font-medium">
              Which tier categorised your transactions
            </h2>
            {tiers && tierTotal === 0 && <p className="mt-2 text-sm text-muted">No transactions yet.</p>}
            {tiers && tierTotal > 0 && (
              <ul className="mt-3 space-y-3">
                {TIERS.map((tier, i) => (
                  <li key={tier}>
                    <div className="flex justify-between text-sm">
                      <span className="font-medium">{SOURCE_LABEL[tier]}</span>
                      <span className="tabular-nums">
                        {tiers[tier]} <span className="text-muted">({pct(tiers[tier] / tierTotal)})</span>
                      </span>
                    </div>
                    <div className="mt-1 h-3 rounded-sm bg-background" aria-hidden>
                      <div
                        className="h-full rounded-sm"
                        style={{ width: pct(tiers[tier] / tierTotal), background: `var(--series-${i + 1})` }}
                      />
                    </div>
                    <p className="mt-0.5 text-xs text-muted">{TIER_NOTE[tier]}</p>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="rounded-lg border border-border bg-card p-4" aria-labelledby="meta-title">
            <h2 id="meta-title" className="font-medium">
              Current model
            </h2>
            <dl className="mt-3 grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
              {[
                ["Classifier", info.kind.replaceAll("_", " ")],
                ["Training rows", info.n_train.toLocaleString("en-IN")],
                ["From user corrections", info.n_feedback.toLocaleString("en-IN")],
                ["Trained", new Date(info.trained_at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" })],
              ].map(([label, value]) => (
                <div key={label}>
                  <dt className="text-muted">{label}</dt>
                  <dd className="font-medium">{value}</dd>
                </div>
              ))}
            </dl>
            {isAdmin && <Retrain onDone={setInfo} onError={fail} />}
          </section>
        </>
      )}
    </main>
  );
}

function Retrain({ onDone, onError }: { onDone: (m: ModelInfo) => void; onError: (e: unknown) => void }) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<RetrainResult | null>(null);

  async function retrain() {
    setBusy(true);
    try {
      const r = await api.retrainFromFeedback();
      setResult(r);
      if (r.promoted) onDone(await api.modelInfo());
    } catch (e) {
      onError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mt-4 border-t border-border pt-4 text-sm">
      <button
        onClick={retrain}
        disabled={busy}
        className="inline-flex items-center gap-2 rounded bg-foreground px-4 py-2 font-medium text-background disabled:opacity-60"
      >
        {busy ? <LoaderCircle size={16} className="animate-spin" aria-hidden /> : <RefreshCw size={16} aria-hidden />}
        Retrain from user corrections
      </button>
      <p className="mt-1 text-xs text-muted">
        Admin only. Retrains on the synthetic data plus every user&apos;s corrections, and replaces the current model only
        if it scores at least as well on unseen merchants. Takes about 10 seconds.
      </p>
      <p role="status" className="mt-2">
        {result &&
          `${result.feedback_rows} corrections used. Macro F1 ${result.previous.macro_f1.toFixed(3)} → ${result.candidate.macro_f1.toFixed(3)}: ${
            result.promoted ? "new model is live." : "kept the current model."
          }`}
      </p>
    </div>
  );
}
