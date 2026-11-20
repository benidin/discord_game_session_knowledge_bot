# State — Read First

Updated: 2026-11-20, America/New_York.

## Current Stage

**Stage 3 (Bot Foundation & Discord Plumbing) offline implementation, hardening & verification complete**
on branch `stage/stage3`.

Live Discord `--test-answers` dry-run remains open before closing Stage 3 live acceptance. Both
sibling repositories (`discord_rpg_rules_bot` and `discord_rpg_transcription`) remain untouched.

## Confirmed Decisions (2026-11-18)

Recorded in [docs/DECISIONS.md](docs/DECISIONS.md) (D1–D16). No new decisions added in Stage 3.

## Changes in Stage 3

See [docs/stages/stage3.md](docs/stages/stage3.md) for the full inventory:
- Added `session-kb-admin` script entrypoint to `pyproject.toml` and added
  `config/examples/profile.example.toml` (fake IDs/hashes, `paid_enabled = false`).
- Implemented strict profile validation (`src/session_bot/config.py`), `$CREDENTIALS_DIRECTORY`
  secret loader (`credentials.py`), 2-calendar-month UTC retention (`retention.py`), ID-only
  mention/role gate (`gate.py`), bounded queue/cooldowns (`admission.py`), durable SQLite state
  store + worker thread (`state.py`), OpenRouter `/api/v1/key` usage parser/service (`usage.py`,
  `providers/openrouter.py`), `BoundedCaller` (`bounded.py`), request pipeline (`pipeline.py`),
  cacheless minimal-intent Discord adapter (`discord_transport.py`), `--test-answers` dry-run
  mode (`testmode.py`), operator CLI (`admin.py`), and `python -m session_bot` entrypoint
  (`__main__.py`).
- Added 119 network-free tests across 11 new test files (including recursive static source check
  for `.history()`, `fetch_message`, `.resolved`, and broad intents) and matching `redgreen.py`
  mutations (`m55`–`m148`).
- Stage 3 hardening fixes:
  - Extended rolling conversation expiry renewal in `StateStore.record_posted(..., renew=True)` to
    linked `audit_records` and `reports`, and updated `record_audit()` / `add_report()` to inherit
    `MAX(c.expires_at, _ts(conversation_expiry(now)))` when linked to a conversation.
  - Updated `StateStore.purge_expired_audit()` (returning `PurgeResult`) and `session-kb-admin
    purge-expired` to delete expired `conversations` (cascading to `turns` / `output_messages`)
    and wire `Profile.metadata_retention_days` (`[retention] metadata_days`) to purge terminal
    `invocations` and their `attempts`.
  - Enforced `PRAGMA cache_size = -4000` (~4 MiB page cache cap) in `StateStore.open()`.
  - Awaited the cancelled `keep_typing()` task on teardown in `DiscordSender.typing()`.

## Checks Run

- `uv run --offline pytest` — 175 passed (56 Stage 1–2 + 119 Stage 3, network-free).
- `uv run --offline ruff check` — 0 errors.
- `uv run --offline mypy` — 0 errors (`strict = true`, 45 source files).
- `uv run --offline python scripts/redgreen.py` — 170 initial tests verified via `--all`, and the
  6 new/changed hardening tests verified red (`m90`, `m142`–`m148`) then green.

## Live Checks Not Run

- Live Discord `--test-answers` dry-run (`@bot` mention rules, D7/D15 static deny reply, reply
  branching, split sends, coexistence with `discord_rpg_rules_bot`).
- Stage 4 Q&A engine & model comparison eval (15–20 real Q&A questions).
- Raspberry Pi 3B deployment and memory/latency benchmarks (Stage 5).

## Blockers / Open Decisions

- None blocking Stage 3 live dry-run or Stage 4.

## Next Concrete Action

Run the live Discord `--test-answers` dry-run (`$0` paid calls) on `stage/stage3`,
and begin **Stage 4** (`scope.py`, `prompts.py`, `answering.py`, `knowledge/formatting.py`).
