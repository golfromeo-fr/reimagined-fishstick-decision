#!/usr/bin/env python3
"""Moderate a random marketplace listing with the decision model.

    python3 scenarios/listing_moderation.py           # random listing, varied numbers
    python3 scenarios/listing_moderation.py -q        # verdict line only
    python3 scenarios/listing_moderation.py --id L-77301   # exact base listing
    python3 scenarios/listing_moderation.py --seed 7  # reproducible pick + variation
    python3 scenarios/listing_moderation.py --plain   # random pick, no numeric variation
    python3 scenarios/listing_moderation.py --raw     # also dump request and response

One state, four typed questions, one request. Each run picks a listing (avoiding
the one from the last run) and jitters its price / seller age / listing volume,
so reruns stay fresh. --id replays a base listing exactly; --seed makes a run
reproducible.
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

import decision  # noqa: E402  (needs the path tweak above)

def interpret(qid, answer):
    """Plain-language reading of THIS answer's numbers, not generic mechanics."""
    kind = answer["type"]
    if kind == "choice":
        ranked = sorted(answer["probabilities"].items(), key=lambda kv: kv[1], reverse=True)
        top, p = ranked[0]
        if len(ranked) > 1:
            second, q = ranked[1]
            if p - q >= 0.5:
                call = "a clear winner"
            elif p >= 0.5:
                call = f'leans "{top}"'
            else:
                call = "a close call"
            return f'{p:.0%} on "{top}", runner-up "{second}" {q:.0%} — {call}'
        return f'{p:.0%} on "{top}"'
    if kind == "score":
        nearest = round(answer["score"])
        mass = answer["probabilities"].get(str(nearest), 0.0)
        if mass >= 0.7:
            return f'{mass:.0%} of the weight sits on level {nearest} — a confident call'
        if mass >= 0.4:
            return f'{mass:.0%} on level {nearest}, rest spread nearby — moderate certainty'
        return f'only {mass:.0%} on level {nearest} — the model is spread across levels'
    p = answer["noul"]
    if qid == "prohibited":
        if p <= 0.1:
            return f'{p:.1%} chance prohibited — the model is sure this is legit'
        if p >= 0.9:
            return f'{p:.1%} chance prohibited — the model is sure this is not legit'
        return f'{p:.1%} chance prohibited — genuinely uncertain'
    if qid == "human_review":
        want = "wants" if p >= 0.5 else "does not want"
        return f'the model itself {want} a human look ({p:.0%})'
    return f'P(yes) = {p:.1%}'


def margin_note(index, answers):
    """How far the decisive number is from the threshold that produced the verdict."""
    if index is None:
        s = answers["spam"]["score"]
        return f'spam {s:.2f} sits in the 1.00–2.00 grey band: too risky to auto-approve, not enough to force review'
    rule = RULES[index - 1]
    value = rule[4](answers)
    threshold = rule[3]
    name = "P(prohibited)" if "prohibited" in rule[1] else "spam"
    if rule[2] == ">=":
        return f'{name} {value:.3f} clears the {threshold:.2f} bar by {value - threshold:.3f}'
    return f'{name} {value:.3f} is {threshold - value:.3f} under the {threshold:.2f} ceiling'

# action, rule label, op, threshold, value reader, why. First match wins.
RULES = [
    ("HIDE", "P(prohibited) >= 0.90", ">=", 0.90, lambda a: a["prohibited"]["noul"], "very likely prohibited"),
    ("HUMAN_REVIEW", "P(prohibited) >= 0.50", ">=", 0.50, lambda a: a["prohibited"]["noul"], "too likely prohibited to publish unreviewed"),
    ("HUMAN_REVIEW", "spam >= 2.00", ">=", 2.00, lambda a: a["spam"]["score"], "upper half of the spam scale"),
    ("AUTO_APPROVE", "spam < 1.00", "<", 1.00, lambda a: a["spam"]["score"], "nothing looks off"),
]


def load(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


STATE_FILE = HERE / ".replay_state.json"


def load_last():
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8")).get("last_id")
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def save_last(listing_id):
    STATE_FILE.write_text(json.dumps({"last_id": listing_id}), encoding="utf-8")


def vary(listing, rng):
    """Jitter the numeric fields so the same base listing feels different each run.

    Only numbers move; the description (the actual scam/legit signal) is untouched,
    so the verdict stays sensible while the probabilities shift.
    """
    item = json.loads(json.dumps(listing))
    seller = item["seller"]
    item["price_usd"] = max(1, round(item["price_usd"] * rng.uniform(0.7, 1.3)))
    seller["account_age_days"] = max(1, round(seller["account_age_days"] * rng.uniform(0.5, 1.6)))
    seller["listings_this_week"] = max(0, round(seller["listings_this_week"] * rng.uniform(0.5, 1.6)))
    return item


def pick_listing(pool, args):
    rng = random.Random(args.seed)
    if args.id:
        listing = next((item for item in pool if item["listing_id"] == args.id), None)
        if listing is None:
            choices = ", ".join(item["listing_id"] for item in pool)
            raise SystemExit(f"error: unknown --id {args.id}; choose one of: {choices}")
        return listing  # --id replays the exact base listing, no variation
    candidates = pool
    if args.seed is None:  # a seed means "reproduce exactly", so skip the no-repeat rule
        last = load_last()
        candidates = [item for item in pool if item["listing_id"] != last] or pool
    base = rng.choice(candidates)
    save_last(base["listing_id"])
    return base if args.plain else vary(base, rng)


def matches(rule, value):
    return value >= rule[3] if rule[2] == ">=" else value < rule[3]


DEFAULT_WHY = "no rule matched: spam sits between 1.00 and 2.00"


def evaluate(answers):
    """Single source of truth for the policy. Returns (rows, fired_index)."""
    rows = []
    fired = None
    for index, rule in enumerate(RULES, 1):
        value = rule[4](answers)
        if fired is not None:
            outcome = "skip"
        elif matches(rule, value):
            outcome = "MATCH"
            fired = index
        else:
            outcome = "no"
        rows.append((index, rule, value, outcome))
    return rows, fired


def verdict(fired):
    if fired is None:
        return None, "HUMAN_REVIEW", DEFAULT_WHY
    rule = RULES[fired - 1]
    return fired, rule[0], rule[5]


def bar(probability, width=16):
    filled = int(round(probability * width))
    return "#" * filled + "." * (width - filled)


def seller_line(listing):
    seller = listing["seller"]
    days = seller["account_age_days"]
    age = f"{days}d" if days < 365 else f"{days / 365:.1f}y"
    return f"  ${listing['price_usd']} · seller {seller['name']} · {age} old · {seller['listings_this_week']} listings/wk"


def show_answers(answers, questions):
    for qid in questions:
        answer = answers[qid]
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


def show_spam_distribution(answer):
    score = answer["score"]
    nearest = round(score)
    print("  spam dist")
    for index, probability in answer["probabilities"].items():
        marker = "  <- nearest" if int(index) == nearest else ""
        print(f"    {index} {probability:6.3f} {bar(probability)}{marker}")


SHORT = {"HIDE": "hide", "HUMAN_REVIEW": "review", "AUTO_APPROVE": "approve"}


def show_policy(rows):
    print("  policy (first match wins)")
    for index, rule, value, outcome in rows:
        print(f"    {index} {SHORT[rule[0]]:<9}{rule[1]:<21}{value:>6.3f}  {outcome}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("-q", "--quiet", action="store_true", help="verdict line only")
    parser.add_argument("--id", help="pick a listing by listing_id")
    parser.add_argument("--seed", type=int, help="seed the random pick")
    parser.add_argument("--plain", action="store_true", help="random pick without numeric variation")
    parser.add_argument("--raw", action="store_true", help="dump request body and response JSON")
    args = parser.parse_args(argv)

    pool = load("listings.json")
    questions = load("listing_questions.json")
    listing = pick_listing(pool, args)

    body = {"model": decision.DEFAULT_MODEL, "state": listing, "questions": questions}
    result = subprocess.run(
        [sys.executable, str(HERE.parent / "decision.py"), "--request", "-", "--json"],
        input=json.dumps(body),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(result.stderr.strip() or "decision.py failed", file=sys.stderr)
        return 1
    response = json.loads(result.stdout)
    answers = response["answers"]
    rows, fired = evaluate(answers)
    index, action, why = verdict(fired)

    if args.quiet:
        print(
            f"{listing['listing_id']} -> {action}"
            f"  (P(prohibited)={answers['prohibited']['noul']:.3f},"
            f" spam={answers['spam']['score']:.2f})"
        )
        return 0

    print(f"\n{listing['listing_id']}  {listing['title']}")
    print(seller_line(listing))
    print(f"  one request · {len(questions)} questions · "
          f"{response['usage']['input_tokens']} in-tokens · {response['latency_ms']} ms")

    if args.raw:
        print("\n  request")
        for line in json.dumps(body, ensure_ascii=False, indent=2).splitlines():
            print("  " + line)
        print("\n  response")
        for line in json.dumps(response, ensure_ascii=False, indent=2).splitlines():
            print("  " + line)

    print()
    print("  choice = pick one · noul = P(yes) · score = weighted mean of the levels")
    show_answers(answers, questions)
    show_spam_distribution(answers["spam"])
    print("  probabilities sum to 1; 'conf' is the model's own certainty, which can differ from the top probability")
    print()
    show_policy(rows)
    print(f"\n  verdict  {action} ({'rule ' + str(index) if index else 'default'}) — {why}")
    print(f"           {margin_note(index, answers)}")

    model_view = answers["human_review"]["noul"]
    agrees = (model_view >= 0.5) == (action != "AUTO_APPROVE")
    print(f"\n  model said human_review={model_view:.3f}, "
          f"{'agrees with' if agrees else 'disagrees with'} the policy; thresholds stay ours")
    tokens = response["usage"]["input_tokens"]
    print(f"  cost {tokens} in-tokens · ≈{decision.estimate_cost(tokens)} at list · "
          f"{response['latency_ms']} ms · {response['request_id']}")
    print(f"  rerun for a fresh variant · --id {listing['listing_id']} replays the base listing\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())