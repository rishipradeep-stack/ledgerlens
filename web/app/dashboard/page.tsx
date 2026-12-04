import { Suspense } from "react";
import type { Metadata } from "next";
import Dashboard from "@/components/dashboard/Dashboard";

export const metadata: Metadata = { title: "Dashboard · LedgerLens" };

// The dashboard reads its filters from the URL (useSearchParams), so it renders in the browser
// inside this Suspense boundary while the rest of the page is prerendered.
export default function DashboardPage() {
  return (
    <Suspense fallback={<p className="p-6 text-muted">Loading…</p>}>
      <Dashboard />
    </Suspense>
  );
}
