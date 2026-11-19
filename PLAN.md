# Implementation Plan

Status: **Stage 2 offline implementation complete (awaiting Ben-approved real-session extraction check); Stage 3 next.** Accepted decisions are recorded in [docs/DECISIONS.md](docs/DECISIONS.md). See [STATE.md](STATE.md) for current progress and evidence.

## Intended Result

An authorized player writes `@ChronicleBot What did the Kobolds promise us for clearing the Orcs?` or `@ChronicleBot How did we house-rule hero points?` in a configured Discord channel. The bot runs deterministic local SQLite retrieval plus a bounded 1-round planner over a layered campaign knowledge archive (entities & ASR aliases, structured scenes/events/table rulings, allowlisted player summaries, and timestamped transcript passages), generates a concise cited answer via OpenRouter ZDR, validates every citation against retrieved evidence, and replies ping-free in Discord. Follow-up replies with `@bot` continue that conversation branch.

The transcription app stays on Ben's MacBook; the bot runs on his Raspberry Pi 3B alongside `discord_rpg_rules_bot`. Updates move strictly **one-way Mac → Pi** (the Pi never accesses the MacBook). One codebase supports multiple campaigns via separate profiles, bot accounts, credentials, corpora, state databases, and systemd services.

## Stages and Completion Gates

| Stage | Deliverable | Gate / Evidence |
| --- | --- | --- |
| **0: Planning** | Local Git repo, `AGENTS.md`, `PLAN.md`, `STATE.md`, `TODO.md`, `docs/DECISIONS.md`, `docs/ARCHITECTURE.md`, `docs/PRIVACY.md`, `docs/RUNBOOK.md`. | All material decisions confirmed by Ben; recommendations separated from accepted requirements; ignore rules cover secrets, transcripts, sidecars, and corpora. |
| **1: Read-Only Importer & Deterministic SQLite Archive (Mac)** | `pyproject.toml`/`uv.lock`, `scripts/redgreen.py`, `campaign.toml` parser, read-only importer for `discord_rpg_transcription` (`manifest.json`, `events.jsonl`, OBS track, allowlisted player summaries, `discord-posts.json`), SQLite schema + dual FTS5 (`porter` + `trigram`) + SHA-256 manifest, out-of-order backfill support, local CLI search. | Network-free `pytest`, `ruff`, `mypy --strict`, `redgreen.py` pass; audience test proves GM-style summaries are rejected/excluded; read-only test on real session folders returns exact timestamped hits and transcript windows with zero LLM calls. |
| **2: Incremental Event, Ruling & Entity Extractor ("The Map", Mac)** | Offline OpenRouter ZDR extractor (swappable model) producing per-session JSON sidecars (`scenes`, `events`, `table_rulings`, `entities` + ASR `aliases`, incremental `campaign_snapshot`), deterministic evidence-ID validation, focused review checklist, non-destructive `overrides.toml`, and out-of-order backfill rebuilds. | Validator rejects missing/unknown segment IDs; offline unit tests pass; small Ben-approved extraction on 1–3 real sessions builds cleanly and answers a 10–15 question benchmark (including the Session 73 questions) directly from archive operations. |
| **3: Bot Foundation & Discord Plumbing** | Port and adapt from `discord_rpg_rules_bot`: strict TOML profiles, `$CREDENTIALS_DIRECTORY`, minimal-intent `discord_transport` (Message Content Intent OFF, static no-history test), `gate`, `admission`, `state` (dedup, restart recovery, branching CTE, rolling 2-month TTL), `bounded`, `openrouter` ZDR client, `usage`, `admin` CLI, `--test-answers`. | Full offline suite passes (`pytest`, `ruff`, `mypy --strict`, `redgreen.py`); live Discord dry-run (`--test-answers`, $0 paid calls) verifies `@bot` mention rules, role gate + D15 reply, reply branching, split sends, and zero collision when sharing a channel with the rules bot. |
| **4: Session Q&A Engine & Model Eval** | Session-tuned `scope.py` (allows campaign history + house rules/table rulings; rejects generic rulebook questions, general chat, and future adventure spoilers), deterministic first-pass + exhaustive-query handler, 1-round bounded planner over campaign SQLite tools, cited JSON answer + validator/repair, Discord output formatting with optional recap jump links. | Offline abuse/retry/restart/spoiler-isolation suite passes; Ben-approved small paid eval (~15–20 real questions) comparing candidate Google ZDR models (e.g., `gemini-3.8-flash` vs newer releases) for citation accuracy, confirmed-vs-proposed distinction, uncertainty refusals, latency, and cost. |
| **5: One-Way Mac → Pi Push, Coexistence & Pilot** | Systemd template (`discord-session-kb@<campaign>`), Mac-side one-way push CLI (`session-kb push`) + Pi-side verify/atomic-swap (`session-kb-admin activate`), combined Pi 3B load & memory measurement alongside `discord_rpg_rules_bot`, single-campaign pilot, documented hook contract for an optional future button in `RPG Manager.app`. | Pi has zero network/SSH credentials to Mac; combined Pi `MemAvailable >= 200 MiB` under load; warm retrieval p95 `<2 s`; reboot/reconnect/corpus-swap/rollback verified; pilot approved before adding a second campaign profile. |
| **6: Deferred Enhancements (Only If Needed)** | Optional push button integration in `discord_rpg_transcription` (`RPG Manager.app`), second campaign service, older audio backfill workflow once transcribed, or hybrid semantic retrieval only if measured query misses justify it. | Triggered explicitly by Ben based on real pilot usage and measured gaps. |

## Planned Repository Structure

```text
discord_game_session_knowledge_bot/
├── AGENTS.md / PLAN.md / STATE.md / TODO.md / README.md
├── pyproject.toml / uv.lock
├── docs/
│   ├── ARCHITECTURE.md
│   ├── DECISIONS.md
│   ├── PRIVACY.md
│   ├── RUNBOOK.md
│   └── stages/
├── config/examples/
│   ├── campaign.example.toml         # Mac-side campaign ingest config (fake paths/names)
│   └── profile.example.toml          # Pi-side bot profile (fake IDs/hashes)
├── src/session_bot/
│   ├── __main__.py                   # Bot runtime entrypoint (--profile, --test-answers)
│   ├── admin.py                      # Local operator CLI (validate, activate, forget, audit, purge)
│   ├── config.py                     # Strict TOML profile validation
│   ├── credentials.py                # $CREDENTIALS_DIRECTORY secret loader
│   ├── discord_transport.py          # Minimal-intent client, safe splits, typing, role recheck
│   ├── gate.py                       # ID-only guild/channel/role/mention gate
│   ├── admission.py                  # Semaphore, bounded queue, cooldowns, static limiter
│   ├── state.py                      # Durable dedup, attempt ledger, branching graph, audit
│   ├── retention.py                  # Rolling 2-calendar-month UTC arithmetic
│   ├── bounded.py                    # Paid-call boundary (deadline, token/call caps, 429 retry)
│   ├── usage.py                      # OpenRouter GET /api/v1/key cached formatter
│   ├── pipeline.py                   # End-to-end request orchestration
│   ├── testmode.py                   # Zero-cost --test-answers plumbing mode
│   ├── providers/openrouter.py       # Hardcoded-ZDR async OpenRouter client
│   ├── scope.py                      # Local screen + Flash-Lite session/ruling scope gate
│   ├── prompts.py                    # Planner, answer, repair, and scope prompts
│   ├── answering.py                  # First-pass, 1-round planner, packet builder, citation validator
│   ├── knowledge/
│   │   ├── corpus.py                 # Read-only SQLite opener, SHA-256 & audience manifest checks
│   │   ├── retrieval.py              # Entity/alias, event, ruling, summary, transcript & exhaustive queries
│   │   └── formatting.py             # Session/timestamp citations + optional recap jump links
│   └── ingest/
│       ├── __main__.py               # Mac-side CLI: ingest, build, inspect, push
│       ├── transcription_reader.py   # Read-only reader for discord_rpg_transcription folders
│       ├── extractor.py              # Incremental ZDR event/scene/ruling/entity extraction
│       ├── overrides.py              # campaign.toml & overrides.toml (PCs, aliases, fixes)
│       ├── builder.py                # Deterministic SQLite + FTS5 + SHA-256 manifest builder
│       └── push.py                   # One-way Mac → Pi SSH/rsync corpus push
├── scripts/redgreen.py
├── deploy/systemd/                   # Added in Stage 5
├── tests/                            # Network-free unit tests + synthetic multi-session fixtures
└── eval/                             # Curated campaign Q&A cases (real eval inputs gitignored)
```

## Out of Scope Initially

- Modifying `discord_rpg_transcription` or `discord_rpg_rules_bot`.
- Transcribing older raw audio recordings (handled separately when Ben is ready; schema is backfill-ready).
- GM-facing / private-GM knowledge base or spoiler-bearing adventure queries.
- Direct Pi access to the MacBook.
- Vector databases, local LLM inference on the Pi, Docker, Redis, Postgres, web servers, DMs, general chat, or autonomous Discord posting.

## Definition of Done

One campaign's session knowledge bot runs reliably on Ben's Pi 3B alongside `discord_rpg_rules_bot`, answering player questions about past session events and table rulings with verified session/timestamp citations, strict spoiler isolation, one-way Mac → Pi corpus updates, and measured Pi memory/latency headroom — ready to add a second campaign profile from the same release whenever desired.
