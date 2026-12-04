"""Generate a synthetic Indian bank statement (HDFC-style CSV) plus ground-truth labels.

    python ml/generate_sample.py                      # 150 rows over 3 months
    python ml/generate_sample.py --rows 300 --seed 7

Writes:
  ml/data/sample_statement.csv  what the parser ingests (looks like a real bank export)
  ml/data/sample_labels.csv     per-row merchant, category, mode, is_anomaly (for evaluation)
No real personal data.
"""

import argparse
import csv
import random
from datetime import date, timedelta
from pathlib import Path

CARD = "4312XXXXXXXX1234"
PAYER_HANDLES = ["OKICICI", "OKSBI", "OKAXIS", "OKHDFCBANK", "YBL", "PAYTM", "IBL"]
IFSCS = ["UTIB0000100", "HDFC0000240", "ICIC0000011", "SBIN0001234"]

# merchant -> (category, merchant VPA, typical amount range in INR). Categories match the 7 the model predicts.
MERCHANTS = {
    "Swiggy": ("Food & Dining", "swiggy.stores@axisbank", (120, 900)),
    "Zomato": ("Food & Dining", "zomato.order@hdfcbank", (150, 1000)),
    "Blinkit": ("Food & Dining", "blinkit.grofers@hdfcbank", (80, 1500)),
    "BigBasket": ("Food & Dining", "bigbasket@icici", (300, 3000)),
    "Amazon Pay": ("Shopping", "amazonpay@apl", (199, 5000)),
    "Myntra": ("Shopping", "myntra@icici", (400, 4000)),
    "Uber": ("Travel & Commute", "uber.india@hdfcbank", (90, 700)),
    "Ola": ("Travel & Commute", "olacabs@ybl", (80, 600)),
    "IRCTC": ("Travel & Commute", "irctc.uts@sbi", (150, 2500)),
    "Indian Oil": ("Travel & Commute", "iocl.pump@sbi", (300, 3000)),
    "Airtel": ("Bills & Utilities", "airtel.payments@airtel", (299, 999)),
    "BESCOM": ("Bills & Utilities", "bescom@billdesk", (600, 2500)),
    "PVR INOX": ("Shopping", "pvrinox@icici", (250, 1200)),
    "Apollo Pharmacy": ("Shopping", "apollopharmacy@ybl", (100, 2000)),
}
SUBSCRIPTIONS = {"Netflix": 649.0, "Spotify": 139.0, "YouTube Premium": 149.0}
FRIENDS = ["PRIYA SHARMA", "ARJUN MEHTA", "NEHA REDDY"]


def ref(rng):
    return rng.randrange(10**8, 10**12)


def narration(rng, name, vpa):
    """Same merchant, three real-world shapes (plus truncation) so the parser has to work for it."""
    style = rng.choices(["slash", "dash", "pos"], weights=[6, 3, 2])[0]
    if style == "slash":
        return "UPI", f"UPI/{ref(rng)}/{name.upper()}/{rng.choice(PAYER_HANDLES)}"
    if style == "dash":  # banks often truncate the payee name
        return "UPI", f"UPI-{name.upper()[:10]}-{vpa}-{rng.choice(IFSCS)}-{ref(rng)}-PAYMENT"
    return "CARD", f"POS {CARD} {name.upper()}"


def generate(rows: int, months: int, seed: int, start: date = date(2026, 1, 1)):
    """Returns (txn_date, narration, ref_no, withdrawal, deposit, merchant, category, mode, is_anomaly) tuples."""
    rng = random.Random(seed)
    month_starts = [date(start.year + (start.month - 1 + m) // 12, (start.month - 1 + m) % 12 + 1, 1) for m in range(months)]
    out = []

    for ms in month_starts:
        mon = f"{ms:%b%Y}".upper()
        out.append((ms, f"NEFT-CR-HDFC0000123-ACME TECH PVT LTD-SALARY {mon}", ref(rng), 0.0, 85000.0, "Acme Tech", "Salary & Income", "NEFT", 0))
        out.append((ms + timedelta(days=2), f"IMPS-{ref(rng)}-RAMESH KUMAR-SBIN-XXXXXXX4821-RENT {mon}", ref(rng), 22000.0, 0.0, "Ramesh Kumar", "Bills & Utilities", "IMPS", 0))
        for name, price in SUBSCRIPTIONS.items():
            out.append((ms + timedelta(days=rng.randrange(4, 8)), f"ACH-DR-{name.upper()}-{ref(rng)}", ref(rng), price, 0.0, name, "Subscriptions", "ACH", 0))
        out.append((ms + timedelta(days=rng.randrange(8, 20)), f"ATW-{CARD}-S1AW{rng.randrange(1000, 9999)}-BANGALORE", ref(rng), float(rng.choice([2000, 3000, 5000])), 0.0, "ATM Cash", "Transfers & UPI", "ATM", 0))
        for friend in rng.sample(FRIENDS, 2):
            out.append((ms + timedelta(days=rng.randrange(0, 28)), f"UPI/{ref(rng)}/{friend}/{rng.choice(PAYER_HANDLES)}", ref(rng), float(rng.randrange(100, 3000)), 0.0, friend.title(), "Transfers & UPI", "UPI", 0))

    # Deliberate anomalies (is_anomaly=1) for the Isolation Forest phase
    m1, m2, m3 = month_starts[0], month_starts[min(1, months - 1)], month_starts[-1]
    netflix_day = m2 + timedelta(days=15)
    out += [
        (m1 + timedelta(days=20), f"UPI/{ref(rng)}/SWIGGY/OKICICI", ref(rng), 6850.0, 0.0, "Swiggy", "Food & Dining", "UPI", 1),  # 7x normal order
        (m2 + timedelta(days=12), f"POS {CARD} LUXE ELECTRONICS DUBAI AE", ref(rng), 48999.0, 0.0, "Luxe Electronics", "Shopping", "CARD", 1),  # foreign, huge
        (netflix_day, f"ACH-DR-NETFLIX-{ref(rng)}", ref(rng), 649.0, 0.0, "Netflix", "Subscriptions", "ACH", 1),  # duplicate charge...
        (netflix_day, f"ACH-DR-NETFLIX-{ref(rng)}", ref(rng), 649.0, 0.0, "Netflix", "Subscriptions", "ACH", 1),  # ...same day
        (m3 + timedelta(days=9), f"UPI/{ref(rng)}/QWERTY TRADERS/YBL", ref(rng), 25000.0, 0.0, "Qwerty Traders", "Transfers & UPI", "UPI", 1),  # new payee, big
    ]

    remaining = rows - len(out)
    if remaining < 0:
        raise SystemExit(f"--rows must be at least {len(out)} for {months} months")
    for _ in range(remaining):
        name = rng.choice(list(MERCHANTS))
        category, vpa, (lo, hi) = MERCHANTS[name]
        mode, text = narration(rng, name, vpa)
        day = rng.choice(month_starts) + timedelta(days=rng.randrange(0, 28))
        out.append((day, text, ref(rng), round(rng.uniform(lo, hi), 2), 0.0, name, category, mode, 0))

    out.sort(key=lambda r: (r[0], -r[4]))  # by date, credits first within a day
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--rows", type=int, default=150)
    p.add_argument("--months", type=int, default=3)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--opening-balance", type=float, default=100000.0)
    p.add_argument("--out-dir", type=Path, default=Path(__file__).parent / "data")
    args = p.parse_args()

    rows = generate(args.rows, args.months, args.seed)
    # self-check: exact row count, 5 anomaly rows, and the same seed reproduces the same statement
    assert len(rows) == args.rows
    assert sum(r[8] for r in rows) == 5
    assert rows == generate(args.rows, args.months, args.seed)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    balance = args.opening_balance
    with (args.out_dir / "sample_statement.csv").open("w", newline="", encoding="utf-8") as s, \
         (args.out_dir / "sample_labels.csv").open("w", newline="", encoding="utf-8") as labels_file:
        sw, lw = csv.writer(s), csv.writer(labels_file)
        # real exports start with account details before the table; the parser must skip them
        sw.writerow(["Statement of account", "LedgerLens Sample Bank"])
        sw.writerow(["Account No", "XXXXXXXX7788"])
        sw.writerow([])
        sw.writerow(["Date", "Narration", "Chq./Ref.No.", "Value Dt", "Withdrawal Amt.", "Deposit Amt.", "Closing Balance"])
        lw.writerow(["row", "merchant", "category", "payment_mode", "is_anomaly"])
        for i, (d, text, ref_no, wd, dep, merchant, category, mode, anomaly) in enumerate(rows, start=1):
            balance = round(balance - wd + dep, 2)
            sw.writerow([f"{d:%d/%m/%y}", text, f"{ref_no:016d}", f"{d:%d/%m/%y}",
                         f"{wd:,.2f}" if wd else "", f"{dep:,.2f}" if dep else "", f"{balance:,.2f}"])
            lw.writerow([i, merchant, category, mode, anomaly])
    print(f"wrote {len(rows)} rows ({sum(r[8] for r in rows)} anomalies) to {args.out_dir}")


if __name__ == "__main__":
    main()
