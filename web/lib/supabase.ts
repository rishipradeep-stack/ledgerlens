import { createClient } from "@supabase/supabase-js";

// shortcut: browser-only session (localStorage); switch to @supabase/ssr when server components need the user.
export const supabase = createClient(
  process.env.NEXT_PUBLIC_SUPABASE_URL!,
  process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY!,
);
