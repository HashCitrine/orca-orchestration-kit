"""Regressions reproduced during the independent review."""

import json
import time
import tempfile
import unittest
from pathlib import Path

import usage


class UsageReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.profile = {"agent": "agy", "quota_groups": ["Gemini Models"]}
        self.now = time.time()

    def payload(self, used, account="private sample 01000001111"):
        bucket = {
            "group": "Gemini Models",
            "windowMinutes": 300,
            "usedPercent": used,
            "resetsAt": (self.now + 1000) * 1000,
        }
        return {
            "ok": True,
            "result": {
                "antigravity": {"activeAccountId": account},
                "rateLimits": {
                    "antigravity": {"status": "ok", "updatedAt": self.now * 1000, "buckets": [bucket]}
                },
            },
        }

    def test_old_success_or_failure_cannot_override_newer_account(self):
        for failure in (True, False):

            def slow():
                usage.refresh(self.state, {}, "agy", lambda: self.payload(98, "new"))
                if failure:
                    raise ValueError("older request failed")
                return self.payload(5, "old")

            result = usage.refresh(self.state, {}, "agy", slow)
            self.assertEqual(usage.status(self.state, self.profile, {})["state"], "protected")
            self.assertEqual(result["reason_code"], "superseded")

    def test_manual_and_automatic_agree_on_most_conservative_limit(self):
        for a, b in ((2, 80), (80, 2)):
            usage.observe(
                self.state,
                "agy",
                "a",
                "Gemini Models",
                a,
                300,
                self.now + 300,
                source="orca",
                now=self.now - 50,
            )
            usage.observe(self.state, "agy", "a", "Gemini Models", b, 300, self.now + 300, now=self.now)
            self.assertEqual(usage.status(self.state, self.profile, {})["state"], "protected")

    def test_account_label_never_exposes_source_identifier(self):
        first = usage.refresh(self.state, {}, "agy", lambda: self.payload(10))
        self.assertNotIn("private sample", json.dumps(first))
        self.assertNotIn("01000001111", (self.state / "usage.json").read_text())
        second = usage.refresh(self.state, {}, "agy", lambda: self.payload(10, "other"))
        self.assertNotEqual(first["account"], second["account"])

    def test_corrupt_record_cannot_erase_other_protected_windows(self):
        usage.observe(self.state, "agy", "a", "Gemini Models", 3, 300, self.now + 300)
        data = usage.load(self.state)
        data["records"] += [None, {"agent": "agy", "account": "a", "group": "Gemini Models"}]
        usage.save(self.state, data)
        self.assertEqual(usage.status(self.state, self.profile, {})["state"], "protected")
