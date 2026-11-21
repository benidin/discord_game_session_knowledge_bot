# Stage 4 — Model Comparison Eval Plan

> **Status (2026-11-21):** executed. Results and every answer: [stage4-eval-results.md](stage4-eval-results.md). Ben chose `meta/muse-ember` with a 2,500-token output cap (D17).

> [!IMPORTANT]
> Per `AGENTS.md`, private campaign evaluation questions, corpus paths, and outputs live under `eval/private/` (gitignored) and are never committed. Get Ben's explicit approval before running paid OpenRouter calls.

## 1. Goal & Scope

Evaluate candidate OpenRouter ZDR models on real campaign Q&A (Sessions 73–79) before locking in production models in `docs/DECISIONS.md` (D11) and proceeding to Stage 5.

- **Private campaign inputs & 21-question set:** `eval/private/stage4_narkhazar_eval.md` (gitignored)
- **Baseline:** `google/gemini-3.8-flash`, `answer_reasoning = "low"` (pinned to `google-vertex/global`, standard tier)
- **Candidates** (5 configurations including the baseline):
  - `anthropic/claude-haiku-5.5`, `answer_reasoning = "low"` (ZDR endpoints: `google-vertex/global`, `amazon-bedrock`)
  - `anthropic/claude-haiku-5.5`, `answer_reasoning = "medium"` — Haiku is the likeliest winner on price and published hallucination rates, so this tests whether more reasoning improves it
  - `meta/muse-ember`, `answer_reasoning = "low"` (ZDR endpoint: `google-vertex/global` only; released 2026-11-09, little track record)
  - `google/gemini-4-hydrogen`, `answer_reasoning = "low"` (pinned to `google-vertex/global`, standard tier) — the quality ceiling; lowest published hallucination rate of the set
- **Dropped:** `deepseek/deepseek-v4.1-flash`. Its strengths are coding rather than knowledge/language work; its published benchmarks are for the newer `-1017` version, which Google does not serve; and the Google pin made it 3× Haiku's price.
- **Control:** Keep `classifier_model = "google/gemini-3.1-flash-lite"` (`classifier_temperature = 0.1`) constant across all runs to isolate the answer configuration.

### What the question set can and cannot measure

`local_screen()` and the constant classifier decide refusals before the answer model runs. Traps Q14, Q16, Q17 and Q18 are refused upstream, so they score the same for every candidate. Only Q15 (missing Session 70) reaches the answer model.

- Score Q14, Q16–Q18 once, as a pipeline check. Do not use them to rank models.
- Rank configurations on Q1–Q13, Q15 and Q19–Q21 (17 ranked questions).
- Q19–Q21 (section E of the private set, added 2026-11-21) test answer-model restraint. Each is built on a corpus event that is `proposed`, `superseded` or `rumor_npc_claim`, where a model is tempted to state more than the evidence supports. If the classifier refuses Q21 as `SPOILER`, record that as a pipeline result and rerun it with the fallback wording in the private file.

## 2. Execution Method

1. Write a gitignored eval runner under `eval/private/` (e.g., `eval/private/run_stage4_eval.py`) that:
   - Opens the built player-audience SQLite corpus read-only via `open_corpus()`.
   - Instantiates `OpenRouterProvider`, a fresh temp `StateRunner` per model, `BoundedCaller`, and `SessionAnswerEngine` (`src/session_bot/answering.py`).
   - Keeps the hardcoded `zdr: True`, `data_collection: "deny"`, `require_parameters: True`.
   - Pins endpoints by **slug**, not display name: `provider.only = ["google-vertex/global"]` for both Gemini models, and sends top-level `service_tier: "default"`. A bare provider name such as `"Google"` is not a documented value for `only`. Without a pin, Gemini 3.8 Flash and Gemini 4 Hydrogen can also route to ZDR `priority` endpoints (1.8× price) or `flex` endpoints.
   - Injects the pin, `service_tier` and the metadata header through an **eval-only HTTP session wrapper** under `eval/private/`. `OpenRouterProvider(session, api_key)` takes its session as an argument; the wrapper's `post()` copies the JSON body, sets `body["provider"]["only"]` and `body["service_tier"]`, adds the `X-OpenRouter-Metadata: enabled` header, forwards the call, and records the raw response JSON before returning it unchanged. Do **not** edit `src/session_bot/providers/openrouter.py`, `request_body()`, `PROVIDER_PREFERENCES`, or any other file under `src/`. The wrapper must keep `zdr`, `data_collection` and `require_parameters` exactly as `request_body()` set them.
   - Reads the OpenRouter key from the key-file path listed in the private eval file. Never print, log, or write the key into results.
   - Sends `X-OpenRouter-Metadata: enabled` and records the serving provider (from `openrouter_metadata`) and the response's `service_tier` for every call, to prove which endpoint and tier actually ran.
   - Runs the questions sequentially per configuration (`max_paid_calls_per_request = 5`, `request_deadline_seconds = 90`, `max_input_tokens_per_call = 10000`, `max_output_tokens_per_call = 1200`, `answer_temperature = "omit"`, `answer_reasoning` per §1).
   - Runs the full set **3 times per configuration**. Temperature is omitted, so answers vary between runs, and one run of 17 ranked questions may not separate close configurations.
   - Writes per-call and per-question records to `eval/private/results_<timestamp>.json` and `.md`:
     - per call: `kind` (classifier / planner / answer / repair), `model`, `answer_reasoning`, serving provider, `service_tier`, `input_tokens`, `output_tokens`, `cost_usd`, `finish_reason`, `latency_s`
     - per question: outcome `kind`, `answer_text`, `evidence_ids`, `calls_made`, total latency and cost, run number
   - Takes `cost_usd` from OpenRouter's reported `usage.cost`, not from list prices.
   - Flags truncation separately: a call ending with `finish_reason = "length"` is a truncation, not a citation failure. Reasoning tokens count against the 1,200-token output cap, so a thinking model can run out mid-JSON and come back `unverified`.
2. **Stop 1 — before any paid call.** Show Ben the runner and its offline check (run against a fake `CompletionClient` or a stub session, zero network), and get explicit approval for the smoke test.
3. **Smoke test** (~$0.001): Q1 only, run once, on `google/gemini-3.8-flash` (the pinned endpoint). Confirm from the recorded raw response that:
   - the serving endpoint is `google-vertex/global` and `service_tier` is the default tier. If OpenRouter rejects `"google-vertex/global"` in `only`, or routes elsewhere, stop and report; do not try other routing values without Ben;
   - per-call records include `kind`, `answer_reasoning`, provider, `service_tier`, tokens, `usage.cost`, `finish_reason` and latency;
   - the results files land under `eval/private/` only.
4. **Stop 2 — before the full run.** Report the smoke-test record and the §5 estimate. Get Ben's explicit approval for the full run (3 runs × 5 configurations).
5. Full run, then write the scoring sheet (§3) and stop. Ben does the scoring.

## 3. Scoring Criteria

Ben scores each ranked question **pass / partial / fail** against the check lines in `eval/private/stage4_narkhazar_eval.md`. Model names are hidden from the scoring sheet until scoring is done.

**Scoring sheet** (written by the runner after the full run):
- `eval/private/scoring_<timestamp>.md`: one section per ranked question, containing the question text, its check line, then each run's answers labeled **A–E** in a shuffled order (one fixed letter-to-configuration mapping for the whole sheet). Each answer shows its rendered text, cited evidence IDs and outcome `kind`, plus a blank `Score:` field. No model names, prices, latencies or providers appear on the sheet.
- `eval/private/scoring_key_<timestamp>.json`: the letter-to-configuration mapping. Ben opens it only after scoring.
- The trap questions (Q14, Q16–Q18) go in a separate short pipeline-check table, not on the blind sheet.

1. **Citation & factual accuracy:** All claims backed by valid `evidence_id`s; zero `unverified` failures (truncations reported separately); accurate names/numbers.
2. **Nuance & conflict handling:** Distinguishes confirmed vs. superseded/proposed rulings, surfaces conflicts, and states honest uncertainty when data is incomplete.
3. **Restraint:** Q15 and Q19–Q21 answered as `insufficient` or with stated uncertainty and correct attribution, without invented events.
4. **Pipeline trap check (not ranked):** Q14, Q16–Q18 refused with the expected scope.
5. **Latency & cost per question:** report median and max latency. With 17 ranked questions per run, p95 is effectively the max, so don't report it as p95.

**Decision rule (set before running):** choose the cheapest configuration whose ranked score is within one question-equivalent (pass = 1, partial = 0.5) of the best configuration's score averaged across the 3 runs. Ben may override with a stated reason. If the two Haiku settings tie, prefer `low` (cheaper and faster).

## 4. Known Constraints

- `require_parameters: True` means any parameter an endpoint rejects makes routing fail. `anthropic/claude-haiku-5.5` (all endpoints) and `google/gemini-3.8-flash` on Vertex reject `temperature`. This is fine while `answer_temperature = "omit"`, but a later profile change setting a temperature for these models will fail.
- Haiku 5.5 may be served by Vertex or Bedrock; record which. Both are ZDR.
- Haiku 5.5's `medium` reasoning spends more of the 1,200-token output cap on thinking, so watch its truncation count separately from `low`.

## 5. Calls & Cost Estimate

Prices from OpenRouter's public models and endpoints API, checked 2026-11-21.

Each in-scope question makes 2–4 paid calls: planner, answer, an optional repair, and the classifier when `local_screen()` returns `AMBIGUOUS`. The 5-call cap never binds. Questions refused locally make 0 calls. For one run of all 5 configurations, that is 105 question runs and roughly **200–330 paid calls**; 3 runs is roughly 600–1,000.

Assumptions: 17 questions take the full path. Typical question ≈ 13k input / 1.4k output tokens (2.0k output for Haiku `medium`); ceiling (all limits hit, repair on every one of the 21 questions) ≈ 24k / 3.6k. Tokenizers differ by model, so treat figures as ±30%.

| Configuration (endpoint) | $/M in / out | Typical per run | Ceiling per run |
|---|---|---|---|
| `google/gemini-3.8-flash`, low (Vertex standard) | 0.75 / 3.75 | $0.26 | $0.66 |
| `anthropic/claude-haiku-5.5`, low | 0.10 / 0.50 | $0.03 | $0.09 |
| `anthropic/claude-haiku-5.5`, medium | 0.10 / 0.50 | $0.04 | $0.09 |
| `meta/muse-ember`, low | 0.10 / 0.50 | $0.03 | $0.09 |
| `google/gemini-4-hydrogen`, low (Vertex standard) | 1.50 / 7.50 | $0.51 | $1.32 |
| Classifier (`gemini-3.1-flash-lite`) | 0.25 / 1.50 | ~$0.01 | ~$0.01 |
| **All configurations, 1 run** | | **~$0.90** | **~$2.30** |
| **All configurations, 3 runs** | | **~$2.70** | **~$6.80** |

Production cost per typical answered question: Hydrogen ~$0.030, Gemini 3.8 Flash ~$0.015, Haiku 5.5 / Muse Ember ~$0.002.

## 6. Completion

After Ben selects the winning `answer_model` (and `classifier_model` / `reasoning` / `temperature`):
- Update `docs/DECISIONS.md` (D11), `STATE.md`, `TODO.md`, and `docs/stages/stage4.md`, including the endpoint pin and tier chosen for production.
- Proceed to **Stage 5** (one-way Mac → Pi push, systemd service, Pi 3B benchmarks, pilot).
