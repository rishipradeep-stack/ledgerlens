"""Locust stress test simulating concurrent LedgerLens user traffic.

Usage:
  locust -f loadtest/locustfile.py --headless -u 500 -r 50 -t 1m --host http://localhost:8000

Environment variables:
  LOCUST_TEST_TOKEN   Optional pre-minted Supabase JWT (`python api/scripts/dev_token.py`).
  SUPABASE_URL        Local/staging Supabase URL (default http://127.0.0.1:44321) when minting a token on start.
  SUPABASE_ANON_KEY   Public Supabase anon key used only if LOCUST_TEST_TOKEN is unset.
"""

import os
import random
import uuid

from locust import HttpUser, between, task

SAMPLE_CSV = (
    b"Date,Narration,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
    b"01/03/26,UPI/418293841/SWIGGY/OKICICI,349.00,,14651.00\n"
    b"02/03/26,NEFT-CR-HDFC0000123-ACME TECH PVT LTD-SALARY,,85000.00,99651.00\n"
    b"03/03/26,ACH-DR-NETFLIX-1234567,649.00,,99002.00\n"
)

NARRATIONS = [
    {"raw_narration": "UPI/418293841/SWIGGY/OKICICI", "txn_type": "DEBIT"},
    {"raw_narration": "POS 4312XXXXXXXX1234 AMAZON PAY", "txn_type": "DEBIT"},
    {"raw_narration": "ACH-DR-NETFLIX-1234567", "txn_type": "DEBIT"},
    {"raw_narration": "NEFT-CR-HDFC0000123-ACME TECH PVT LTD-SALARY", "txn_type": "CREDIT"},
]


class LedgerLensUser(HttpUser):
    wait_time = between(0.5, 2.0)

    def on_start(self) -> None:
        token = os.getenv("LOCUST_TEST_TOKEN", "").strip()
        if not token:
            sb_url = os.getenv("SUPABASE_URL", "http://127.0.0.1:44321").rstrip("/")
            anon = os.getenv("SUPABASE_ANON_KEY", "").strip()
            if sb_url and anon:
                creds = {"email": f"load-{uuid.uuid4().hex[:10]}@ledgerlens.test", "password": "load-test-password"}
                res = self.client.post(
                    f"{sb_url}/auth/v1/signup",
                    headers={"apikey": anon},
                    json=creds,
                    name="supabase:/auth/v1/signup",
                )
                if res.ok:
                    token = res.json().get("access_token", "")
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}

    @task(4)
    def health(self) -> None:
        self.client.get("/health", name="/health")

    @task(4)
    def list_transactions(self) -> None:
        if not self.headers:
            return
        params = random.choice([
            {"limit": 50, "offset": 0},
            {"limit": 25, "txn_type": "DEBIT"},
            {"limit": 25, "search": "swiggy"},
        ])
        with self.client.get("/api/transactions", headers=self.headers, params=params, name="/api/transactions", catch_response=True) as r:
            if r.status_code in (200, 429):
                r.success()

    @task(2)
    def ml_predict(self) -> None:
        if not self.headers:
            return
        with self.client.post(
            "/api/ml/predict",
            headers=self.headers,
            json={"transactions": NARRATIONS},
            name="/api/ml/predict",
            catch_response=True,
        ) as r:
            if r.status_code in (200, 429):
                r.success()

    @task(1)
    def parse_statement(self) -> None:
        if not self.headers:
            return
        with self.client.post(
            "/api/parse-statement",
            headers=self.headers,
            files={"file": ("sample.csv", SAMPLE_CSV, "text/csv")},
            name="/api/parse-statement",
            catch_response=True,
        ) as r:
            if r.status_code in (200, 429):
                r.success()
