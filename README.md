# reimagined-fishstick-decision

A tiny, dependency-free toolkit for the [decision model](https://www.alibabacloud.com/help/en/model-studio/decision-model/) in
Alibaba Cloud Model Studio — a domain model that answers structured questions about a piece of
business state (classification, yes/no, ordinal score) in **one forward pass**, returning
probabilities and confidence instead of generated text. One request, up to 16 questions, cost and
latency independent of answer length.

## What's inside

| File | Purpose |
|---|---|
| `decision.py` | CLI: one POST to the System One endpoint with a `state` and typed `questions` |
| `scenarios/listing_moderation.py` | Guided scenario: moderate a marketplace listing (random pool, varied reruns, seeds) |
| `scenarios/delivery_claim.py` | Guided scenario: settle a delivery claim from two screenshots (image `assets`) |
| `start.sh` | Launcher: `./start.sh` (moderation), `./start.sh claim` (delivery claim), `./start.sh decision ...` (raw CLI) |

Requires Python 3.9+ and `curl`-free stdlib only — no packages to install.

## The protocol in one paragraph

Each request carries a `state` (any string, object, or array — the facts) and a map of `questions`.
Every question has a type:

- `choice` — pick one option from a fixed list (`criteria` maps option → description); answer comes
  back with the full probability distribution and a confidence.
- `noul` — yes/no; the answer is just P(yes), 0 to 1.
- `score` — an ordered scale (`criteria` lists level descriptions low → high); the answer is the
  probability-weighted mean level, so it can land between two levels.

Full request/response contract: [Decision Model API reference](https://www.alibabacloud.com/help/en/model-studio/decision-model-api).

## Setup

```bash
git clone https://github.com/golfromeo-fr/reimagined-fishstick-decision
cd reimagined-fishstick-decision

cp .env.example .env        # then paste your sk-sp-... key and: chmod 600 .env
./start.sh                  # first guided run
```

The key comes from the Model Studio console (Token Plan → My Subscription → API Key). It is read
from `TOKEN_PLAN_API_KEY` in the environment, or from `.env` next to `decision.py` — real
environment variables win.

> **Usage scope:** the Token Plan Personal Edition is licensed for interactive use inside coding and
> agent tools. It must not be used for unattended batch automation or application backends. This
> toolkit is built for hand-run, single-request calls.

## Usage

```bash
./start.sh                          # random listing, full walkthrough
./start.sh claim                    # delivery-claim scenario (two screenshots)
./start.sh -q                       # verdict line only
./start.sh --seed 7                 # reproducible run
./start.sh --id L-90412             # replay a specific listing
./start.sh --plain                  # no numeric variation
./start.sh --raw                    # also dump request + response JSON

./start.sh decision --demo          # built-in ticket-routing example
./start.sh decision --state "Order not credited 24h after payment." \
    --questions questions.json --json
./start.sh decision --demo --dry-run   # show the request body, send nothing
```

`decision.py` validates the body locally before sending — a rejected request costs nothing.

## Reading the output

The scenario prints, per question: the model's answer with its confidence, a plain-language reading
of the numbers, and (for `score` questions) the level distribution. It then runs a small threshold
policy (first matching rule wins) and shows how far the decisive number is from the threshold that
fired — so you can see not just the verdict, but how borderline it was.

## Cost

The decision model's list price is **$0.042 per 1M input tokens**, and only input is metered — there
is no output price because the model generates no text
([model market](https://modelstudio.console.alibabacloud.com/ap-southeast-1/model/market)). For
comparison, chat models bill input *and* generated output (e.g. Qwen4-Max $1.5/$4.5 per 1M). A
typical moderation call (~800 tokens) is about $0.00003 at list price.

On the Token Plan, calls deduct **Credits** instead of USD, and the Credits per call are dynamically
determined — the console's usage details show actual consumption. The `est_cost` figures in this
toolkit are therefore list-price equivalents: a benchmark for how cheap structured decisions are,
not a statement of what your plan deducts.

### What does a Credit buy?

The list price pins the token↔USD side but not the Credits↔token side — Credits consumed per
decision-model call are only visible in the console (My Subscriptions → usage details). Two anchors:

- **Parity estimate:** Lite — the worst tier — sells Credits at $0.0003 each ($6 per 20,000;
  Essential/Standard/Pro give ~1.3–1.4× more list value per Credit). If a Credit converts to
  list-price usage at face value, 10,000 Credits ≈ $3 of list usage ≈ **71M input tokens** —
  roughly **90,000 moderation-sized calls** (~800 tokens) or **24,000 screenshot claims**
  (~3,000 tokens) per month. At parity the effective rate equals pay-as-you-go ($0.042/1M), so any
  real discount depends on the unpublished per-model Credits schedule.
- **Empirical check:** make one call, read the Credits it consumed in the console, and compute
  `plan Credits ÷ Credits per call` = calls per month. This is the exact number; the parity
  estimate above is only a prior.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Offline by default: unit tests plus end-to-end runs against a local mock server. No network, no
Credits.

## Security

- `.env` is gitignored; never commit real keys.
- If a key is ever exposed (logs, transcripts, screenshots), rotate it in the console and update
  `.env`.

## License

[MIT](LICENSE)
