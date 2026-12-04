// The 7 categories the model predicts (same order as api/app/ml/training_data.py). The order is also
// the keyboard shortcut (1-7) and the chart colour slot, so a category keeps its colour everywhere.
export const CATEGORIES = [
  "Food & Dining",
  "Travel & Commute",
  "Shopping",
  "Bills & Utilities",
  "Transfers & UPI",
  "Salary & Income",
  "Subscriptions",
] as const;

export const categoryColor = (category: string) => {
  const slot = CATEGORIES.indexOf(category as (typeof CATEGORIES)[number]);
  return slot === -1 ? "var(--muted)" : `var(--series-${slot + 1})`;
};

// Rows the model was unsure about go to the review queue.
export const LOW_CONFIDENCE = 0.65;

// Which tier of the categorizer chose a category, in words.
export function predictionNote(t: { prediction_source: string | null; confidence_score: number | null }) {
  if (t.prediction_source === "rule") return "known merchant rule";
  if (t.prediction_source === "llm") return "suggested by the local LLM";
  return t.confidence_score === null ? "model guess" : `model ${Math.round(t.confidence_score * 100)}% sure`;
}

export const SOURCE_LABEL: Record<string, string> = { rule: "Rule", ml: "ML", llm: "LLM" };

// Indian grouping: 1,85,000
const rupees = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 });
const rupeesExact = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" });
const compact = new Intl.NumberFormat("en-IN", { notation: "compact", maximumFractionDigits: 1 });

export const inr = (amount: number) => rupees.format(amount);
export const inrExact = (amount: number) => rupeesExact.format(amount);
export const inrCompact = (amount: number) => `₹${compact.format(amount)}`;

// "2026-01-05" -> "5 Jan 2026". Parsed as UTC parts so the day never shifts with the browser's time zone.
const day = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
const month = new Intl.DateTimeFormat("en-IN", { month: "short", year: "2-digit", timeZone: "UTC" });
export const formatDate = (iso: string) => day.format(new Date(`${iso}T00:00:00Z`));
export const monthKey = (iso: string) => iso.slice(0, 7); // "2026-01"
export const formatMonth = (key: string) => month.format(new Date(`${key}-01T00:00:00Z`));
