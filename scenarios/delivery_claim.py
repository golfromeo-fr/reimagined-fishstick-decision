#!/usr/bin/env python3
"""Settle a delivery claim from two screenshots (decision model + image assets).

The second guided scenario — exercising what text-only moderation cannot: images.
With 'assets', each question sees only the screenshots it references by exact
asset ID: order_status reads the order page, signed reads the tracking page,
payout_risk reads both.

    python3 scenarios/delivery_claim.py             # full walkthrough
    python3 scenarios/delivery_claim.py -q          # verdict line only
    python3 scenarios/delivery_claim.py --seed 7    # fresh ticket id and amount
    python3 scenarios/delivery_claim.py --raw       # dump request and response
    python3 scenarios/delivery_claim.py --order-image a.png --tracking-image b.png

Defaults use the official docs' sample order/tracking screenshots; point
--order-image / --tracking-image at your own JPEG/PNG/WebP files instead.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import random
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import decision  # noqa: E402

ORDER_URL = "https://g-adoc.alcasset.com/media/maas_docs/sfm-cn/zh/images/6a4b3c2d1e0f96b6.png"
TRACKING_URL = "https://g-adoc.alcasset.com/media/maas_docs/sfm-cn/zh/images/6a4b3c2d1e0f96b5.png"

# A string value that exactly equals an asset ID binds that image to the question.
# payout_risk references both IDs; the others reference only their own screenshot.
QUESTIONS = {
    "order_status": {
        "type": "choice",
        "instructions": {
            "question": "What is the order status shown in this order screenshot?",
            "screenshot": "order_page",
        },
        "criteria": {
            "pending_payment": "Awaiting payment",
            "pending_delivery": "Paid, not yet delivered",
            "completed": "Delivered and closed",
            "refunded": "Refunded",
            "other": "Anything else or unreadable",
        },
    },
    "signed": {
        "type": "noul",
        "instructions": {
            "question": "Does the tracking screenshot show the parcel delivered or signed for?",
            "screenshot": "tracking_page",
        },
        "criteria": {"true": "Delivered or signed", "false": "Not delivered"},
    },
    "payout_risk": {
        "type": "score",
        "instructions": {
            "question": "Taken together, do the screenshots support the customer's claim?",
            "order": "order_page",
            "tracking": "tracking_page",
        },
        "criteria": [
            "Evidence consistent, payout can be released",
            "Mostly consistent, spot-check advisable",
            "Insufficient evidence, manual review needed",
            "Evidence contradicts the claim, do not pay out",
        ],
    },
}

BINDINGS = {
    "order_status": "order_page",
    "signed": "tracking_page",
    "payout_risk": "both screenshots",
}


def fresh_ticket(rng):
    return {
        "ticket_id": f"TCK-{rng.randrange(10000, 99999)}",
        "customer_claim": "Parcel was delivered, please release the payout.",
        "claimed_amount_usd": rng.choice([49, 89, 129, 189, 249]),
        "evidence": "Customer uploaded an order screenshot and a tracking screenshot.",
    }


def decide(answers):
    """Policy for payout: (action, rule_number_or_None, why)."""
    payout = answers["payout_risk"]["score"]
    signed = answers["signed"]["noul"]
    completed = answers["order_status"]["choice"] == "completed"
    if payout >= 2.50:
        return "REJECT", 1, "evidence contradicts the claim"
    if payout >= 1.50:
        return "REVIEW", 2, "insufficient evidence band"
    if payout < 0.50 and signed >= 0.90 and completed:
        return "RELEASE", 3, "evidence consistent and parcel confirmed delivered"
    return "REVIEW", None, "conditions for automatic release not all met"


def margin_note(index, answers):
    payout = answers["payout_risk"]["score"]
    signed = answers["signed"]["noul"]
    if index == 1:
        return f"payout_risk {payout:.3f} clears the 2.50 bar by {payout - 2.50:.3f}"
    if index == 2:
        return f"payout_risk {payout:.3f} clears the 1.50 bar by {payout - 1.50:.3f}"
    if index == 3:
        slacks = {"payout under 0.50": 0.50 - payout, "signed above 0.90": signed - 0.90}
        tightest = min(slacks, key=slacks.get)
        return f"tightest condition: {tightest} (margin {slacks[tightest]:.3f})"
    if payout >= 0.50:
        return f"payout_risk {payout:.3f} sits in the 0.50-1.50 spot-check band"
    if signed < 0.90:
        return f"evidence consistent, but signed={signed:.2f} is below the 0.90 bar"
    return "order screenshot does not show 'completed', so release stays manual"


def interpret(qid, answer):
    """Plain-language reading of THIS answer's numbers."""
    kind = answer["type"]
    if kind == "choice":
        ranked = sorted(answer["probabilities"].items(), key=lambda kv: kv[1], reverse=True)
        top, p = ranked[0]
        runner = f', runner-up "{ranked[1][0]}" {ranked[1][1]:.0%}' if len(ranked) > 1 else ""
        return f'order screenshot reads as "{top}" ({p:.0%}{runner})'
    if kind == "noul":
        p = answer["noul"]
        if p <= 0.1:
            return f'tracking screenshot: P(delivered) {p:.1%} — no delivery confirmation visible'
        if p >= 0.9:
            return f'tracking screenshot: P(delivered) {p:.1%} — delivery clearly confirmed'
        return f'tracking screenshot: P(delivered) {p:.1%} — genuinely uncertain'
    nearest = round(answer["score"])
    mass = answer["probabilities"].get(str(nearest), 0.0)
    if mass >= 0.7:
        return f'{mass:.0%} of the weight on level {nearest} — a confident call'
    if mass >= 0.4:
        return f'{mass:.0%} on level {nearest}, rest spread nearby — moderate certainty'
    return f'only {mass:.0%} on level {nearest} — spread across levels'


def bar(probability, width=16):
    filled = int(round(probability * width))
    return "#" * filled + "." * (width - filled)


def show_answers(answers):
    for qid, answer in answers.items():
        kind = answer["type"]
        if kind == "choice":
            text = f"{answer['choice']}  conf {answer['confidence']:.2f}"
        elif kind == "noul":
            text = f"P(yes) {answer['noul']:.3f}"
        else:
            nearest = answer["legend"][str(round(answer["score"]))]
            text = f"{answer['score']:.2f} (nearest: {nearest}) conf {answer['confidence']:.2f}"
        print(f"  {qid:<13}{kind:<8}{text}")
        print(f"  {'':<21}-> {interpret(qid, answer)}")


def show_dist(answer):
    score = answer["score"]
    nearest = round(score)
    print("  payout dist")
    for index, probability in answer["probabilities"].items():
        marker = "  <- nearest" if int(index) == nearest else ""
        print(f"    {index} {probability:6.3f} {bar(probability)}{marker}")


def show_policy(answers):
    payout = answers["payout_risk"]["score"]
    signed = answers["signed"]["noul"]
    completed = answers["order_status"]["choice"] == "completed"
    yesno = lambda ok: "yes" if ok else "no"
    print("  policy (first match wins)")
    p1, p2, p3 = payout >= 2.50, payout >= 1.50, payout < 0.50 and signed >= 0.90 and completed
    fired = 1 if p1 else 2 if p2 else 3 if p3 else None
    outcomes = []
    for number in (1, 2, 3):
        if fired is not None and number != fired:
            outcomes.append("skip")
        elif number == fired:
            outcomes.append("MATCH")
        else:
            outcomes.append("no")
    print(f"    1 reject   payout_risk >= 2.50{'':<21}{payout:>6.3f}  {outcomes[0]}")
    print(f"    2 review   payout_risk >= 1.50{'':<21}{payout:>6.3f}  {outcomes[1]}")
    print(f"    3 release  payout < 0.50 AND signed >= 0.90 AND order completed")
    print(f"      conditions: payout {payout:.3f} {yesno(payout < 0.50)} · "
          f"signed {signed:.3f} {yesno(signed >= 0.90)} · completed {yesno(completed)}  {outcomes[2]}")
    print(f"    4 review   otherwise (nothing above matched){'':<4}{'':>11}  default")


def asset(source_url, local_path):
    """One image asset: remote URL, or a local file inlined as a data URL."""
    if local_path:
        return {"type": "image", **decision.image_from_file(local_path)}
    return {"type": "image", "url": source_url}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("-q", "--quiet", action="store_true", help="verdict line only")
    parser.add_argument("--seed", type=int, help="reproducible ticket id and amount")
    parser.add_argument("--raw", action="store_true", help="dump request body and response JSON")
    parser.add_argument("--order-image", help="local order screenshot (JPEG/PNG/WebP)")
    parser.add_argument("--tracking-image", help="local tracking screenshot (JPEG/PNG/WebP)")
    args = parser.parse_args(argv)

    rng = random.Random(args.seed)
    state = fresh_ticket(rng)
    body = {
        "model": decision.DEFAULT_MODEL,
        "state": state,
        "assets": {
            "order_page": asset(ORDER_URL, args.order_image),
            "tracking_page": asset(TRACKING_URL, args.tracking_image),
        },
        "questions": QUESTIONS,
    }
    problems = decision.validate(body)
    if problems:
        for problem in problems:
            print(f"error: {problem}", file=sys.stderr)
        return 1

    result = subprocess.run(
        [sys.executable, str(HERE.parent / "decision.py"), "--request", "-", "--json"],
        input=json.dumps(body), capture_output=True, text=True,
    )
    if result.returncode != 0:
        print(result.stderr.strip() or "decision.py failed", file=sys.stderr)
        return 1
    response = json.loads(result.stdout)
    answers = response["answers"]
    action, fired, why = decide(answers)

    if args.quiet:
        print(f"{state['ticket_id']} -> {action}"
              f"  (payout_risk={answers['payout_risk']['score']:.2f},"
              f" signed={answers['signed']['noul']:.2f})")
        return 0

    print(f"\n{state['ticket_id']}  \"{state['customer_claim']}\" (${state['claimed_amount_usd']} claimed)")
    print(f"  two screenshots as assets · one request · {len(QUESTIONS)} questions · "
          f"{response['usage']['input_tokens']} in-tokens · {response['latency_ms']} ms")
    print("  local validation: OK (free; a bad request rejected here never costs Credits)")

    if args.raw:
        print("\n  request")
        for line in json.dumps(body, ensure_ascii=False, indent=2).splitlines():
            print("  " + line)
        print("\n  response")
        for line in json.dumps(response, ensure_ascii=False, indent=2).splitlines():
            print("  " + line)

    print()
    show_answers(answers)
    show_dist(answers["payout_risk"])
    print("  bindings: " + " · ".join(f"{qid} -> {BINDINGS[qid]}" for qid in QUESTIONS))
    print("  with 'assets', a question sees only images it references by exact ID;")
    print("  'image'/'images' would show both screenshots to every question.")
    print()
    show_policy(answers)
    print(f"\n  verdict  {action} ({'rule ' + str(fired) if fired else 'default'}) — {why}")
    print(f"           {margin_note(fired, answers)}")

    usage = response.get("usage") or {}
    tokens = usage.get("input_tokens")
    cost = decision.estimate_cost(tokens)
    cost_text = f" · ≈{cost} at list" if cost else ""
    print(f"\n  cost {tokens} in-tokens{cost_text} · {response['latency_ms']} ms · "
          f"{response['request_id']}")
    print("  rerun with --seed N for a fresh ticket · --order-image/--tracking-image for your own screenshots")
    return 0


if __name__ == "__main__":
    sys.exit(main())
