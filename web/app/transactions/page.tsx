"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { supabase } from "@/lib/supabase";

type Txn = {
  id: string;
  txn_date: string;
  raw_narration: string;
  clean_merchant: string;
  payment_mode: string;
  txn_type: "DEBIT" | "CREDIT";
  amount: number;
  balance: number | null;
  effective_category: string | null;
};

const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" });

export default function TransactionsPage() {
  const router = useRouter();
  const [txns, setTxns] = useState<Txn[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    (async () => {
      const { data } = await supabase.auth.getSession();
      // Redirect is for UX only; real protection is the API + row-level security.
      if (!data.session) return router.replace("/login");
      const res = await fetch(`${process.env.NEXT_PUBLIC_API_URL}/api/transactions`, {
        headers: { Authorization: `Bearer ${data.session.access_token}` },
      });
      if (!res.ok) return setError(`API error ${res.status}`);
      setTxns((await res.json()).items);
    })().catch((e) => setError(String(e)));
  }, [router]);

  async function signOut() {
    await supabase.auth.signOut();
    router.replace("/login");
  }

  return (
    <main className="mx-auto w-full max-w-4xl flex-1 p-6">
      <div className="mb-4 flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Transactions</h1>
        <button onClick={signOut} className="rounded border px-3 py-1 text-sm">
          Sign out
        </button>
      </div>
      {error && (
        <p role="alert" className="text-red-600">
          {error}
        </p>
      )}
      {!txns && !error && <p>Loading…</p>}
      {txns?.length === 0 && <p>No transactions yet. Upload a statement, or load the demo data with POST /api/demo/seed.</p>}
      {txns && txns.length > 0 && (
        <table className="w-full text-left text-sm">
          <thead>
            <tr className="border-b">
              <th className="py-2">Date</th>
              <th>Merchant</th>
              <th>Mode</th>
              <th>Category</th>
              <th className="text-right">Amount</th>
            </tr>
          </thead>
          <tbody>
            {txns.map((t) => (
              <tr key={t.id} className="border-b">
                <td className="py-2">{t.txn_date}</td>
                <td title={t.raw_narration}>{t.clean_merchant}</td>
                <td>{t.payment_mode}</td>
                <td>{t.effective_category ?? "Uncategorised"}</td>
                <td className={`text-right ${t.txn_type === "CREDIT" ? "text-green-700" : ""}`}>
                  {t.txn_type === "CREDIT" ? "+" : "−"}
                  {inr.format(t.amount)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </main>
  );
}
