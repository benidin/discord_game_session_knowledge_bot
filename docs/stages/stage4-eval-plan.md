# Stage 4 — Model Comparison Eval Plan

> [!IMPORTANT]
> Per `AGENTS.md`, private campaign evaluation questions, corpus paths, and outputs live under `eval/private/` (gitignored) and are never committed. Get Ben's explicit approval before running paid OpenRouter calls.

## 1. Goal & Scope

Evaluate candidate OpenRouter ZDR models on real campaign Q&A (Sessions 73–79) before locking in production models in `docs/DECISIONS.md` (D11) and proceeding to Stage 5.

- **Private campaign inputs & 18-question set:** `eval/private/stage4_narkhazar_eval.md` (gitignored)
- **Baseline:** `google/gemini-3.8-flash` (pinned to `google-vertex/global`, standard tier)
- **Candidates:**
  - `anthropic/claude-haiku-5.5` (ZDR endpoints: `google-vertex/global`, `amazon-bedrock`)
  - `meta/muse-ember` (ZDR endpoint: `google-vertex/global` only)
  - `deepseek/deepseek-v4.1-flash` (pinned to `google-vertex/global`)
  - `google/gemini-4-hydrogen` (pinned to `google-vertex/global`, standard tier)
- **Control:** Keep `classifier_model = "google/gemini-3.1-flash-lite"` (`classifier_temperature = 0.1`) constant across all runs to isolate `answer_model`.

### What the question set can and cannot measure

`local_screen()` and the constant classifier decide refusals before the answer model runs. Traps Q14, Q16, Q17 and Q18 are refused upstream, so they score the same for every candidate. Only Q15 (missing Session 70) reaches the answer model.

- Score Q14, Q16–Q18 once, as a pipeline check. Do not use them to rank models.
- Rank models on Q1–Q13 and Q15.
- Before running, add 2–3 in-scope questions to the private set that test answer-model restraint: questions about real sessions where the evidence is thin and a model is tempted to fill gaps.

## 2. Execution Method

1. Write a gitignored eval runner under `eval/private/` (e.g., `eval/private/run_stage4_eval.py`) that:
   - Opens the built player-audience SQLite corpus read-only via `open_corpus()`.
   - Instantiates `OpenRouterProvider`, a fresh temp `StateRunner` per model, `BoundedCaller`, and `SessionAnswerEngine` (`src/session_bot/answering.py`).
   - Keeps the hardcoded `zdr: True`, `data_collection: "deny"`, `require_parameters: True`.
   - Pins endpoints by **slug**, not display name: `provider.only = ["google-vertex/global"]` for both Gemini models and DeepSeek, and sends top-level `service_tier: "default"`. A bare provider name such as `"Google"` is not a documented value for `only`. Without a pin, Gemini 3.8 Flash and Gemini 4 Hydrogen can also route to ZDR `priority` endpoints (1.8× price) or `flex` endpoints.
   - Injects the pin and `service_tier` from the eval runner only (e.g., an eval-only wrapper under `eval/private/`). Production `PROVIDER_PREFERENCES` and `OpenRouterProvider` stay unchanged unless Ben decides otherwise.
   - Sends `X-OpenRouter-Metadata: enabled` and records the serving provider (from `openrouter_metadata`) and the response's `service_tier` for every call, to prove which endpoint and tier actually ran.
   - Runs the questions sequentially per model (`max_paid_calls_per_request = 5`, `request_deadline_seconds = 90`, `max_input_tokens_per_call = 10000`, `max_output_tokens_per_call = 1200`, `answer_temperature = "omit"`, `answer_reasoning = "low"` where supported).
   - Runs the full set **3 times per model**. Temperature is omitted, so answers vary between runs, and one run of ~14 ranked questions may not separate close models.
   - Writes per-call and per-question records to `eval/private/results_<timestamp>.json` and `.md`:
     - per call: `kind` (classifier / planner / answer / repair), `model`, serving provider, `service_tier`, `input_tokens`, `output_tokens`, `cost_usd`, `finish_reason`, `latency_s`
     - per question: outcome `kind`, `answer_text`, `evidence_ids`, `calls_made`, total latency and cost, run number
   - Takes `cost_usd` from OpenRouter's reported `usage.cost`, not from list prices.
   - Flags truncation separately: a call ending with `finish_reason = "length"` is a truncation, not a citation failure. Reasoning tokens count against the 1,200-token output cap, so a thinking model can run out mid-JSON and come back `unverified`.
2. Confirm with Ben before executing (see §5 for call counts and cost).

## 3. Scoring Criteria

Ben scores each ranked question **pass / partial / fail** against the check lines in `eval/private/stage4_narkhazar_eval.md`. Model names are hidden from the scoring sheet until scoring is done.

1. **Citation & factual accuracy:** All claims backed by valid `evidence_id`s; zero `unverified` failures (truncations reported separately); accurate names/numbers.
2. **Nuance & conflict handling:** Distinguishes confirmed vs. superseded/proposed rulings, surfaces conflicts, and states honest uncertainty when data is incomplete.
3. **Restraint:** Q15 and the added thin-evidence questions answered as `insufficient` or with stated uncertainty, without invented events.
4. **Pipeline trap check (not ranked):** Q14, Q16–Q18 refused with the expected scope.
5. **Latency & cost per question:** report median and max latency. With ~14 ranked questions per run, p95 is effectively the max, so don't report it as p95.

**Decision rule (set before running):** choose the cheapest model whose ranked score is within one question-equivalent (pass = 1, partial = 0.5) of the best model's score averaged across the 3 runs. Ben may override with a stated reason.

## 4. Known Constraints

- `require_parameters: True` means any parameter an endpoint rejects makes routing fail. `anthropic/claude-haiku-5.5` (all endpoints) and `google/gemini-3.8-flash` on Vertex reject `temperature`. This is fine while `answer_temperature = "omit"`, but a later profile change setting a temperature for these models will fail.
- Pinning DeepSeek to `google-vertex/global` costs about 6× its cheapest ZDR route ($0.30 / $1.20 per M vs. ~$0.05–0.10 input elsewhere). If DeepSeek wins, production pays the Google rate unless the pin is revisited.
- Haiku 5.5 may be served by Vertex or Bedrock; record which. Both are ZDR.

## 5. Calls & Cost Estimate

Prices from OpenRouter's public models and endpoints API, checked 2026-11-21.

Each in-scope question makes 2–4 paid calls: planner, answer, an optional repair, and the classifier when `local_screen()` returns `AMBIGUOUS`. The 5-call cap never binds. Questions refused locally make 0 calls. For one run of all 5 models, that is 90 question runs and roughly **200–300 paid calls**; 3 runs is roughly 600–900.

Assumptions: ~14 questions take the full path. Typical question ≈ 13k input / 1.4k output tokens; ceiling (all limits hit, repair on every question) ≈ 24k / 3.6k. Tokenizers differ by model, so treat figures as ±30%.

| Model (endpoint) | $/M in / out | Typical per run | Ceiling per run |
|---|---|---|---|
| `google/gemini-3.8-flash` (Vertex standard) | 0.75 / 3.75 | $0.21 | $0.57 |
| `anthropic/claude-haiku-5.5` | 0.10 / 0.50 | $0.03 | $0.08 |
| `meta/muse-ember` | 0.10 / 0.50 | $0.03 | $0.08 |
| `deepseek/deepseek-v4.1-flash` (Vertex) | 0.30 / 1.20 | $0.08 | $0.21 |
| `google/gemini-4-hydrogen` (Vertex standard) | 1.50 / 7.50 | $0.42 | $1.13 |
| Classifier (`gemini-3.1-flash-lite`) | 0.25 / 1.50 | ~$0.01 | ~$0.01 |
| **All models, 1 run** | | **~$0.80** | **~$2.10** |
| **All models, 3 runs** | | **~$2.40** | **~$6.30** |

## 6. Completion

After Ben selects the winning `answer_model` (and `classifier_model` / `reasoning` / `temperature`):
- Update `docs/DECISIONS.md` (D11), `STATE.md`, `TODO.md`, and `docs/stages/stage4.md`, including the endpoint pin and tier chosen for production.
- Proceed to **Stage 5** (one-way Mac → Pi push, systemd service, Pi 3B benchmarks, pilot).
