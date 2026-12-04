import Link from "next/link";

export default function Home() {
  return (
    <main className="mx-auto flex max-w-xl flex-1 flex-col justify-center gap-4 p-6">
      <h1 className="text-3xl font-semibold">LedgerLens</h1>
      <p>See where your money goes: parse bank statements and SMS alerts, auto-categorise spends, and spot forgotten subscriptions.</p>
      <Link href="/dashboard" className="w-fit rounded bg-foreground px-4 py-2 text-background">
        Open my dashboard
      </Link>
    </main>
  );
}
