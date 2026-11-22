# Stage 4 — Session Q&A Engine (Offline Implementation & Verification)

Date: 2026-11-20  
Goal: Implement the offline Stage 4 Session Q&A Engine (`retrieval.py` Stage 4 extensions, `knowledge/formatting.py`, `scope.py`, `prompts.py`, `answering.py`, and `__main__.py` wiring) and verify it offline with zero paid API calls and zero live Discord calls (D4, D9–D11, D13, D15, D16).

## Files Created / Updated

- `src/session_bot/knowledge/retrieval.py` — extended `SessionSummaryRow` with `stopping_point`, extended `list_sessions(limit?, after_session?, before_session?)`, extended `search_summaries(session_from?, session_to?, session_num?)`, extended `search_transcript(speaker?)`, added `get_evidence_by_ids()` (`EvidenceRecords`), added `get_session_warnings()`, and added deterministic `first_pass_scan()` (`FirstPassResult`, `ExhaustiveScan`) for entity/ASR-alias resolution, session number/range/latest parsing, campaign-state cues, and exhaustive intent scans with session coverage metadata.
- `src/session_bot/knowledge/formatting.py` — implemented `escape_mentions()` (`@everyone`, `@here`, `<@` zero-width-space escaping), `recap_jump_url()`, `session_label()`, `format_source_citation()`, and `format_sources_block()` purely from trusted SQLite metadata.
- `src/session_bot/scope.py` — implemented `Scope` (`ALLOW`, `DENY`, `GENERIC_RULES`, `SPOILER`, `CLARIFY`, `AMBIGUOUS`), free `local_screen()`, `CLASSIFIER_SCHEMA`, `CLASSIFIER_OUTPUT_TOKENS = 60`, and fail-closed `classifier_decision()`.
- `src/session_bot/prompts.py` — implemented `classifier_system()`, `planner_system()`, and `answer_system()` marking user questions, conversation history, and retrieved corpus entries as untrusted data.
- `src/session_bot/answering.py` — implemented `ANSWER_SCHEMA`, `Models`, `EvidenceItem`, `EvidencePacket` (automatic `evidence_segment_ids` hydration, `overlaps_gap` warning hydration, `CARRIED_EVIDENCE = 8` branch reload, token budgeting with repair headroom), 8-tool `tool_specs()` capped at `PLANNER_TOOL_OPS = 6`, `validate_citations()`, 1-call bounded repair, `render_answer()`, and `SessionAnswerEngine` using a single-worker `ThreadPoolExecutor` for SQLite queries.
- `src/session_bot/__main__.py` — wired `SessionAnswerEngine` into `serve()` when OpenRouter key and verified player-audience corpus are present, closing the executor cleanly on shutdown.
- `tests/test_stage4_retrieval_and_formatting.py` — 6 tests covering `list_sessions` range/limit/`stopping_point`, `search_summaries` ranges, `search_transcript` speaker filtering, `get_evidence_by_ids` (including scenes), `first_pass_scan` (including discrete session lists and unnumbered session coverage), and `formatting.py`.
- `tests/test_scope.py` — 20 parametrized cases covering `local_screen` (prompt injection, spoilers, house rules/table rulings, entities, generic rules, follow-ups, ambiguous) and fail-closed `classifier_decision`.
- `tests/test_answering.py` — 28 test cases covering local refusals, classifier routing, segment hydration, exhaustive house-rule scans + gap warnings, campaign state / stopping point, 6-tool cap + malformed tool handling, token budget cap (including dense repair replies and bounded `fix` prompts), branch carry-over (including scene/`CAMPAIGN-STATE` reload, isolation from ancestor session ranges/exhaustive scans, and abuse blocking), overview scene full-evidence rendering, citation validation/repair + call limit, uncited prose suppression, mention escaping, out-of-scope model refusal, reasoning/temperature forwarding, spoiler isolation, and end-to-end `Pipeline` integration (429 retry, restart deduplication, branching).
- `tests/test_run.py` — added `test_serve_wires_session_answer_engine_when_corpus_is_present`.
- `scripts/redgreen.py` — added mutations `m149`–`m184` covering all 55 new Stage 4 test cases.

## Verification (Automated / Network-Free)

- `uv run --offline pytest -q` — 230 passed (175 Stage 1–3 + 55 Stage 4, network-free).
- `uv run --offline ruff check` — 0 issues.
- `uv run --offline mypy` — 0 issues (`strict = true`, 52 files).
- `uv run --offline python scripts/redgreen.py` on Stage 4 test cases (`m149`–`m184`) — all verified red under targeted mutation and green on unmodified code (including `m178`–`m184` for the Stage 4 review fixes).

## Paid Model Comparison Eval (2026-11-21)

- Ran per [stage4-eval-plan.md](../stages/stage4-eval-plan.md): 21 Narkhazar questions × 5 answer configurations × 3 runs at 1,200/10,000 tokens per call, then a rerun of the 7 truncation-affected questions at 2,500/11,950. 722 paid calls, `$2.5507` total. DeepSeek was dropped before the run.
- Result: Muse Ember and Gemini 4 Hydrogen tied at 14.83/17 (Claude-graded, blind); Ben chose `meta/muse-ember` with the 2,500 cap (D17). Full write-up with every answer: [stage4-eval-results.md](../stages/stage4-eval-results.md).
- Applied D17 to `config/examples/profile.example.toml` (answer model, 2,500/11,950 limits). Three tests that hard-coded the old 1,200/10,000 limits now read them from the example profile: `tests/test_bounded.py::test_refused_calls_never_reach_the_provider_or_ledger[output-token-cap|input-token-cap]` and `tests/test_answering.py::test_reasoning_effort_and_per_model_temperatures_are_forwarded`. `uv run --offline pytest` 230 passed, ruff and mypy clean; `scripts/redgreen.py tests/test_bounded.py tests/test_answering.py` — all red under mutations (m95, m96, m176) and green unmodified.

## Live / Paid Checks Not Run

- Stage 3 live Discord `--test-answers` dry-run (`$0` paid calls) — since verified; see [stage3.md](stage3.md).
- Stage 5 Raspberry Pi 3B deployment and memory/latency benchmarks.

## Next Step

1. Proceed to Stage 5. Optional eval follow-ups are in [TODO.md](../../TODO.md).
