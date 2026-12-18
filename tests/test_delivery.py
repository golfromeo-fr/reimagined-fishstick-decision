"""Tests for scenarios/delivery_claim.py: policy logic, asset refs, and an e2e mock run."""

import os
import pathlib
import random
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scenarios"))

import delivery_claim as dc  # noqa: E402
from tests import support  # noqa: E402
from tests.test_decision import PNG_1X1  # noqa: E402


def answers(score, signed, choice):
    return {
        "payout_risk": {"score": score},
        "signed": {"noul": signed},
        "order_status": {"choice": choice},
    }


def run_claim(args, env_extra=None):
    env = os.environ.copy()
    env["TOKEN_PLAN_API_KEY"] = "test-key"
    env.pop("DASHSCOPE_API_KEY", None)
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, str(ROOT / "scenarios" / "delivery_claim.py"), *args],
        input="", capture_output=True, text=True, env=env,
    )


class PolicyTests(unittest.TestCase):
    def test_rule_mapping(self):
        cases = [
            (2.6, 0.5, "completed", 1, "REJECT"),
            (1.6, 0.5, "completed", 2, "REVIEW"),
            (0.2, 0.97, "completed", 3, "RELEASE"),
            (0.2, 0.5, "completed", None, "REVIEW"),
            (0.8, 0.97, "completed", None, "REVIEW"),   # 0.50-1.50 spot-check band -> default
        ]
        for score, signed, choice, fired, action in cases:
            with self.subTest(score=score, signed=signed, choice=choice):
                got_action, got_fired, _ = dc.decide(answers(score, signed, choice))
                self.assertEqual((got_fired, got_action), (fired, action))

    def test_margins(self):
        self.assertIn("clears the 2.50 bar", dc.margin_note(1, answers(2.8, 0.5, "completed")))
        self.assertIn("tightest condition", dc.margin_note(3, answers(0.2, 0.97, "completed")))
        self.assertIn("spot-check band", dc.margin_note(None, answers(0.9, 0.97, "completed")))
        self.assertIn("below the 0.90 bar", dc.margin_note(None, answers(0.2, 0.5, "completed")))

    def test_questions_reference_assets(self):
        # Every asset must be referenced by an exact full-string match somewhere,
        # otherwise the whole request fails with ASSET_UNREFERENCED.
        asset_ids = {"order_page", "tracking_page"}
        referenced = set()

        def walk(node):
            if isinstance(node, dict):
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)
            elif isinstance(node, str) and node in asset_ids:
                referenced.add(node)

        for question in dc.QUESTIONS.values():
            walk(question.get("instructions"))
        self.assertEqual(referenced, asset_ids)


class EndToEndTests(unittest.TestCase):
    def test_quiet_release(self):
        with support.MockDecisionServer(support.CLAIM_RESPONSE) as server:
            result = run_claim(["-q", "--seed", "1"], {"DECISION_ENDPOINT": server.url})
        self.assertEqual(result.returncode, 0, result.stderr)
        ticket = dc.fresh_ticket(random.Random(1))["ticket_id"]
        expected = f"{ticket} -> RELEASE  (payout_risk=0.20, signed=0.97)"
        self.assertEqual(result.stdout.strip(), expected)
        body = server.requests[0]["body"]
        self.assertEqual(set(body["assets"]), {"order_page", "tracking_page"})
        self.assertTrue(body["assets"]["order_page"]["url"].startswith("https://"))

    def test_local_images_become_data_urls(self):
        with tempfile.TemporaryDirectory() as tmp:
            png = pathlib.Path(tmp) / "order.png"
            png.write_bytes(PNG_1X1)
            with support.MockDecisionServer(support.CLAIM_RESPONSE) as server:
                result = run_claim(
                    ["-q", "--seed", "1", "--order-image", str(png)],
                    {"DECISION_ENDPOINT": server.url},
                )
        self.assertEqual(result.returncode, 0, result.stderr)
        body = server.requests[0]["body"]
        self.assertTrue(body["assets"]["order_page"]["url"].startswith("data:image/png;base64,"))
        self.assertTrue(body["assets"]["tracking_page"]["url"].startswith("https://"))

    def test_full_run_shows_bindings(self):
        with support.MockDecisionServer(support.CLAIM_RESPONSE) as server:
            result = run_claim(["--seed", "1"], {"DECISION_ENDPOINT": server.url})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("bindings: order_status -> order_page", result.stdout)
        self.assertIn("RELEASE (rule 3)", result.stdout)
        self.assertIn("tightest condition", result.stdout)


if __name__ == "__main__":
    unittest.main()
