"""Unit and subprocess tests for decision.py — all offline, no Credits spent."""

import base64
import contextlib
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import decision  # noqa: E402
from tests import support  # noqa: E402

# 1x1 PNG used as a minimal valid image for the data-URL path.
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg=="
)


def run_cli(args, env_extra=None, stdin_text=None):
    env = os.environ.copy()
    env["TOKEN_PLAN_API_KEY"] = "test-key"   # env var wins over the real .env
    env.pop("DASHSCOPE_API_KEY", None)
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, str(ROOT / "decision.py"), *args],
        input=stdin_text, capture_output=True, text=True, env=env,
    )


class ValidateTests(unittest.TestCase):
    def test_demo_body_is_valid(self):
        self.assertEqual(decision.validate(decision.DEMO), [])

    def test_missing_state(self):
        body = {"model": "decision-model", "questions": {"a": {"type": "noul"}}}
        self.assertIn("state is required", decision.validate(body))

    def test_state_rejects_null_and_bad_types(self):
        for bad in (None, 42, 3.14):
            body = {"model": "decision-model", "state": bad, "questions": {"a": {"type": "noul"}}}
            problems = decision.validate(body)
            self.assertTrue(
                any("state must be a string, object, or array" in p for p in problems),
                f"state={bad!r}",
            )

    def test_questions_must_be_nonempty_map(self):
        for questions in ([1], {}):
            body = {"model": "decision-model", "state": "s", "questions": questions}
            problems = decision.validate(body)
            self.assertTrue(
                any("questions must be a nonempty object" in p for p in problems),
                f"questions={questions!r}",
            )

    def test_at_most_16_questions(self):
        questions = {f"q{i}": {"type": "noul"} for i in range(17)}
        body = {"model": "m", "state": "s", "questions": questions}
        self.assertTrue(any("at most 16" in p for p in decision.validate(body)))

    def test_choice_criteria_bounds(self):
        # choice: a criteria map of 1-255 options.
        for count, should_pass in ((0, False), (1, True), (255, True), (256, False)):
            body = {"model": "m", "state": "s", "questions": {
                "c": {"type": "choice", "criteria": {f"o{i}": "x" for i in range(count)}}}}
            problems = decision.validate(body)
            has_problem = any("choice needs a criteria map" in p for p in problems)
            self.assertEqual(has_problem, not should_pass, f"count={count}")

    def test_score_criteria_bounds(self):
        # score: a criteria array of 2-255 levels, low to high.
        for count, should_pass in ((1, False), (2, True), (255, True), (256, False)):
            body = {"model": "m", "state": "s", "questions": {
                "s": {"type": "score", "criteria": [f"level {i}" for i in range(count)]}}}
            problems = decision.validate(body)
            has_problem = any("score needs a criteria array" in p for p in problems)
            self.assertEqual(has_problem, not should_pass, f"count={count}")

    def test_unknown_question_type(self):
        body = {"model": "m", "state": "s", "questions": {"x": {"type": "yesno"}}}
        self.assertTrue(any("type must be choice, noul or score" in p for p in decision.validate(body)))

    def test_media_containers(self):
        cases = [
            ({"image": "url", "images": []}, "mutually exclusive"),
            ({"image": "url"}, "image must be an object"),
            ({"images": []}, "images must be a nonempty array"),
            ({"assets": [1]}, "assets must be an object"),
        ]
        for extra, expected in cases:
            body = {"model": "m", "state": "s", "questions": {"a": {"type": "noul"}}, **extra}
            problems = decision.validate(body)
            self.assertTrue(any(expected in p for p in problems), f"expected: {expected}")

    def test_choice_other_warning(self):
        body = {"model": "m", "state": "s", "questions": {
            "c": {"type": "choice", "criteria": {"a": "x"}}}}
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            problems = decision.validate(body)
        self.assertEqual(problems, [])          # a warning, not a validation failure
        self.assertIn("no 'other' fallback", stderr.getvalue())


class SmallHelpersTests(unittest.TestCase):
    def test_num_precision(self):
        self.assertEqual(decision.num(0.99999), "0.99999")
        self.assertEqual(decision.num(125), "125")
        self.assertEqual(decision.num("x"), "x")

    def test_estimate_cost(self):
        self.assertEqual(decision.estimate_cost(793), "$0.000033")
        self.assertEqual(decision.estimate_cost(1_000_000), "$0.042000")
        self.assertIsNone(decision.estimate_cost(None))

    def test_format_error_json(self):
        text = decision.format_error(400, json.dumps(support.ERROR_RESPONSE))
        self.assertIn("ASSET_UNREFERENCED", text)
        self.assertIn("request_id", text)

    def test_format_error_non_json(self):
        self.assertIn("HTTP 400", decision.format_error(400, "not json"))

    def test_load_env_file_env_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / ".env"
            path.write_text("A_KEY=from-file\nB_KEY=two\n", encoding="utf-8")
            os.environ["A_KEY"] = "from-env"
            try:
                decision.load_env_file(str(path))
                self.assertEqual(os.environ["A_KEY"], "from-env")
                self.assertEqual(os.environ["B_KEY"], "two")
            finally:
                os.environ.pop("A_KEY", None)
                os.environ.pop("B_KEY", None)

    def test_image_from_file_png(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "px.png"
            path.write_bytes(PNG_1X1)
            result = decision.image_from_file(str(path))
            self.assertTrue(result["url"].startswith("data:image/png;base64,"))

    def test_image_from_file_rejects_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "note.txt"
            path.write_text("hello", encoding="utf-8")
            with self.assertRaises(SystemExit):
                decision.image_from_file(str(path))

    def test_stdin_tty_guard(self):
        fake = SimpleNamespace(isatty=lambda: True)
        with mock.patch("sys.stdin", fake):
            with self.assertRaises(SystemExit):
                decision.load_json_arg("-")


class CliTests(unittest.TestCase):
    def test_dry_run_sends_nothing(self):
        result = run_cli(["--demo", "--dry-run"],
                         env_extra={"DECISION_ENDPOINT": "http://127.0.0.1:9/unreachable"})
        self.assertEqual(result.returncode, 0)
        self.assertTrue(result.stdout.startswith("POST "))

    def test_happy_path_and_auth_header(self):
        with support.MockDecisionServer(support.TICKET_RESPONSE) as server:
            result = run_cli(["--demo", "--json"], env_extra={"DECISION_ENDPOINT": server.url})
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["answers"]["department"]["choice"], "billing")
        sent = server.requests[0]
        self.assertEqual(sent["auth"], "Bearer test-key")   # never the real key
        self.assertEqual(sent["body"]["model"], "decision-model")

    def test_render_output_format(self):
        with support.MockDecisionServer(support.TICKET_RESPONSE) as server:
            result = run_cli(["--demo"], env_extra={"DECISION_ENDPOINT": server.url})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("department [choice]", result.stdout)
        self.assertIn("P(yes)", result.stdout)
        self.assertIn("input_tokens=", result.stdout)
        self.assertIn("est_cost=$0.000005", result.stdout)   # 125 tokens at $0.042/1M

    def test_http_error_is_reported_cleanly(self):
        with support.MockDecisionServer(support.ERROR_RESPONSE, status=400) as server:
            result = run_cli(["--demo"], env_extra={"DECISION_ENDPOINT": server.url})
        self.assertEqual(result.returncode, 1)
        self.assertIn("ASSET_UNREFERENCED", result.stderr)
        self.assertIn("request_id", result.stderr)


if __name__ == "__main__":
    unittest.main()
