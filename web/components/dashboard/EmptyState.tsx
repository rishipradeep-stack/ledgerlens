"use client";

import type { StatementSummary } from "@/lib/api";
import SmsImport from "@/components/upload/SmsImport";
import UploadZone from "@/components/upload/UploadZone";

type Props = {
  onImported: (summary: StatementSummary, label: string) => void;
  onError: (e: unknown) => void;
};

export default function EmptyState({ onImported, onError }: Props) {
  return (
    <section className="grid gap-6 border-t border-border pt-8 lg:grid-cols-2">
      <div className="flex flex-col justify-center gap-4">
        <h2 className="text-xl font-semibold">See where your money goes</h2>
        <p className="text-muted">Upload a CSV or PDF bank statement, or paste your bank SMS alerts.</p>
        <div>
          <SmsImport onImported={(s) => onImported(s, s.filename)} onError={onError} />
        </div>
      </div>
      <UploadZone onImported={(s) => onImported(s, s.filename)} onError={onError} />
    </section>
  );
}
