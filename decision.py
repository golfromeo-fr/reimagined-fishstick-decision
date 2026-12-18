#!/usr/bin/env python3
"""Call the Alibaba Cloud Model Studio decision model (System One protocol).

One request carries a business `state` plus up to 16 typed questions
(choice / noul / score). The model answers all of them in a single forward
pass and returns probabilities and confidence instead of generated text.

Token Plan endpoint (Personal / Team Edition, Singapore):
    https://token-plan.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1/systemone
API key: the sk-sp-... key from the Token Plan console, sent as
`Authorization: Bearer`. It is read from TOKEN_PLAN_API_KEY in the environment,
or from the .env file next to this script (real environment variables win).

Examples:
    export TOKEN_PLAN_API_KEY="sk-sp-..."

    # built-in ticket-routing example
    ./decision.py --demo

    # your own state and questions
    ./decision.py --state "Order not credited 24h after payment." \
        --questions questions.json

    # state from stdin, raw JSON response
    cat ticket.txt | ./decision.py --state - --questions questions.json --json

    # inspect the request body without sending it
    ./decision.py --demo --dry-run

Token Plan Personal Edition is licensed for interactive use inside coding and
agent tools; do not put this in an unattended batch loop or a service backend.
"""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import sys
import urllib.error
import urllib.request

DEFAULT_ENDPOINT = (
    "https://token-plan.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1/systemone"
)
DEFAULT_MODEL = "decision-model"
MAX_QUESTIONS = 16
IMAGE_MIME_TYPES = ("image/jpeg", "image/png", "image/webp")
# decision-model list price (pay-as-you-go model market): input only, no output billing.
PRICE_PER_1M_INPUT = 0.042

DEMO = {
    "model": DEFAULT_MODEL,
    "state": {
        "ticket_id": "T-1001",
        "content": "More than 24 hours after payment, the order has not been credited.",
    },
    "questions": {
        "department": {
            "type": "choice",
            "instructions": "Which team should handle this?",
            "criteria": {
                "billing": "Payment, refund, and billing issues",
                "technical": "Product failure and integration issues",
                "other": "Anything else",
            },
        },
        "escalate": {
            "type": "noul",
            "instructions": "Should on-call staff be notified immediately?",
        },
        "severity": {
            "type": "score",
            "instructions": "How severe is this issue?",
            "criteria": [
                "Minor issue, no impact on functionality",
                "Some functionality affected, but a workaround exists",
                "Core functionality unavailable, no workaround",
                "Severe business or security impact",
            ],
        },
    },
}


DEFAULT_ENV_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")


def load_env_file(path: str) -> None:
    """Fill in environment variables from a .env file; existing values win."""
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.readlines()
    except FileNotFoundError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.removeprefix("export ").partition("=")
        name, value = name.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if name and name not in os.environ:
            os.environ[name] = value


def read_stdin(what: str) -> str:
    if sys.stdin.isatty():
        raise SystemExit(f"error: {what} expects piped input on stdin; pipe data or use a file")
    return sys.stdin.read()


def load_json_arg(value: str):
    """Parse JSON from a file path, inline text, or stdin when value is '-'."""
    if value == "-":
        text = read_stdin("--request -")
    elif value.lstrip().startswith(("{", "[")):
        text = value
    elif os.path.exists(value):
        with open(value, encoding="utf-8") as handle:
            text = handle.read()
    else:
        raise SystemExit(f"error: no such file: {value}")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"error: invalid JSON in {value!r}: {exc}") from None


def read_state(args: argparse.Namespace):
    if args.state == "-":
        return read_stdin("--state -")
    if args.state_file:
        with open(args.state_file, encoding="utf-8") as handle:
            text = handle.read()
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text
    if args.state is not None:
        return args.state
    raise SystemExit("error: provide --state, --state-file, or --request")


def image_from_file(path: str) -> dict:
    mime, _ = mimetypes.guess_type(path)
    if mime not in IMAGE_MIME_TYPES:
        raise SystemExit(f"error: {path} must be a JPEG, PNG, or WebP image")
    with open(path, "rb") as handle:
        encoded = base64.b64encode(handle.read()).decode()
    return {"url": f"data:{mime};base64,{encoded}"}


def build_body(args: argparse.Namespace) -> dict:
    if args.demo:
        body = json.loads(json.dumps(DEMO))
    elif args.request:
        body = load_json_arg(args.request)
        if not isinstance(body, dict):
            raise SystemExit("error: --request must contain a JSON object")
    else:
        questions = load_json_arg(args.questions) if args.questions else None
        if questions is None:
            raise SystemExit("error: provide --questions, --request, or --demo")
        body = {"model": DEFAULT_MODEL, "state": read_state(args), "questions": questions}

    if args.model:
        body["model"] = args.model

    if args.image or args.image_file:
        if any(key in body for key in ("image", "images", "assets")):
            raise SystemExit("error: --image/--image-file conflicts with image fields in the body")
        body["image"] = image_from_file(args.image_file) if args.image_file else {"url": args.image}
    return body


def validate(body: dict) -> list[str]:
    """Check the request locally so a typo does not cost Credits."""
    problems: list[str] = []
    if not body.get("model"):
        problems.append("model is required (for example 'decision-model')")
    if "state" not in body:
        problems.append("state is required")
    elif body["state"] is None or not isinstance(body["state"], (str, dict, list)):
        problems.append("state must be a string, object, or array (not null)")

    media = [key for key in ("image", "images", "assets") if key in body]
    if len(media) > 1:
        problems.append(f"image, images and assets are mutually exclusive (got {', '.join(media)})")
    if "image" in body and not isinstance(body["image"], dict):
        problems.append("image must be an object")
    if "images" in body and (not isinstance(body["images"], list) or not body["images"]):
        problems.append("images must be a nonempty array")
    if "assets" in body and not isinstance(body["assets"], dict):
        problems.append("assets must be an object")

    questions = body.get("questions")
    if not isinstance(questions, dict) or not questions:
        problems.append("questions must be a nonempty object of {question_id: question}")
        return problems
    if len(questions) > MAX_QUESTIONS:
        problems.append(f"at most {MAX_QUESTIONS} questions per request (got {len(questions)})")

    for qid, question in questions.items():
        where = f"questions.{qid}"
        if not isinstance(question, dict):
            problems.append(f"{where} must be an object")
            continue
        qtype = question.get("type")
        criteria = question.get("criteria")
        if qtype == "choice":
            if not isinstance(criteria, dict) or not 1 <= len(criteria) <= 255:
                problems.append(f"{where}: choice needs a criteria map of 1-255 options")
            elif "other" not in criteria:
                print(f"warning: {where} has no 'other' fallback option", file=sys.stderr)
        elif qtype == "score":
            if not isinstance(criteria, list) or not 2 <= len(criteria) <= 255:
                problems.append(f"{where}: score needs a criteria array of 2-255 levels, low to high")
        elif qtype == "noul":
            if criteria is not None and not isinstance(criteria, dict):
                problems.append(
                    where + ': noul criteria must be an object, e.g. {"true": ..., "false": ...}'
                )
        else:
            problems.append(f"{where}: type must be choice, noul or score (got {qtype!r})")
    return problems


def format_error(status: int, payload: str) -> str:
    try:
        error = json.loads(payload)
    except json.JSONDecodeError:
        return f"HTTP {status}: {payload.strip() or '<empty body>'}"
    lines = [f"HTTP {status} {error.get('code', '')} {error.get('error_code', '')}".rstrip()]
    if error.get("message"):
        lines.append(f"  {error['message']}")
    if error.get("details"):
        lines.append(f"  details: {json.dumps(error['details'], ensure_ascii=False)}")
    if error.get("request_id"):
        lines.append(f"  request_id: {error['request_id']}")
    return "\n".join(lines)


def call(body: dict, endpoint: str, api_key: str, timeout: float) -> dict:
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        raise SystemExit(format_error(exc.code, exc.read().decode("utf-8", "replace"))) from None
    except urllib.error.URLError as exc:
        raise SystemExit(f"error: request failed: {exc.reason}") from None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        raise SystemExit("error: server returned a non-JSON response") from None


def num(value) -> str:
    return f"{value:.6g}" if isinstance(value, (int, float)) else str(value)


def estimate_cost(input_tokens) -> str | None:
    """USD string at the list price; None when input_tokens is missing."""
    if isinstance(input_tokens, (int, float)):
        return f"${input_tokens * PRICE_PER_1M_INPUT / 1_000_000:.6f}"
    return None


def format_probabilities(probabilities: dict, labels: dict | None = None) -> str:
    parts = []
    for key, probability in probabilities.items():
        label = f"{key}" if labels is None else f"{key} {labels.get(str(key), '')}".rstrip()
        parts.append(f"{label}: {num(probability)}")
    return "    " + " | ".join(parts)


def render(result: dict) -> str:
    lines = []
    for qid, answer in result.get("answers", {}).items():
        qtype = answer.get("type")
        probabilities = answer.get("probabilities") or {}
        if qtype == "choice":
            lines.append(
                f"{qid} [choice] -> {answer.get('choice')} "
                f"(confidence {num(answer.get('confidence'))})"
            )
            lines.append(format_probabilities(probabilities))
        elif qtype == "noul":
            lines.append(f"{qid} [noul]   -> P(yes) = {num(answer.get('noul'))}")
        elif qtype == "score":
            legend = answer.get("legend") or {}
            score = answer.get("score")
            nearest = ""
            if isinstance(score, (int, float)):
                level = legend.get(str(int(round(score))))
                if level:
                    nearest = f" ~ {level}"
            lines.append(
                f"{qid} [score]  -> {num(score)}{nearest} "
                f"(confidence {num(answer.get('confidence'))})"
            )
            lines.append(format_probabilities(probabilities, legend))
        else:
            lines.append(f"{qid} [{qtype}] -> {json.dumps(answer, ensure_ascii=False)}")

    usage = result.get("usage") or {}
    lines.append(
        f"input_tokens={usage.get('input_tokens')} "
        f"latency_ms={num(result.get('latency_ms'))} "
        f"request_id={result.get('request_id')}"
    )
    cost = estimate_cost(usage.get("input_tokens"))
    if cost:
        lines.append(
            f"est_cost={cost} at ${PRICE_PER_1M_INPUT}/1M list price "
            f"(Token Plan deducts Credits instead)"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Ask the Model Studio decision model up to 16 typed questions about one state.",
        epilog=__doc__.split("Examples:", 1)[-1],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    source = parser.add_argument_group("request body")
    source.add_argument("--demo", action="store_true", help="send the built-in ticket-routing example")
    source.add_argument("--request", metavar="JSON", help="complete request body (file, inline JSON, or - for stdin)")
    source.add_argument("--state", metavar="TEXT", help="business state as text, or - to read stdin")
    source.add_argument("--state-file", metavar="PATH", help="business state as JSON or plain text")
    source.add_argument("--questions", metavar="JSON", help="questions object (file path or inline JSON)")
    source.add_argument("--image", metavar="URL", help="one image shared by all questions")
    source.add_argument("--image-file", metavar="PATH", help="one local JPEG/PNG/WebP shared by all questions")
    source.add_argument("--model", help=f"model id (default: {DEFAULT_MODEL})")

    options = parser.add_argument_group("transport and output")
    options.add_argument(
        "--endpoint",
        default=os.environ.get("DECISION_ENDPOINT", DEFAULT_ENDPOINT),
        help="override the endpoint (default: Token Plan gateway, or $DECISION_ENDPOINT)",
    )
    options.add_argument("--timeout", type=float, default=60.0, help="HTTP timeout in seconds (default: 60)")
    options.add_argument("--json", action="store_true", help="print the raw JSON response")
    options.add_argument("--dry-run", action="store_true", help="print the request body and exit without calling")
    options.add_argument(
        "--env-file",
        default=os.environ.get("DECISION_ENV_FILE", DEFAULT_ENV_FILE),
        help="file with TOKEN_PLAN_API_KEY=... (default: .env next to this script)",
    )
    args = parser.parse_args(argv)
    load_env_file(args.env_file)

    if args.demo and (args.state or args.state_file or args.questions or args.request):
        print("warning: --demo ignores --state/--state-file/--questions/--request", file=sys.stderr)
    if args.state and args.state_file:
        print("warning: --state-file takes precedence over --state", file=sys.stderr)

    body = build_body(args)
    problems = validate(body)
    if problems:
        for problem in problems:
            print(f"error: {problem}", file=sys.stderr)
        return 1

    if args.dry_run:
        print(f"POST {args.endpoint}")
        print(json.dumps(body, ensure_ascii=False, indent=2))
        return 0

    api_key = os.environ.get("TOKEN_PLAN_API_KEY") or os.environ.get("DASHSCOPE_API_KEY")
    if not api_key:
        parser.error("set TOKEN_PLAN_API_KEY (sk-sp-...) in the environment")

    result = call(body, args.endpoint, api_key, args.timeout)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(render(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
