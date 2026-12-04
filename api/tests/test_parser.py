from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.auth import CurrentUser, get_current_user
from app.main import app
from app.parser import clean_merchant, parse_statement, payment_mode

client = TestClient(app)


@pytest.mark.parametrize(
    "narration, mode, merchant",
    [
        ("UPI/418293841/SWIGGY/OKICICI", "UPI", "Swiggy"),
        ("UPI/99281723/IRCTC/OKSBI", "UPI", "IRCTC"),
        ("UPI-AMAZON PAY-amazonpay@apl-UTIB0000100-412345678901-PAYMENT", "UPI", "Amazon"),
        ("TO TRANSFER-UPI/DR/412345678901/ZOMATO/YESB/zomato@ybl/Payment", "UPI", "Zomato"),
        ("POS 4312XXXXXXXX1234 AMAZON PAY", "CARD", "Amazon"),
        ("UPI/77123/BUNDL TECHNOLOGIES/YBL", "UPI", "Swiggy"),  # legal name -> brand
        ("POS 4312XXXXXXXX1234 APOLLO PHA", "CARD", "Apollo Pharmacy"),  # cut short by the bank
        ("NEFT-CR-HDFC0000123-ACME TECH PVT LTD-SALARY JAN2026", "NEFT", "Acme Tech"),
        ("IMPS-811956239313-RAMESH KUMAR-SBIN-XXXXXXX4821-RENT", "IMPS", "Ramesh Kumar"),
        ("ACH-DR-NETFLIX-1234567", "ACH", "Netflix"),
        ("ATW-4312XXXXXXXX1234-S1AW0123-BANGALORE", "ATM", "ATM Cash"),
        ("SOMETHING ODD", "OTHER", "Something Odd"),
    ],
)
def test_mode_and_merchant(narration, mode, merchant):
    assert payment_mode(narration) == mode
    assert clean_merchant(narration, mode) == merchant


HDFC_CSV = b"""Statement of account,Sample Bank
Account No,XXXXXXXX7788

Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance
01/01/26,NEFT-CR-HDFC0000123-ACME TECH PVT LTD-SALARY,0001,01/01/26,,"85,000.00","1,85,000.00"
02/01/26,UPI/418293841/SWIGGY,0002,02/01/26,349.50,,"1,84,650.50"
,/OKICICI,,,,,
03/01/26,POS 4312XXXXXXXX1234 AMAZON PAY,0003,03/01/26,abc,,"1,84,000.00"
"""


def test_csv_with_preamble_wrapped_line_and_bad_row():
    txns, warnings = parse_statement(HDFC_CSV, "statement.csv")
    assert len(txns) == 2
    salary, swiggy = txns
    assert salary == {
        "txn_date": date(2026, 1, 1),
        "raw_narration": "NEFT-CR-HDFC0000123-ACME TECH PVT LTD-SALARY",
        "clean_merchant": "Acme Tech",
        "payment_mode": "NEFT",
        "txn_type": "CREDIT",
        "amount": 85000.0,
        "balance": 185000.0,
        "occurrence_index": 1,
    }
    assert swiggy["raw_narration"] == "UPI/418293841/SWIGGY /OKICICI"  # wrapped line merged
    assert (swiggy["txn_type"], swiggy["amount"], swiggy["clean_merchant"]) == ("DEBIT", 349.5, "Swiggy")
    assert len(warnings) == 1 and "unreadable amount" in warnings[0]  # bad row reported, not silently lost


def test_sbi_style_headers():
    csv = b"Txn Date,Value Date,Description,Ref No./Cheque No.,Debit,Credit,Balance\n05 Feb 2026,05 Feb 2026,TO TRANSFER-UPI/DR/412345678901/ZOMATO/YESB/zomato@ybl/Payment,,250.00,,9750.00\n"
    (txn,), _ = parse_statement(csv, "sbi.csv")
    assert (txn["txn_date"], txn["clean_merchant"], txn["amount"], txn["balance"]) == (date(2026, 2, 5), "Zomato", 250.0, 9750.0)


def test_missing_header_is_an_error():
    with pytest.raises(ValueError, match="header row"):
        parse_statement(b"a,b,c\n1,2,3\n", "x.csv")


@pytest.fixture
def signed_in():
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="test-user", token="test-token")
    yield
    app.dependency_overrides.clear()


def test_endpoint_requires_login():
    r = client.post("/api/parse-statement", files={"file": ("statement.csv", HDFC_CSV, "text/csv")})
    assert r.status_code == 401


def test_endpoint_parses_csv(signed_in):
    r = client.post("/api/parse-statement", files={"file": ("statement.csv", HDFC_CSV, "text/csv")})
    assert r.status_code == 200
    assert r.json()["count"] == 2


def test_endpoint_rejects_other_files(signed_in):
    r = client.post("/api/parse-statement", files={"file": ("notes.txt", b"hello", "text/plain")})
    assert r.status_code == 400


def _ruled_pdf(rows: list[list[str]]) -> bytes:
    """A minimal one-page PDF with a ruled table (grid lines + text), like most bank statement PDFs."""
    widths, height, x0, top = [60, 250, 80, 80, 90], 18, 30, 760
    xs = [x0 + sum(widths[:i]) for i in range(len(widths) + 1)]
    ys = [top - i * height for i in range(len(rows) + 1)]
    ops = ["0.5 w"]
    ops += [f"{xs[0]} {y} m {xs[-1]} {y} l S" for y in ys]
    ops += [f"{x} {ys[0]} m {x} {ys[-1]} l S" for x in xs]
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            ops.append(f"BT /F1 7 Tf {xs[c] + 2} {ys[r] - 12} Td ({safe}) Tj ET")
    stream = "\n".join(ops).encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for n, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)


def test_pdf_statement_matches_csv():
    rows = [
        ["Date", "Narration", "Withdrawal Amt.", "Deposit Amt.", "Closing Balance"],
        ["01/01/26", "NEFT-CR-HDFC0000123-ACME TECH PVT LTD-SALARY", "", "85,000.00", "1,85,000.00"],
        ["02/01/26", "UPI/418293841/SWIGGY/OKICICI", "349.50", "", "1,84,650.50"],
    ]
    pdf_txns, warnings = parse_statement(_ruled_pdf(rows), "statement.pdf")
    csv_txns, _ = parse_statement("\n".join(",".join(f'"{c}"' for c in r) for r in rows).encode(), "statement.csv")
    assert warnings == [] and len(pdf_txns) == 2
    assert pdf_txns == csv_txns


def test_damaged_pdf_is_a_clear_error():
    with pytest.raises(ValueError, match="Could not open PDF"):
        parse_statement(b"%PDF-1.4 not really a pdf", "broken.pdf")


def test_identical_rows_without_balance_are_numbered():
    csv = b"""Date,Narration,Debit,Credit
05/02/26,UPI/1/CHAI POINT,40.00,
05/02/26,UPI/1/CHAI POINT,40.00,
05/02/26,UPI/2/METRO,40.00,
06/02/26,UPI/1/CHAI POINT,40.00,
"""
    txns, _ = parse_statement(csv, "no-balance.csv")
    assert [t["balance"] for t in txns] == [None] * 4
    assert [t["occurrence_index"] for t in txns] == [1, 2, 1, 1]  # only the same-day repeat counts up
