# State — Read First

Updated: 2026-11-21, America/New_York.

## Current Stage

**Stage 4 (Session Q&A Engine) complete: offline implementation verified and paid model comparison eval run; production answer model chosen (D17). Stage 3 live `--test-answers` dry-run verified (coexistence deferred).**

The Stage 4 paid model comparison eval ran on 2026-11-21 ([results](docs/stages/stage4-eval-results.md)); Ben chose `meta/muse-ember` with a 2,500-token output cap (D17). Same-channel coexistence with `discord_rpg_rules_bot` was deferred by Ben until needed / Stage 5. Sibling repositories (`discord_rpg_rules_bot` and `discord_rpg_transcription`) remain untouched.

## Confirmed Decisions (2026-11-18)

Recorded in [docs/DECISIONS.md](docs/DECISIONS.md) (D1–D16). Added 2026-11-21: D17 (production answer model `meta/muse-ember`, `max_output_tokens_per_call = 2500`, `max_input_tokens_per_call = 11950`) and D18 (Stage 4 eval artifacts, including campaign content, committed by Ben's request; never push to a public remote).

## Changes in Stage 4 (Offline)

See [docs/stages/stage4.md](docs/stages/stage4.md) for the full inventory:
- Extended `src/session_bot/knowledge/retrieval.py`: `SessionSummaryRow.stopping_point`, `list_sessions(limit, after_session, before_session)`, `search_summaries(session_from, session_to)`, `search_transcript(speaker)`, `get_evidence_by_ids()`, `get_session_warnings()`, and `first_pass_scan()` with entity/ASR-alias resolution, session/range/latest parsing, and exhaustive-intent scans with session coverage metadata.
- Added `src/session_bot/knowledge/formatting.py`: ping-safe `escape_mentions()`, trusted SQLite `Sources` formatting, and optional `<https://discord.com/channels/...>` recap jump links.
- Added `src/session_bot/scope.py`, `src/session_bot/prompts.py`, and `src/session_bot/answering.py`: session + table-ruling scope gate, untrusted-data prompt templates, 8-tool 1-round planner (capped at 6 tool calls), automatic segment & gap-warning hydration, branch carry-over reload, token budgeting with repair headroom, citation validation + 1-call repair, and `SessionAnswerEngine` wired into `src/session_bot/__main__.py`.
- Added 55 network-free Stage 4 tests across `tests/test_stage4_retrieval_and_formatting.py`, `tests/test_scope.py`, `tests/test_answering.py`, and `tests/test_run.py`, plus `scripts/redgreen.py` mutations `m149`–`m184`.

## Checks Run

- `uv run --offline pytest -q` — 230 passed (175 Stage 1–3 + 55 Stage 4, network-free).
- `uv run --offline ruff check` — 0 errors.
- `uv run --offline mypy` — 0 errors (`strict = true`, 52 files).
- `uv run --offline python scripts/redgreen.py` on all Stage 4 test cases (`m149`–`m184`) — all verified red under targeted mutation and green on unmodified code.

## Live Checks Verified & Not Run

- **Verified (2026-11-21):** Live Discord `--test-answers` dry-run (`$0` paid calls) — `@bot` mention handling with Message Content Intent OFF, role gate + D7 deny reply (`"get rekt bitch"`), reply branching, 3-part `long test` split sends, and `help` output.
- **Deferred (Ben, 2026-11-21):** Same-channel coexistence with `discord_rpg_rules_bot` (deferred until needed / Stage 5).
- **Provider-tested (2026-11-21):** Stage 4 paid model comparison eval — 21 Narkhazar questions (17 ranked) × 5 answer configurations × 3 runs, plus a 2,500-cap rerun of 7 questions; 722 paid calls, `$2.5507` total. Ranked answers graded blind by Claude (not yet by Ben). Final scores /17: Muse Ember 14.83, Gemini 4 Hydrogen 14.83, Gemini 3.8 Flash 14.17, Haiku 5.5 medium 12.83, Haiku 5.5 low 12.33. All 60 trap answers refused. Details and every answer: [docs/stages/stage4-eval-results.md](docs/stages/stage4-eval-results.md); artifacts in `eval/stage4-2026-11-21/`.
- **Not run:** Raspberry Pi 3B deployment and memory/latency benchmarks (Stage 5).

## Blockers / Open Decisions

- None blocking. Ben's real deployment profile (outside the repo) still needs `answer_model = "meta/muse-ember"` and the D17 token limits before live use.

## Next Concrete Action

Proceed to Stage 5 (one-way Mac → Pi push, systemd service, Pi 3B benchmarks, pilot). Optional retrieval follow-ups from the eval are listed in [TODO.md](TODO.md).
