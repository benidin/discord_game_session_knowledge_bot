# State — Read First

Updated: 2026-11-21, America/New_York.

## Current Stage

**Stage 4 (Session Q&A Engine) offline implementation & verification complete; Stage 3 live `--test-answers` dry-run verified (coexistence deferred).**

The Stage 4 paid model comparison eval remains open in [TODO.md](TODO.md). Same-channel coexistence with `discord_rpg_rules_bot` was deferred by Ben until needed / Stage 5. Sibling repositories (`discord_rpg_rules_bot` and `discord_rpg_transcription`) remain untouched.

## Confirmed Decisions (2026-11-18)

Recorded in [docs/DECISIONS.md](docs/DECISIONS.md) (D1–D16). No new decisions added in Stage 4 offline work.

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
- **Not run:** Stage 4 paid model comparison eval (~15–20 real Narkhazar questions on Sessions 73–79 comparing `google/gemini-3.8-flash` baseline vs. `anthropic/claude-haiku-5.5`, `meta/muse-ember`, `deepseek/deepseek-v4.1-flash` [Google provider only], and `google/gemini-4-hydrogen`; Narkhazar corpus built 2026-11-21 at `$1.9881` ingest cost).
- **Not run:** Raspberry Pi 3B deployment and memory/latency benchmarks (Stage 5).

## Blockers / Open Decisions

- None blocking offline Stage 4 completion; paid model comparison eval awaits Ben's live OpenRouter run authorization.

## Next Concrete Action

Run the Ben-approved Stage 4 paid model comparison eval (~15–20 real questions) before finalizing production models in `docs/DECISIONS.md` and proceeding to Stage 5.
