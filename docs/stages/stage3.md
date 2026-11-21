# Stage 3 — Bot Foundation & Discord Plumbing

Date: 2026-11-20  
Branch: `stage/stage3`

## Goal

Port and adapt the bounded Discord bot runtime, state store, admission control, credential
loader, OpenRouter key-usage lookup, operator admin CLI, and `--test-answers` dry-run
plumbing from `discord_rpg_rules_bot` (D2, D3, D7–D13, D16), verified offline with full
network-free unit/integration tests and red/green mutation checks.

## Files Created / Updated

- `pyproject.toml` — added `session-kb-admin = "session_bot.admin:main"` script entrypoint.
- `config/examples/profile.example.toml` — example campaign bot profile with fake IDs/hashes,
  `paid_enabled = false`, `[corpus]` (`corpus_path`, `corpus_sha256`), `max_paid_calls_per_request = 5`,
  and `[audit] enabled = true`.
- `src/session_bot/config.py` — strict TOML `Profile` / `WorkLimits` parser (`SCHEMA_VERSION = 1`),
  rejecting missing/unknown keys, `@everyone` (`guild_id` in `role_ids`), relative paths, shared
  or inline credentials, invalid model IDs/temperatures/reasoning, and unsafe `min_seconds_to_dispatch`.
- `src/session_bot/credentials.py` — `read_credential()` reading `$CREDENTIALS_DIRECTORY/<name>`,
  rejecting missing/empty/whitespace/control-character secrets without revealing secret values.
- `src/session_bot/retention.py` — `conversation_expiry()` implementing rolling 2-calendar-month
  UTC retention with month-end clamping (D9).
- `src/session_bot/gate.py` — `IncomingMessage`, `GateDecision`, `gate()`, and `question_text()`,
  enforcing bot/webhook/self/DM/guild/channel/mention filtering and D7 `UNAUTHORIZED_REPLY`
  (`"get rekt bitch"`).
- `src/session_bot/admission.py` — `Admission` semaphore/queue/per-user cooldown/expiry and
  `StaticReplyLimiter`.
- `src/session_bot/state.py` — `StateStore` (`PRAGMA cache_size = -4000`) and single-thread
  `StateRunner` (`SCHEMA_VERSION = 1`), covering durable message deduplication (`invocations`),
  pre-dispatch `attempts` ledger, `recover_after_restart()`, branching conversation `turns` +
  recursive CTE `branch()`, `output_messages`, rolling expiry renewal across `conversations`,
  linked `audit_records`, and `reports`, `forget_conversation()`, `audit_records`, `reports`, and
  `purge_expired_audit()` (`PurgeResult`, cascading expired conversations and `metadata_retention_days`
  terminal invocation/attempt cleanup).
- `src/session_bot/usage.py` — allowlisted `parse_key_response()` and `format_usage()` using
  Discord `<t:...:f>` timestamps and campaign-scoped wording without revealing key labels.
- `src/session_bot/providers/openrouter.py` — added `USAGE_CACHE_SECONDS = 60` and
  `KeyUsageService` (`GET /api/v1/key`, 60 s cache, `UsageUnavailable` on failure).
- `src/session_bot/bounded.py` — `BoundedCaller` and `estimate_input_tokens()` reusing Stage 2's
  `CompletionRequest`/`CompletionResponse`/`CompletionClient`/`ProviderError` types directly,
  enforcing `paid_enabled`, deadline margin, token/call caps, durable attempt recording, and
  single bounded 429 retry.
- `src/session_bot/pipeline.py` — `Pipeline`, `Services`, `AnswerRequest`, `AnswerResult`
  (`is_session_answer`), `AuditInfo`, `PartialSend`, `help_text()`, zero-LLM `usage`/`help`/`report`
  commands, dual role recheck, billing-refusal pause/resume, typing indicator lifecycle, and
  audit logging.
- `src/session_bot/discord_transport.py` — `SessionBotClient` (`guilds` + `guild_messages` intents
  only, zero message/member caches, `AllowedMentions.none()`), `to_incoming()` (same-channel
  default references only), `split_message()`, `DiscordSender` (including awaiting cancelled
  typing task teardown), `RoleChecker`, and content-free `on_error` logging.
- `src/session_bot/testmode.py` — `stage3_answerer()` for `--test-answers` dry-run verification
  (including `long test` multi-part splitting) with zero corpus or LLM calls.
- `src/session_bot/admin.py` — `session-kb-admin` CLI (`validate`, `forget [--yes]`, `audit`,
  `purge-expired` passing `profile.metadata_retention_days`).
- `src/session_bot/__main__.py` — `python -m session_bot --profile PATH [--test-answers]`
  entrypoint validating credentials and read-only player-audience corpus (`open_corpus()` with
  SHA-256, `campaign_id`, and `audience == "player"` checks) before connecting to Discord.
- `tests/` — added `tests/__init__.py`, `tests/fakes.py`, and 119 new network-free tests across
  `test_profile_config.py`, `test_gate.py`, `test_admission.py`, `test_retention.py`,
  `test_state.py`, `test_bounded.py`, `test_usage.py`, `test_transport.py` (including recursive
  `src/session_bot/**/*.py` static check for history/fetch/broad intents), `test_pipeline.py`,
  `test_admin.py`, and `test_run.py`.
- `scripts/redgreen.py` — added mutations `m55`–`m148` covering all 119 new Stage 3 tests and
  updated `m34` / `m41` anchors for uniqueness.

## Verification (Automated / Network-Free)

- `uv run --offline pytest`: 175 passed (56 Stage 1–2 + 119 Stage 3, network-free).
- `uv run --offline ruff check`: 0 issues.
- `uv run --offline mypy`: 0 issues (`mypy --strict`, 45 source files).
- `uv run --offline python scripts/redgreen.py --all` (initial 170 tests) + targeted
  `uv run --offline python scripts/redgreen.py ...` on the 6 new/changed hardening tests
  (`m90`, `m142`–`m148`): all verified red under targeted mutation and green on unmodified code.

## Live Checks Verified & Deferred

- **Verified (2026-11-21, `--test-answers`, `$0` paid calls):**
  - `@bot` mention delivery with Message Content Intent OFF (`@ChronicleBot hello` → Stage 3 test reply).
  - Role gate + D7 deny reply (`"get rekt bitch"` when missing an allowed role).
  - Reply branching (`follow up` reply to a bot answer).
  - Multi-part split sends (`long test` split across 3 messages on paragraph boundaries).
  - `@bot help` static command output.
- **Deferred (Ben, 2026-11-21):** Clean same-channel coexistence with `discord_rpg_rules_bot` (deferred until needed / Stage 5).
- **Not run (later stages):** Stage 4 Q&A engine & model comparison eval; Stage 5 Raspberry Pi 3B deployment & benchmarks.

## Next Step

1. Proceed to **Stage 4** live paid model comparison eval (~15–20 real campaign questions) and finalize production models in `docs/DECISIONS.md`.
