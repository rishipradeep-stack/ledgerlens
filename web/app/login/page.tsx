"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { supabase } from "@/lib/supabase";

// UI only. Who may actually use the app is enforced by ALLOWED_EMAILS in the API; no address belongs in public JS.
const SIGNUPS_CLOSED = process.env.NEXT_PUBLIC_SIGNUPS_CLOSED === "true";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(mode: "signin" | "signup") {
    setBusy(true);
    setError(null);
    const { error } =
      mode === "signin"
        ? await supabase.auth.signInWithPassword({ email, password })
        : await supabase.auth.signUp({ email, password });
    setBusy(false);
    if (error) return setError(error.message);
    router.push("/dashboard");
  }

  return (
    <main className="mx-auto flex w-full max-w-sm flex-1 flex-col justify-center gap-4 p-6">
      <h1 className="text-2xl font-semibold">Sign in to LedgerLens</h1>
      <form
        className="flex flex-col gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          submit("signin");
        }}
      >
        <label className="flex flex-col gap-1 text-sm">
          Email
          <input
            type="email"
            required
            autoComplete="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="rounded-sm border border-border bg-background px-3 py-2"
          />
        </label>
        <label className="flex flex-col gap-1 text-sm">
          Password
          <input
            type="password"
            required
            minLength={6}
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="rounded-sm border border-border bg-background px-3 py-2"
          />
        </label>
        {error && (
          <p role="alert" className="text-sm text-red-600">
            {error}
          </p>
        )}
        <button disabled={busy} className="rounded-sm bg-foreground px-3 py-2 text-background disabled:opacity-50">
          Sign in
        </button>
        {SIGNUPS_CLOSED ? (
          <p className="text-center text-xs text-muted">New sign-ups are closed. Access is currently restricted.</p>
        ) : (
          <button
            type="button"
            disabled={busy}
            onClick={() => submit("signup")}
            className="rounded-sm border border-border bg-background px-3 py-2 disabled:opacity-50"
          >
            Create account
          </button>
        )}
      </form>
    </main>
  );
}
