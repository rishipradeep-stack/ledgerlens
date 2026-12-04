"""Find recurring charges in a user's debits: same merchant, an amount within 10%, every month or every year.

Per merchant, charges are grouped by amount (each group spans at most +10%). In each group, a chain is built
from the charge nearest each slot of a fixed schedule (first charge + n cycles, give or take 4 days), so a duplicate
charge or an extra top-up in the same cycle doesn't break the rhythm. The group is recurring when:
  - the chain fills 3+ consecutive slots (2+ full cycles): subscriptions bill on about the same date, while
    random purchases that happen to cost the same drift (pharmacy bills of ~₹980 on Jan 13, Feb 15, Mar 20),
  - the chain is at least half of the group (a ₹300 Swiggy order every few days is not a subscription),
  - the last charge is recent enough that it hasn't been cancelled.
"""

from datetime import date, timedelta
from statistics import median

TOLERANCE = 0.10
MIN_CHARGES = 3
CYCLES = {"monthly": 30.44, "yearly": 365.25}  # average days per cycle
DRIFT_DAYS = 4  # weekends and bank holidays move a charge by a few days
GRACE_DAYS = 15  # how late the next charge may be before we assume it was cancelled
SKIP_MERCHANTS = {"Unknown", "ATM Cash"}


def _amount_groups(charges: list[dict]) -> list[list[dict]]:
    groups: list[list[dict]] = []
    for c in sorted(charges, key=lambda c: c["amount"]):
        if groups and c["amount"] <= groups[-1][0]["amount"] * (1 + TOLERANCE):
            groups[-1].append(c)
        else:
            groups.append([c])
    return groups


def _chain(group: list[dict], period: float) -> list[dict] | None:
    """Charges filling consecutive cycle slots (anchor + n * period, give or take DRIFT_DAYS), or None."""
    charges = sorted(group, key=lambda c: c["txn_date"])
    for start, anchor in enumerate(charges):  # a one-off charge before the subscription began can't anchor it
        kept = [anchor]
        while True:
            slot = len(kept) * period  # days from the anchor to the next expected charge
            near = [(abs((c["txn_date"] - anchor["txn_date"]).days - slot), i) for i, c in enumerate(charges) if i > start]
            near = [n for n in near if n[0] <= DRIFT_DAYS]
            if not near:
                break
            kept.append(charges[min(near)[1]])  # the closest one; a duplicate in the same cycle is left out, not counted
        if len(kept) >= MIN_CHARGES and len(kept) * 2 >= len(group):
            return kept
    return None


def detect_subscriptions(debits: list[dict], as_of: date | None = None) -> list[dict]:
    """debits need txn_date (date), clean_merchant, amount and optionally category.
    as_of defaults to the newest debit, so an old statement still shows what was active at the time."""
    if not debits:
        return []
    as_of = as_of or max(d["txn_date"] for d in debits)
    by_merchant: dict[str, list[dict]] = {}
    for d in debits:
        if d["clean_merchant"] not in SKIP_MERCHANTS:
            by_merchant.setdefault(d["clean_merchant"], []).append(d)

    found = []
    for merchant, charges in by_merchant.items():
        for group in _amount_groups(charges):
            for cadence, period in CYCLES.items():
                kept = _chain(group, period)
                if not kept:
                    continue
                last = kept[-1]["txn_date"]
                if (as_of - last).days > period + GRACE_DAYS:
                    break  # stopped: probably cancelled
                amount = round(median(c["amount"] for c in kept), 2)
                monthly = amount if cadence == "monthly" else round(amount / 12, 2)
                found.append({
                    "merchant": merchant,
                    "category": kept[-1].get("category"),
                    "cadence": cadence,
                    "amount": amount,
                    "monthly_amount": monthly,
                    "annual_amount": round(amount * 12, 2) if cadence == "monthly" else amount,
                    "charges": len(kept),
                    "last_charge": last,
                    "next_expected": kept[0]["txn_date"] + timedelta(days=round(len(kept) * period)),
                })
                break
    return sorted(found, key=lambda s: -s["monthly_amount"])
