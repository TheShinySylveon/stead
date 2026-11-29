"""Tests for cumulative spend cap and provider-side quota enforcement (#53)."""

from __future__ import annotations

import io
import tempfile
import unittest
import unittest.mock
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

from ctx import autonomy, models, spend


class TestSpendCapAndQuota(unittest.TestCase):
    def test_record_and_enforce_daily_and_monthly_caps(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            autonomy.set_defaults(root, max_spend_per_day_usd=1.0, max_spend_per_month_usd=5.0)
            now = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
            spend.record_spend(root, provider="openrouter", model="m1",
                               prompt_tokens=1000, completion_tokens=500,
                               cost_usd=0.60, provider_reported=True, now=now)
            summary = spend.check_spend_caps(root, now=now)
            self.assertAlmostEqual(summary["day_usd"], 0.60, places=4)
            self.assertEqual(summary["provider_reported_entries"], 1)

            spend.record_spend(root, provider="openrouter", model="m1",
                               prompt_tokens=1000, completion_tokens=500,
                               cost_usd=0.45, provider_reported=True, now=now)
            with self.assertRaises(spend.SpendCapError) as ctx_err:
                spend.check_spend_caps(root, now=now)
            self.assertIn("daily spend cap reached", str(ctx_err.exception))

            # Next day still counts toward monthly cap.
            next_day = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
            autonomy.set_defaults(root, max_spend_per_day_usd=0.0, max_spend_per_month_usd=1.0)
            with self.assertRaises(spend.SpendCapError) as ctx_err2:
                spend.check_spend_caps(root, now=next_day)
            self.assertIn("monthly spend cap reached", str(ctx_err2.exception))

    def test_provider_reported_cost_captured_in_usage(self):
        usage: dict = {}
        data = {
            "usage": {
                "prompt_tokens": 200,
                "completion_tokens": 100,
                "cost": 0.0042,
            }
        }
        models._add_usage(usage, data, "prompt", "reply")
        self.assertEqual(usage["prompt_tokens"], 200)
        self.assertEqual(usage["completion_tokens"], 100)
        self.assertAlmostEqual(usage["provider_cost_usd"], 0.0042, places=6)

    def test_http_429_and_402_raise_quota_exceeded_error(self):
        hdrs = {"Retry-After": "30", "x-ratelimit-reset-requests": "60s"}
        err = urllib.error.HTTPError(
            url="https://api.example.com/v1/chat/completions",
            code=429,
            msg="Too Many Requests",
            hdrs=hdrs,
            fp=io.BytesIO(b'{"error":{"code":"insufficient_quota","message":"quota exceeded"}}'),
        )
        with unittest.mock.patch.object(models._OPENER, "open", side_effect=err):
            with self.assertRaises(models.QuotaExceededError) as caught:
                models._post("https://api.example.com/v1/chat/completions", {}, {}, "", 5)
        self.assertEqual(caught.exception.status_code, 429)
        self.assertEqual(caught.exception.retry_after, "30")
        self.assertIn("retry-after=30", str(caught.exception))

    def test_compute_cost_usd_supports_mtok_keys(self):
        usd = spend.compute_cost_usd(
            1_000_000, 500_000,
            settings={"input_price_per_mtok": 3.0, "output_price_per_mtok": 15.0},
        )
        self.assertAlmostEqual(usd, 10.5, places=4)


if __name__ == "__main__":
    unittest.main()
