// Neutralize Excel/Sheets CSV formula injection by prefixing cells that start with =, +, -, @, tab or CR.
const FORMULA_TRIGGER = /^[=+\-@\t\r]/;

export function sanitizeCsvCell(value: unknown): string {
  if (value === null || value === undefined) return "";
  const raw = String(value);
  const safe = FORMULA_TRIGGER.test(raw.trimStart()) ? `'${raw}` : raw;
  return /[",\n\r]/.test(safe) ? `"${safe.replaceAll('"', '""')}"` : safe;
}

export function buildSafeCsv<T extends Record<string, unknown>>(rows: T[], columns: (keyof T)[]): string {
  const header = columns.map((c) => sanitizeCsvCell(String(c))).join(",");
  const body = rows.map((row) => columns.map((col) => sanitizeCsvCell(row[col])).join(","));
  return [header, ...body].join("\r\n");
}
