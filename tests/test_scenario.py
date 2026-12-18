"""Tests for the moderation scenario: policy logic, replay helpers, and an end-to-end run."""

import os
import pathlib
import random
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scenarios"))

import listing_moderation as lm  # noqa: E402
from tests import support  # noqa: E402


def answers(p_prohibited, spam):
    """Minimal answer fixture — the policy readers only touch these two questions."""
    return {"prohibited": {"noul": p_prohibited}, "spam": {"score": spam}}


def run_scenario(args, env_extra=None):
    env = os.environ.copy()
    env["TOKEN_PLAN_API_KEY"] = "test-key"
    env.pop("DASHSCOPE_API_KEY", None)
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, str(ROOT / "scenarios" / "listing_moderation.py"), *args],
        input="", capture_output=True, text=True, env=env,
    )


class PolicyTests(unittest.TestCase):
    def test_rule_mapping(self):
        cases = [
            (0.99, 0.5, 1, "HIDE"),
            (0.60, 0.5, 2, "HUMAN_REVIEW"),
            (0.10, 2.50, 3, "HUMAN_REVIEW"),
            (0.10, 0.50, 4, "AUTO_APPROVE"),
            (0.10, 1.50, None, "HUMAN_REVIEW"),   # grey band -> default
        ]
        for p, spam, fired, action in cases:
            with self.subTest(p=p, spam=spam):
                idx, action_got, why = lm.verdict(lm.evaluate(answers(p, spam))[1])
                rows, fired_got = lm.evaluate(answers(p, spam))
                self.assertEqual(fired_got, fired)
                self.assertEqual(action_got, action)

    def test_boundaries(self):
        # Thresholds are inclusive on >=, exclusive on <.
        self.assertEqual(lm.evaluate(answers(0.90, 0.5))[1], 1)   # >= 0.90 matches at 0.90
        self.assertEqual(lm.evaluate(answers(0.49, 2.00))[1], 3)  # >= 2.00 matches at 2.00
        self.assertEqual(lm.evaluate(answers(0.49, 1.00))[1], None)  # 1.00 is not < 1.00
        self.assertEqual(lm.evaluate(answers(0.90, 0.5))[1], 1)

    def test_default_action_is_human_review(self):
        rows, fired = lm.evaluate(answers(0.10, 1.50))
        _, action, why = lm.verdict(fired)
        self.assertEqual(action, "HUMAN_REVIEW")
        self.assertIn("between 1.00 and 2.00", why)

    def test_margin_notes(self):
        a = answers(0.997, 2.379)
        self.assertIn("clears the 0.90 bar by", lm.margin_note(1, a))
        self.assertIn("under the 1.00 ceiling", lm.margin_note(4, answers(0.10, 0.06)))
        self.assertIn("grey band", lm.margin_note(None, answers(0.10, 1.50)))


class ReplayTests(unittest.TestCase):
    BASE = {
        "listing_id": "L-1",
        "description": "d",
        "price_usd": 100,
        "seller": {"name": "s", "account_age_days": 100, "listings_this_week": 10},
    }

    def test_vary_keeps_identity_and_signal(self):
        rng = random.Random(1)
        v = lm.vary(dict(self.BASE), rng)
        self.assertEqual(v["listing_id"], "L-1")
        self.assertEqual(v["description"], "d")          # the signal is untouched
        self.assertTrue(70 <= v["price_usd"] <= 130)
        self.assertTrue(50 <= v["seller"]["account_age_days"] <= 160)
        self.assertTrue(5 <= v["seller"]["listings_this_week"] <= 16)

    def test_no_repeat_pick(self):
        pool = [{"listing_id": "L-A"}, {"listing_id": "L-B"}]
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(lm, "STATE_FILE", pathlib.Path(tmp) / "state.json"):
                lm.save_last("L-A")
                args = SimpleNamespace(id=None, seed=None, plain=True)
                picks = [lm.pick_listing(pool, args)["listing_id"] for _ in range(10)]
        repeats = [b for a, b in zip(picks, picks[1:]) if a == b]
        self.assertEqual(repeats, [])          # never the same listing twice in a row
        self.assertLessEqual(set(picks), {"L-A", "L-B"})

    def test_id_pick_is_exact_and_skips_state(self):
        pool = [dict(self.BASE, listing_id="L-A"), dict(self.BASE, listing_id="L-B")]
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(lm, "STATE_FILE", pathlib.Path(tmp) / "state.json"):
                picked = lm.pick_listing(pool, SimpleNamespace(id="L-B", seed=None, plain=True))
        self.assertIs(picked, pool[1])      # the exact object, no variation

    def test_pool_file_is_valid(self):
        pool = lm.load("listings.json")
        self.assertGreaterEqual(len(pool), 8)
        ids = [item["listing_id"] for item in pool]
        self.assertEqual(len(ids), len(set(ids)))


class EndToEndTests(unittest.TestCase):
    def run_with_mock(self, args, server):
        return run_scenario(args, env_extra={"DECISION_ENDPOINT": server.url})

    def test_quiet_run_against_mock(self):
        with support.MockDecisionServer(support.SCENARIO_RESPONSE) as server:
            result = self.run_with_mock(["--id", "L-66004", "--plain", "-q"], server)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.strip(),
            "L-66004 -> AUTO_APPROVE  (P(prohibited)=0.002, spam=0.13)",
        )
        sent = server.requests[0]
        self.assertEqual(sent["auth"], "Bearer test-key")   # never the real key
        self.assertEqual(set(sent["body"]["questions"]),
                         {"category", "prohibited", "spam", "human_review"})
        self.assertEqual(sent["body"]["state"]["listing_id"], "L-66004")

    def test_full_run_explains_results(self):
        with support.MockDecisionServer(support.SCENARIO_RESPONSE) as server:
            result = self.run_with_mock(["--id", "L-66004", "--plain"], server)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("-> the model itself does not want a human look (2%)", result.stdout)
        self.assertIn("policy (first match wins)", result.stdout)
        self.assertIn("verdict  AUTO_APPROVE (rule 4)", result.stdout)
        self.assertIn("under the 1.00 ceiling", result.stdout)

    def test_unknown_id_errors(self):
        with support.MockDecisionServer(support.SCENARIO_RESPONSE) as server:
            result = self.run_with_mock(["--id", "L-999", "-q"], server)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unknown --id", result.stderr)


if __name__ == "__main__":
    unittest.main()
