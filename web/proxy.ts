import { NextResponse, type NextRequest } from "next/server";

const isDev = process.env.NODE_ENV !== "production";
const origin = (url: string) => url.replace(/\/$/, "");
const api = origin(process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000");
const supabase = origin(process.env.NEXT_PUBLIC_SUPABASE_URL ?? "http://127.0.0.1:44321");

// A fresh nonce per page load: only Next's own scripts carry it, so an injected inline script never runs.
export function proxy(request: NextRequest) {
  const nonce = btoa(crypto.randomUUID());
  const csp = [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${isDev ? " 'unsafe-eval'" : ""}`,
    "style-src 'self' 'unsafe-inline'", // charts set inline styles
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    `connect-src 'self' ${api} ${supabase}${isDev ? " http://localhost:8000 http://127.0.0.1:8000 http://127.0.0.1:44321 http://localhost:44321" : ""} https://*.ingest.sentry.io https://*.ingest.us.sentry.io https://*.ingest.de.sentry.io`,
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ");

  const headers = new Headers(request.headers);
  headers.set("x-nonce", nonce);
  headers.set("Content-Security-Policy", csp); // Next reads the nonce from here
  const response = NextResponse.next({ request: { headers } });
  response.headers.set("Content-Security-Policy", csp);
  return response;
}

export const config = { matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"] };
