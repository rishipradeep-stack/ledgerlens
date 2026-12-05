import hashlib
import struct
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.auth import CurrentUser, get_current_user
from app.main import app
from app.parser import (
    ScannedPdfError,
    UnprocessableStatementError,
    clean_merchant,
    parse_statement,
    payment_mode,
)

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


def _rc4(key: bytes, data: bytes) -> bytes:
    s = list(range(256))
    j = 0
    for i in range(256):
        j = (j + s[i] + key[i % len(key)]) % 256
        s[i], s[j] = s[j], s[i]
    i = j = 0
    out = bytearray()
    for b in data:
        i = (i + 1) % 256
        j = (j + s[i]) % 256
        s[i], s[j] = s[j], s[i]
        out.append(b ^ s[(s[i] + s[j]) % 256])
    return bytes(out)


def _encrypted_ruled_pdf(rows: list[list[str]], password: str) -> bytes:
    """Minimal RC4-encrypted PDF 1.4 (Standard Security Handler R=2) to exercise real PDF decryption."""
    pad = bytes.fromhex("28bf4e5e4e758a4164004e56fffa01082e2e00b6d0683e802f0ca9fe6453697a")
    user_pad = (password.encode("latin-1") + pad)[:32]
    owner_key = _rc4(hashlib.md5(user_pad).digest()[:5], user_pad)
    p_val = -4
    file_id = b"0123456789abcdef"
    enc_key = hashlib.md5(user_pad + owner_key + struct.pack("<i", p_val) + file_id).digest()[:5]
    user_key = _rc4(enc_key, pad)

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
    stream_plain = "\n".join(ops).encode()
    obj5_key = hashlib.md5(enc_key + b"\x05\x00\x00\x00\x00").digest()[:10]
    stream_enc = _rc4(obj5_key, stream_plain)

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream_enc), stream_enc),
        b"<< /Filter /Standard /V 1 /R 2 /O <%s> /U <%s> /P %d >>" % (owner_key.hex().encode(), user_key.hex().encode(), p_val),
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for n, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += (
        b"trailer\n<< /Size %d /Root 1 0 R /Encrypt 6 0 R /ID [<%s> <%s>] >>\nstartxref\n%d\n%%%%EOF\n"
        % (len(objects) + 1, file_id.hex().encode(), file_id.hex().encode(), xref)
    )
    return bytes(out)


def test_password_protected_pdf():
    rows = [
        ["Date", "Narration", "Withdrawal Amt.", "Deposit Amt.", "Closing Balance"],
        ["02/01/26", "UPI/418293841/SWIGGY/OKICICI", "349.50", "", "1,84,650.50"],
    ]
    pdf_bytes = _encrypted_ruled_pdf(rows, "bank1234")
    with pytest.raises(ValueError, match="password-protected"):
        parse_statement(pdf_bytes, "protected.pdf")
    with pytest.raises(ValueError, match="Incorrect PDF password"):
        parse_statement(pdf_bytes, "protected.pdf", password="wrong")
    txns, warnings = parse_statement(pdf_bytes, "protected.pdf", password="bank1234")
    assert warnings == [] and len(txns) == 1
    assert (txns[0]["clean_merchant"], txns[0]["amount"]) == ("Swiggy", 349.5)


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


def test_single_amount_and_drcr_and_dated_headers():
    csv = b"""Date (DD/MM/YYYY);Particulars;Dr / Cr;Amount (INR);Balance (INR)
04/12/2026 14:22:10;UPI/418293841/SWIGGY/OKICICI;DR;450.00;9550.00
05/12/2026;NEFT-CR-ACME TECH-SALARY;CR;85,000.00;94,550.00
06/12/2026;POS AMAZON;;-1299.00;93,251.00
07/12/2026;UPI REFUND;;500.00 (Cr);93,751.00
"""
    txns, warnings = parse_statement(csv, "kotak.csv")
    assert warnings == []
    assert [(t["txn_type"], t["amount"], t["clean_merchant"], t["balance"]) for t in txns] == [
        ("DEBIT", 450.0, "Swiggy", 9550.0),
        ("CREDIT", 85000.0, "Acme Tech", 94550.0),
        ("DEBIT", 1299.0, "Amazon", 93251.0),
        ("CREDIT", 500.0, "Upi Refund", 93751.0),
    ]


def test_pdf_with_ruled_metadata_box_and_borderless_table():
    """Page 1 has a ruled Account Summary box and a borderless text-aligned transaction table below it."""
    ops = [
        # Ruled metadata box at top (would trick naive extract_tables() into ignoring text table below)
        "0.5 w",
        "30 760 200 -36 re S",
        "30 742 m 230 742 l S",
        "110 760 m 110 724 l S",
        "BT /F1 8 Tf 34 748 Td (Account Holder) Tj ET",
        "BT /F1 8 Tf 114 748 Td (Rishi Pradeep) Tj ET",
        "BT /F1 8 Tf 34 730 Td (Account No) Tj ET",
        "BT /F1 8 Tf 114 730 Td (XXXX1234) Tj ET",
        # Borderless 2-row wrapped header + transaction rows below
        "BT /F1 8 Tf 30 680 Td (Txn) Tj ET",
        "BT /F1 8 Tf 100 680 Td (Transaction) Tj ET",
        "BT /F1 8 Tf 320 680 Td (Debit) Tj ET",
        "BT /F1 8 Tf 400 680 Td (Credit) Tj ET",
        "BT /F1 8 Tf 480 680 Td (Closing) Tj ET",
        "BT /F1 8 Tf 30 666 Td (Date) Tj ET",
        "BT /F1 8 Tf 100 666 Td (Particulars) Tj ET",
        "BT /F1 8 Tf 320 666 Td (\\(INR\\)) Tj ET",
        "BT /F1 8 Tf 400 666 Td (\\(INR\\)) Tj ET",
        "BT /F1 8 Tf 480 666 Td (Balance) Tj ET",
        "BT /F1 8 Tf 30 648 Td (04/12/2026) Tj ET",
        "BT /F1 8 Tf 100 648 Td (UPI/418293841/SWIGGY/OKICICI) Tj ET",
        "BT /F1 8 Tf 320 648 Td (450.00) Tj ET",
        "BT /F1 8 Tf 480 648 Td (12,550.00) Tj ET",
    ]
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

    txns, warnings = parse_statement(bytes(out), "borderless.pdf")
    assert warnings == [] and len(txns) == 1
    assert (txns[0]["txn_date"], txns[0]["clean_merchant"], txns[0]["amount"], txns[0]["balance"]) == (
        date(2026, 12, 4), "Swiggy", 450.0, 12550.0,
    )


def _pdf_from_pages(page_ops: list[list[str]]) -> bytes:
    """Builds a minimal multi-page PDF from raw PDF content-stream operator lists."""
    # Objects: 1=Catalog, 2=Pages, 3=Font, then per-page (Page, Contents)
    font_obj_num = 3
    page_nums = [4 + 2 * i for i in range(len(page_ops))]
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(f"{n} 0 R".encode() for n in page_nums), len(page_nums)),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, ops in enumerate(page_ops):
        page_num = page_nums[i]
        content_num = page_num + 1
        stream = "\n".join(ops).encode()
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 %d 0 R >> >> /Contents %d 0 R >>"
            % (font_obj_num, content_num),
        )
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))

    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for n, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)


def test_slice_style_borderless_pdf_with_tall_summary_and_apostrophe_dates():
    """Tall summary banner (01 Oct '26 - 31 Oct) above a borderless table with timestamps & no grid lines."""
    ops = [
        "BT /F1 12 Tf 30 760 Td (Slice Account Statement) Tj ET",
        "BT /F1 9 Tf 30 740 Td (Account Holder:) Tj ET",
        "BT /F1 9 Tf 140 740 Td (Rishi Pradeep) Tj ET",
        "BT /F1 9 Tf 30 725 Td (Statement Period:) Tj ET",
        "BT /F1 9 Tf 260 725 Td (01 Oct '26) Tj ET",
        "BT /F1 9 Tf 320 725 Td (- 31 Oct) Tj ET",
        "BT /F1 9 Tf 30 705 Td (Opening Balance) Tj ET",
        "BT /F1 9 Tf 140 705 Td (Rs. 25,000.00) Tj ET",
        "BT /F1 9 Tf 30 685 Td (Customer ID: SLICE99182) Tj ET",
        # Borderless table starts lower down
        "BT /F1 8 Tf 30 620 Td (Date & Time) Tj ET",
        "BT /F1 8 Tf 150 620 Td (Description) Tj ET",
        "BT /F1 8 Tf 360 620 Td (Amount) Tj ET",
        "BT /F1 8 Tf 440 620 Td (Type) Tj ET",
        "BT /F1 8 Tf 500 620 Td (Balance) Tj ET",
        "BT /F1 8 Tf 30 600 Td (05 Oct '26, 02:14 PM) Tj ET",
        "BT /F1 8 Tf 150 600 Td (UPI/418293841/SWIGGY/OKICICI) Tj ET",
        "BT /F1 8 Tf 360 600 Td (450.00) Tj ET",
        "BT /F1 8 Tf 440 600 Td (DR) Tj ET",
        "BT /F1 8 Tf 500 600 Td (24,550.00) Tj ET",
        "BT /F1 8 Tf 30 582 Td (06 Oct '26, 09:05 AM) Tj ET",
        "BT /F1 8 Tf 150 582 Td (NEFT-CR-ACME TECH-SALARY) Tj ET",
        "BT /F1 8 Tf 360 582 Td (85,000.00) Tj ET",
        "BT /F1 8 Tf 440 582 Td (CR) Tj ET",
        "BT /F1 8 Tf 500 582 Td (1,09,550.00) Tj ET",
    ]
    txns, warnings = parse_statement(_pdf_from_pages([ops]), "slice.pdf")
    assert warnings == [] and len(txns) == 2
    assert [(t["txn_date"], t["txn_type"], t["amount"], t["clean_merchant"], t["balance"]) for t in txns] == [
        (date(2026, 10, 5), "DEBIT", 450.0, "Swiggy", 24550.0),
        (date(2026, 10, 6), "CREDIT", 85000.0, "Acme Tech", 109550.0),
    ]


def test_multipage_pdf_skips_repeated_headers_footers_and_merges_continuations():
    p1 = [
        "BT /F1 8 Tf 30 740 Td (Date) Tj ET",
        "BT /F1 8 Tf 110 740 Td (Transaction Details) Tj ET",
        "BT /F1 8 Tf 350 740 Td (Withdrawal Amt) Tj ET",
        "BT /F1 8 Tf 450 740 Td (Deposit Amt) Tj ET",
        "BT /F1 8 Tf 30 720 Td (01/10/2026) Tj ET",
        "BT /F1 8 Tf 110 720 Td (UPI/418293841/SWIGGY) Tj ET",
        "BT /F1 8 Tf 350 720 Td (349.00) Tj ET",
        # Wrapped continuation line (narration only, no date or amounts)
        "BT /F1 8 Tf 110 706 Td (/OKICICI BANGALORE) Tj ET",
        "BT /F1 8 Tf 30 60 Td (Page 1 of 2) Tj ET",
        "BT /F1 8 Tf 110 60 Td (Generated on 01/11/2026) Tj ET",
    ]
    p2 = [
        "BT /F1 8 Tf 30 740 Td (Date) Tj ET",
        "BT /F1 8 Tf 110 740 Td (Transaction Details) Tj ET",
        "BT /F1 8 Tf 350 740 Td (Withdrawal Amt) Tj ET",
        "BT /F1 8 Tf 450 740 Td (Deposit Amt) Tj ET",
        "BT /F1 8 Tf 30 720 Td (02/10/2026) Tj ET",
        "BT /F1 8 Tf 110 720 Td (ACH-DR-NETFLIX-1234567) Tj ET",
        "BT /F1 8 Tf 350 720 Td (649.00) Tj ET",
        "BT /F1 8 Tf 30 60 Td (Page 2 of 2) Tj ET",
    ]
    txns, warnings = parse_statement(_pdf_from_pages([p1, p2]), "multipage.pdf")
    assert warnings == [] and len(txns) == 2
    assert txns[0]["raw_narration"] == "UPI/418293841/SWIGGY /OKICICI BANGALORE"
    assert txns[1]["clean_merchant"] == "Netflix"


def test_signed_amounts_without_balance_column_in_pdf():
    ops = [
        "BT /F1 8 Tf 30 740 Td (Txn Date) Tj ET",
        "BT /F1 8 Tf 130 740 Td (Merchant) Tj ET",
        "BT /F1 8 Tf 380 740 Td (Amount) Tj ET",
        "BT /F1 8 Tf 30 720 Td (04-10-2026) Tj ET",
        "BT /F1 8 Tf 130 720 Td (POS AMAZON PAY) Tj ET",
        "BT /F1 8 Tf 380 720 Td (-1,299.00) Tj ET",
        "BT /F1 8 Tf 30 702 Td (05-10-2026) Tj ET",
        "BT /F1 8 Tf 130 702 Td (NEFT REFUND) Tj ET",
        "BT /F1 8 Tf 380 702 Td (+500.00) Tj ET",
    ]
    txns, warnings = parse_statement(_pdf_from_pages([ops]), "signed.pdf")
    assert warnings == []
    assert [(t["txn_type"], t["amount"], t["balance"]) for t in txns] == [
        ("DEBIT", 1299.0, None),
        ("CREDIT", 500.0, None),
    ]


def test_scanned_image_pdf_returns_clear_422_error(signed_in):
    blank_pdf = _pdf_from_pages([["0.5 w", "30 700 200 -50 re S"]])  # vector box only, zero text
    with pytest.raises(ScannedPdfError, match="scanned image without selectable text"):
        parse_statement(blank_pdf, "scanned.pdf")
    r = client.post("/api/parse-statement", files={"file": ("scanned.pdf", blank_pdf, "application/pdf")})
    assert r.status_code == 422
    assert "scanned image without selectable text" in r.json()["detail"]


def test_pdf_without_recognizable_header_falls_back_to_data_rows():
    """Image/weird headers still parse when rows follow Date + Narration + Debit/Credit/Balance layout."""
    ops = [
        "BT /F1 8 Tf 30 700 Td (Posting) Tj ET",
        "BT /F1 8 Tf 100 700 Td (Narrative) Tj ET",
        "BT /F1 8 Tf 320 700 Td (Out) Tj ET",
        "BT /F1 8 Tf 390 700 Td (In) Tj ET",
        "BT /F1 8 Tf 460 700 Td (Net) Tj ET",
        "BT /F1 8 Tf 30 680 Td (04/12/2026) Tj ET",
        "BT /F1 8 Tf 100 680 Td (UPI/418293841/SWIGGY/OKICICI) Tj ET",
        "BT /F1 8 Tf 320 680 Td (450.00) Tj ET",
        "BT /F1 8 Tf 460 680 Td (12,550.00) Tj ET",
        "BT /F1 8 Tf 30 664 Td (05/12/2026) Tj ET",
        "BT /F1 8 Tf 100 664 Td (NEFT-CR-ACME TECH-SALARY) Tj ET",
        "BT /F1 8 Tf 390 664 Td (85,000.00) Tj ET",
        "BT /F1 8 Tf 460 664 Td (97,550.00) Tj ET",
    ]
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

    txns, warnings = parse_statement(bytes(out), "weird-header.pdf")
    assert warnings == [] and len(txns) == 2
    assert [(t["txn_type"], t["amount"], t["clean_merchant"]) for t in txns] == [
        ("DEBIT", 450.0, "Swiggy"),
        ("CREDIT", 85000.0, "Acme Tech"),
    ]


class _FakePdf:
    def __init__(self, pages):
        self.pages = pages

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


def test_cover_metadata_table0_date_banner_followed_by_transaction_table(monkeypatch):
    """Table 0 is ['', '', '', \"01 Oct '26\", '- 31 Oct'] followed by a separate transaction table."""
    import pdfplumber

    from app import parser as parser_mod

    class FakePage:
        def extract_text(self, **_kw):
            return "Slice Bank Savings Statement\n01 Oct '26 - 31 Oct\nDate Description Type Amount"

        def extract_words(self):
            return []

        def extract_tables(self, _settings=None):
            return [
                [["", "", "", "01 Oct '26", "- 31 Oct"], ["Account Holder", "Rishi", "", "", ""]],
                [
                    ["Date", "Description", "Type", "Amount"],
                    ["05 Oct '26", "UPI/418293841/SWIGGY/OKICICI", "Dr", "450.00"],
                    ["06 Oct '26", "NEFT-CR-ACME TECH-SALARY", "Cr", "85,000.00"],
                ],
            ]

    monkeypatch.setattr(pdfplumber, "open", lambda *_a, **_kw: _FakePdf([FakePage()]))
    txns, warnings = parser_mod.parse_statement(b"%PDF-1.4 fake", "slice bank savings statement - Oct 2026.pdf")
    assert warnings == [] and len(txns) == 2
    assert [(t["txn_date"], t["txn_type"], t["amount"], t["clean_merchant"]) for t in txns] == [
        (date(2026, 10, 5), "DEBIT", 450.0, "Swiggy"),
        (date(2026, 10, 6), "CREDIT", 85000.0, "Acme Tech"),
    ]


def test_unparseable_pdf_scrubs_pii_from_error(monkeypatch):
    import pdfplumber

    from app import parser as parser_mod

    class FakePage:
        def extract_text(self, **_kw):
            return "Rishi Pradeep\nCustomer ID 380009040478\nuser@example.com\n9876543210"

        def extract_words(self):
            return []

        def extract_tables(self, _settings=None):
            return [[
                ["Rishi Pradee", "p", "", ""],
                ["Customer ID", "380009040478", "9876543210", "user@example.com"],
            ]]

    monkeypatch.setattr(pdfplumber, "open", lambda *_a, **_kw: _FakePdf([FakePage()]))
    with pytest.raises(UnprocessableStatementError, match="does not appear to be a bank or card statement") as exc:
        parser_mod.parse_statement(b"%PDF-1.4 fake", "unknown.pdf")
    msg = str(exc.value)
    for pii in ("Rishi", "380009040478", "9876543210", "user@example.com"):
        assert pii not in msg


def test_tier2_headerless_multiline_cards_yearless_and_whole_inr(monkeypatch):
    """Tier 2 parses headerless 2-3 line cards, 05 Oct '26 + yearless 07 Oct, whole ₹450 and -₹450.50 + balance."""
    import pdfplumber

    from app import parser as parser_mod

    text = (
        "Slice Savings Statement\n"
        "Statement Period: 01 Oct '26 - 31 Oct\n"
        "Customer ID 380009040478\n"
        "05 Oct '26   Swiggy Instamart\n"
        "UPI/418293841/SWIGGY/OKICICI\n"
        "-₹450.50   ₹24,549.50\n"
        "07 Oct   Paid to Metro Rail   ₹450   ₹24,099.50\n"
        "08 Oct   Cashback Refund Received   +₹50   ₹24,149.50"
    )

    class FakePage:
        def extract_text(self, **_kw):
            return text

        def extract_words(self):
            return []

        def extract_tables(self, _settings=None):
            return [[["", "", "", "01 Oct '26", "- 31 Oct"]]]

    monkeypatch.setattr(pdfplumber, "open", lambda *_a, **_kw: _FakePdf([FakePage()]))
    txns, warnings = parser_mod.parse_statement(b"%PDF-1.4 fake", "slice-cards.pdf")
    assert warnings == [] and len(txns) == 3
    assert [(t["txn_date"], t["txn_type"], t["amount"], t["balance"]) for t in txns] == [
        (date(2026, 10, 5), "DEBIT", 450.5, 24549.5),
        (date(2026, 10, 7), "DEBIT", 450.0, 24099.5),
        (date(2026, 10, 8), "CREDIT", 50.0, 24149.5),
    ]
    assert txns[0]["clean_merchant"] == "Swiggy"


def test_tier3_ollama_fallback_and_offline_skip(monkeypatch):
    """Tier 3 calls Ollama when Tiers 1 & 2 yield 0 rows and skips cleanly if Ollama is offline."""
    import httpx
    import pdfplumber

    from app import parser as parser_mod

    unusual_text = "Digital Wallet Ledger Summary\nItem Alpha purchased for four hundred fifty rupees on fifth oct."

    class FakePage:
        def extract_text(self, **_kw):
            return unusual_text

        def extract_words(self):
            return []

        def extract_tables(self, _settings=None):
            return []

    monkeypatch.setattr(pdfplumber, "open", lambda *_a, **_kw: _FakePdf([FakePage()]))
    monkeypatch.setenv("OLLAMA_MODEL", "qwen3:8b")

    # Case 1: Ollama returns valid structured JSON
    class FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "choices": [{
                    "message": {
                        "content": '[{"date": "2026-10-05", "raw_narration": "UPI/123/SWIGGY", "amount": 450.0, "type": "DEBIT"}]',
                    },
                }],
            }

    monkeypatch.setattr(httpx, "post", lambda *_a, **_kw: FakeResp())
    txns, _ = parser_mod.parse_statement(b"%PDF-1.4 fake", "llm.pdf")
    assert len(txns) == 1 and (txns[0]["clean_merchant"], txns[0]["amount"], txns[0]["txn_type"]) == ("Swiggy", 450.0, "DEBIT")

    # Case 2: Ollama is offline -> skips gracefully and raises clean Tier 4 UnprocessableStatementError
    def _offline(*_a, **_kw):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(httpx, "post", _offline)
    with pytest.raises(UnprocessableStatementError, match="does not appear to be a bank or card statement"):
        parser_mod.parse_statement(b"%PDF-1.4 fake", "llm.pdf")


def test_split_cell_fragmented_header_and_metadata(monkeypatch):
    """Mid-word split cells like ['Rishi Pradee', 'p'] and ['Transactio', 'n Date'] still parse cleanly."""
    import pdfplumber

    from app import parser as parser_mod

    class FakePage:
        def extract_text(self, **_kw):
            return "Rishi Pradeep\nTransaction Date Description Withdrawal Deposit"

        def extract_words(self):
            return []

        def extract_tables(self, _settings=None):
            return [[
                ["", "", "", "01 Oct '26", "- 31 Oct", ""],
                ["Rishi Pradee", "p", "", "", "", ""],
                ["Transactio", "n Date", "Descriptio", "n", "Withdrawa", "l", "Deposit"],
                ["05 Oct", "'26", "UPI/418293841/SWIGGY", "/OKICICI", "450", ".00", ""],
                ["06 Oct", "'26", "NEFT-CR-ACME TECH", "-SALARY", "", "", "85,000.00"],
            ]]

    monkeypatch.setattr(pdfplumber, "open", lambda *_a, **_kw: _FakePdf([FakePage()]))
    txns, warnings = parser_mod.parse_statement(b"%PDF-1.4 fake", "split.pdf")
    assert warnings == [] and len(txns) == 2
    assert [(t["txn_date"], t["txn_type"], t["amount"], t["clean_merchant"]) for t in txns] == [
        (date(2026, 10, 5), "DEBIT", 450.0, "Swiggy"),
        (date(2026, 10, 6), "CREDIT", 85000.0, "Acme Tech"),
    ]


def test_layout_text_line_parser_for_borderless_neobank_pdf(monkeypatch):
    """When extract_tables and extract_words fail to match a header, layout=True line parser handles DD MMM 'YY rows."""
    import pdfplumber

    from app import parser as parser_mod

    layout_text = (
        "Slice Savings Account Statement\n"
        "01 Oct '26 - 31 Oct\n"
        "Customer ID 380009040478\n"
        "05 Oct '26   Paid to Swiggy Instamart        -₹450.00    ₹24,550.00\n"
        "             UPI/418293841/SWIGGY/OKICICI\n"
        "06 Oct '26   NEFT-CR-ACME TECH-SALARY        +₹85,000.00 ₹1,09,550.00"
    )

    class FakePage:
        def extract_text(self, **_kw):
            return layout_text

        def extract_words(self):
            return []

        def extract_tables(self, _settings=None):
            return [[["", "", "", "01 Oct '26", "- 31 Oct"], ["Rishi Pradee", "p", "", "", ""]]]

    monkeypatch.setattr(pdfplumber, "open", lambda *_a, **_kw: _FakePdf([FakePage()]))
    txns, warnings = parser_mod.parse_statement(b"%PDF-1.4 fake", "slice-cards.pdf")
    assert warnings == [] and len(txns) == 2
    assert [(t["txn_date"], t["txn_type"], t["amount"], t["clean_merchant"], t["balance"]) for t in txns] == [
        (date(2026, 10, 5), "DEBIT", 450.0, "Swiggy", 24550.0),
        (date(2026, 10, 6), "CREDIT", 85000.0, "Acme Tech", 109550.0),
    ]
    assert "UPI/418293841/SWIGGY/OKICICI" in txns[0]["raw_narration"]


def test_empty_month_statement_returns_422_on_parse_and_upload(monkeypatch, signed_in):
    """Valid empty-month statements (explicit phrase or Opening+Closing balance with 0 rows) return 422."""
    import pdfplumber

    for body_text in (
        "Slice Savings Statement\n01 Oct '26 - 31 Oct\nCustomer ID 380009040478\nNo transactions found for this period.",
        "HDFC Bank Account Statement\nOpening Balance: Rs. 0.00\nClosing Balance: Rs. 0.00\nPeriod: Oct 2026",
    ):

        class FakeEmptyStmtPage:
            def __init__(self, text):
                self._text = text

            def extract_text(self, **_kw):
                return self._text

            def extract_words(self):
                return []

            def extract_tables(self, _settings=None):
                return [[["", "", "", "01 Oct '26", "- 31 Oct"]]]

        monkeypatch.setattr(pdfplumber, "open", lambda *_a, t=body_text, **_kw: _FakePdf([FakeEmptyStmtPage(t)]))
        with pytest.raises(UnprocessableStatementError, match="contains 0 transactions") as exc:
            parse_statement(b"%PDF-1.4 fake", "empty-month.pdf")
        assert "380009040478" not in str(exc.value)

        r1 = client.post("/api/parse-statement", files={"file": ("empty-month.pdf", b"%PDF-1.4 fake", "application/pdf")})
        assert r1.status_code == 422
        assert "0 transactions for the selected period" in r1.json()["detail"]

        r2 = client.post(
            "/api/statements/upload",
            files={"file": ("empty-month.pdf", b"%PDF-1.4 fake", "application/pdf")},
        )
        assert r2.status_code == 422
        assert "0 transactions for the selected period" in r2.json()["detail"]


def test_non_bank_pdf_returns_422(monkeypatch, signed_in):
    """Non-statement documents (resume, ticket, general PDF) return a clear 422 classification."""
    import pdfplumber

    class FakeResumePage:
        def extract_text(self, **_kw):
            return "Curriculum Vitae\nSenior Software Engineer\nPython TypeScript FastAPI\nEducation B.Tech"

        def extract_words(self):
            return []

        def extract_tables(self, _settings=None):
            return []

    monkeypatch.setattr(pdfplumber, "open", lambda *_a, **_kw: _FakePdf([FakeResumePage()]))
    with pytest.raises(UnprocessableStatementError, match="does not appear to be a bank or card statement"):
        parse_statement(b"%PDF-1.4 fake", "resume.pdf")

    r = client.post("/api/parse-statement", files={"file": ("resume.pdf", b"%PDF-1.4 fake", "application/pdf")})
    assert r.status_code == 422
    assert "does not appear to be a bank or card statement" in r.json()["detail"]


def test_unrecognized_statement_layout_returns_422(monkeypatch, signed_in):
    """Bank statement context with 0 extractable transactions returns actionable 422 guidance without PII."""
    import pdfplumber

    class FakeUnparsedBankPage:
        def extract_text(self, **_kw):
            return (
                "Kotak Mahindra Bank Account Statement\n"
                "Customer Name: Rishi Pradeep\n"
                "IFSC: KKBK0000123\n"
                "Summary Only - Contact Branch for Detailed Ledger"
            )

        def extract_words(self):
            return []

        def extract_tables(self, _settings=None):
            return [[["Kotak Mahindra Bank", "Account Statement"]]]

    monkeypatch.setattr(pdfplumber, "open", lambda *_a, **_kw: _FakePdf([FakeUnparsedBankPage()]))
    with pytest.raises(UnprocessableStatementError, match="recognized this as a statement") as exc:
        parse_statement(b"%PDF-1.4 fake", "kotak.pdf")
    msg = str(exc.value)
    assert "Rishi" not in msg and "KKBK0000123" not in msg

    r = client.post("/api/parse-statement", files={"file": ("kotak.pdf", b"%PDF-1.4 fake", "application/pdf")})
    assert r.status_code == 422
    assert "recognized this as a statement" in r.json()["detail"]
