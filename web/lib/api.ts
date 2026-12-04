// Typed client for the FastAPI backend. Every call carries the signed-in user's Supabase token;
// the API checks it and Postgres row-level security decides what that user can see.
import { supabase } from "@/lib/supabase";

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export type TxnType = "DEBIT" | "CREDIT";

export type PredictionSource = "rule" | "ml" | "llm";

export type Transaction = {
  id: string;
  statement_id: string;
  txn_date: string; // YYYY-MM-DD
  raw_narration: string;
  clean_merchant: string;
  payment_mode: string;
  txn_type: TxnType;
  amount: number;
  balance: number | null;
  category: string | null; // the model's guess
  confidence_score: number | null; // null for LLM answers: they have no calibrated score
  prediction_source: PredictionSource | null; // which tier of the categorizer chose `category`
  user_corrected_category: string | null; // the user's fix
  effective_category: string | null; // what to show: the fix if any, else the guess
  is_anomaly: boolean;
  anomaly_reason: string | null;
  created_at: string;
};

export type TransactionPage = { items: Transaction[]; total: number; limit: number; offset: number };

export type ParsedTransaction = Pick<
  Transaction,
  "txn_date" | "raw_narration" | "clean_merchant" | "payment_mode" | "txn_type" | "amount" | "balance"
>;

export type ParseResult = { count: number; transactions: ParsedTransaction[]; warnings: string[] };

export type StatementSummary = {
  statement_id: string;
  filename: string;
  bank_name: string | null;
  uploaded_at: string;
  total_credits: number;
  total_debits: number;
  parsed: number;
  inserted: number;
  duplicates_skipped: number;
  anomalies: number;
  warnings: string[];
};

export type Subscription = {
  merchant: string;
  category: string | null;
  cadence: "monthly" | "yearly";
  amount: number; // a typical charge
  monthly_amount: number;
  annual_amount: number;
  charges: number;
  last_charge: string; // YYYY-MM-DD
  next_expected: string;
};

export type SubscriptionSummary = {
  subscriptions: Subscription[];
  monthly_total: number;
  annual_total: number;
  as_of: string | null; // newest debit: detection is relative to it, not to today
};

export type ChartType = "metric" | "bar_chart" | "pie_chart" | "table";

export type AskResult = {
  question: string;
  answer: string; // built by the API from the rows, never written by the LLM
  title: string;
  sql: string; // exactly what ran
  chart_type: ChartType;
  unit: "inr" | "count" | "none";
  rows: Record<string, string | number | boolean | null>[];
};

export type ModelInfo = {
  kind: string;
  macro_f1: number; // on merchants the model never saw (grouped CV)
  random_split_f1: number | null; // same model on a random split: inflated, for comparison
  per_category_f1: Record<string, number> | null;
  n_train: number;
  n_feedback: number;
  trained_at: string;
};

export type RetrainResult = { feedback_rows: number; previous: ModelInfo; candidate: ModelInfo; promoted: boolean; forced: boolean };

export type TransactionFilters = {
  limit?: number;
  offset?: number;
  category?: string;
  txn_type?: TxnType;
  is_anomaly?: boolean;
  search?: string;
};

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public detail?: unknown, // FastAPI's `detail`, e.g. {message, sql} from /api/ask
  ) {
    super(message);
  }
}

// FastAPI puts the reason in `detail`: a string, an object like {message, warnings}, or a list of validation errors.
function detailText(detail: unknown): string | null {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((d) => d?.msg ?? String(d)).join("; ");
  if (detail && typeof detail === "object" && "message" in detail) return String(detail.message);
  return null;
}

const FALLBACK: Record<number, string> = {
  401: "Your session has expired. Please sign in again.",
  409: "This was already imported.",
  413: "File too large (max 5 MB).",
  416: "That page is past the end of the results.",
  422: "The server could not use that input.",
};

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const { data } = await supabase.auth.getSession();
  const token = data.session?.access_token;
  if (!token) throw new ApiError(401, FALLBACK[401]);

  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, {
      ...init,
      headers: { ...init.headers, Authorization: `Bearer ${token}` },
    });
  } catch {
    throw new ApiError(0, `Cannot reach the API at ${API_URL}. Is it running?`);
  }
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    const text = res.status === 401 ? FALLBACK[401] : detailText(body?.detail);
    throw new ApiError(res.status, text ?? FALLBACK[res.status] ?? `Request failed (HTTP ${res.status})`, body?.detail);
  }
  return res.json() as Promise<T>;
}

function fileForm(file: File, extra: Record<string, string | undefined> = {}): FormData {
  const form = new FormData();
  form.append("file", file);
  for (const [key, value] of Object.entries(extra)) if (value) form.append(key, value);
  return form;
}

export const api = {
  listTransactions(filters: TransactionFilters = {}) {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(filters)) if (value !== undefined && value !== "") params.set(key, String(value));
    return request<TransactionPage>(`/api/transactions?${params}`);
  },

  // The dashboard needs every row for its totals and charts.
  // shortcut: fetches all pages in the browser (fine for a few thousand rows); add a summary endpoint past that.
  async allTransactions(): Promise<Transaction[]> {
    const limit = 200; // the API's maximum page size
    const first = await api.listTransactions({ limit });
    const rest = await Promise.all(
      Array.from({ length: Math.max(0, Math.ceil(first.total / limit) - 1) }, (_, i) => api.listTransactions({ limit, offset: (i + 1) * limit })),
    );
    return [first, ...rest].flatMap((page) => page.items);
  },

  setCategory(id: string, category: string) {
    return request<Transaction>(`/api/transactions/${id}/category`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ category }),
    });
  },

  parseStatement(file: File, password?: string) {
    return request<ParseResult>("/api/parse-statement", { method: "POST", body: fileForm(file, { password }) });
  },

  uploadStatement(file: File, opts: { password?: string; bankName?: string } = {}) {
    return request<StatementSummary>("/api/statements/upload", {
      method: "POST",
      body: fileForm(file, { password: opts.password, bank_name: opts.bankName }),
    });
  },

  parseSms(text: string) {
    return request<ParseResult>("/api/statements/parse-sms", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    });
  },

  importSms(text: string, bankName?: string) {
    return request<StatementSummary>("/api/statements/import-sms", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, bank_name: bankName }),
    });
  },

  seedDemo() {
    return request<StatementSummary>("/api/demo/seed", { method: "POST" });
  },

  subscriptions() {
    return request<SubscriptionSummary>("/api/subscriptions");
  },

  ask(question: string) {
    return request<AskResult>("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
    });
  },

  modelInfo() {
    return request<ModelInfo>("/api/ml/model");
  },

  deleteMyData() {
    return request<{ statements_deleted: number; transactions_deleted: number }>("/api/me/data", { method: "DELETE" });
  },

  retrainFromFeedback() {
    return request<RetrainResult>("/api/ml/retrain-from-feedback", { method: "POST" }); // admins only (403 otherwise)
  },
};
