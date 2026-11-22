# Architecture

Technical design for the accepted decisions in [decisions.md](decisions.md). Stages 1–4 are implemented and verified offline; Stage 3 live dry-run, Stage 4 paid model eval, and Stage 5 deployment remain.

The original Stages 0–6 roadmap, planned repository layout, out-of-scope list and definition of done are in [archive/PLAN.md](archive/PLAN.md), archived during the move to project-template because parts of it are out of date. Open phases and their "Done when" lines are in [TODO.md](../TODO.md). Finished stage notes are in [archive/](archive/); the Stage 4 eval plan and results stay in [stages/](stages/).

## 1. Topology: One Codebase, Isolated Per-Campaign Services, One-Way Mac → Pi Push

Each campaign served by the bot gets its own immutable TOML profile, Discord bot application/token, dedicated capped OpenRouter key, read-only SQLite campaign corpus, writable SQLite state database, and systemd service instance (`discord-session-kb@<campaign>`). Because activation requires an explicit mention of that bot's `bot_user_id`, the session bot can run in its own channel or share a channel with `discord_rpg_rules_bot` without mention collisions.

Transcription and corpus building happen on Ben's MacBook; serving Discord happens on the Raspberry Pi. **The Pi never initiates connections to or holds credentials for the MacBook.**

```mermaid
flowchart TD
    subgraph Mac ["MacBook (Build & One-Way Push)"]
        TR["discord_rpg_transcription<br/>(read-only session folders)"]
        CFG["campaign.toml & overrides.toml<br/>(PCs, style allowlist, fixes)"]
        EXT["Incremental ZDR Extractor<br/>(new/changed/backfilled sessions)"]
        SC["Extracted Sidecars (JSON)<br/>(gitignored local cache)"]
        BLD["Deterministic SQLite Builder<br/>(FTS5 + player-audience check + SHA-256)"]
        PUSH["session-kb push<br/>(CLI now · optional RPG Manager button later)"]
        TR --> EXT --> SC --> BLD
        CFG --> EXT
        CFG --> BLD
        TR --> BLD
        BLD --> PUSH
    end

    subgraph Pi ["Raspberry Pi 3B (Zero Access to Mac)"]
        DROP["Incoming Drop +<br/>session-kb-admin activate<br/>(SHA-256 & audience verify, atomic swap)"]
        CORPUS[("Read-Only Campaign SQLite<br/>(?mode=ro&immutable=1)")]
        GW["Discord Gateway<br/>(guilds + guild_messages only)"]
        PIPE["Bounded Request Pipeline<br/>(gate, dedup, role recheck, queue,<br/>OpenRouter ZDR, 1-round planner)"]
        STATE[("Per-Profile State SQLite<br/>(branches, attempts, audit)")]
        DROP --> CORPUS
        GW --> PIPE
        PIPE <--> CORPUS
        PIPE <--> STATE
        PIPE --> GW
    end

    PUSH -- "One-way SSH/rsync" --> DROP
```

## 2. Read-Only Input Contract (`discord_rpg_transcription`)

The Mac-side importer reads a game's `<captureRoot>` folder strictly read-only and never modifies source audio, manifests, transcripts, or summaries:

- `<captureRoot>/session-*/manifest.json`: `sessionId`, `startedAtUtc`, `endedAtUtc`, `participants` (`participantId`, `discordUserId`, `displayName`), and capture warnings. Raw `.wav`/`.opuspack` files are ignored.
- `transcription/events.jsonl`, `transcription/report.json`, `transcription/jobs.json`: finalized transcript lines (`type == "transcript"`, `isFinal != false`, belonging to `complete` jobs' `run_id`s), deduplicated and sorted by `startUs`, plus warnings (`skipped`, `warning`, `trimmed-audio`).
- `attachments/obs.json` + nested `attachments/obs/obs-<uuid>/transcription/events.jsonl`: optional OBS fallback transcript stored with `source_kind = "obs"` and explicit unknown-speaker attribution.
- `summaries/extended/run-*/`: selects the latest `state == "completed"` run per **allowlisted** `styleID` (preferring `edited.md` over `generated.md`), plus `run.json` (`sourceHash`, `styleID`, `styleName`, `namesDescription`), `input.jsonl` (pre-normalized `PreparedSummaryTranscript` segments & warnings), and `discord-posts.json` (`channelID`, first `messageID` for trusted Discord jump links).
- `<captureRoot>/campaign-names.json`: read **offline only** as a spelling-normalization hint during extraction. Never inserted directly into the runtime corpus as searchable facts or unvisited entities.

### Verified `discord_rpg_transcription` Format Quirks (Reference Only)

Cross-language source contracts live in `/Users/ben/Personal_Projects/discord_rpg_transcription/src/model.ts`, `Sources/RPGManagerCore/SessionContracts.swift`, `SummaryStore.swift`, `SummaryTranscriptBuilder.swift`, `SessionDiscovery.swift`, `OBSAttachment.swift`, and `DiscordPosting.swift` (with golden fixtures in `test/fixtures/contracts/`):

- **Casing split**: `manifest.json` and `transcription/events.jsonl` use **camelCase** (`sessionId`, `startedAtUtc`, `participantId`, `startUs`, `endUs`, `isFinal`, `runId`); `transcription/jobs.json` and `transcription/report.json` use **snake_case** (`job_id`, `run_id`, `canonical_transcript_path`).
- **All summary styles live under `summaries/extended/run-<uuid>/`**: the `extended/` folder name is historical. Legacy `run.json` files without `styleID` resolve to `"deep-session-notes"`.
- **`input.jsonl` is a single pretty-printed JSON object** (`PreparedSummaryTranscript`), not line-delimited JSON, despite its `.jsonl` extension.
- **Session discovery & numbering**: any direct child folder of `<captureRoot>` containing `manifest.json` is a session. Session numbers are not persisted in `manifest.json`; `SessionNumberDetector` scans the first 20 minutes (`1_200_000_000` µs) of finalized transcript lines for `"session [number] [#] <digits | one..ninety-nine>"`.
- **OBS attachments**: active attachment metadata lives in `attachments/obs.json` (when `state == "ready"`), pointing to `attachments/obs/obs-<uuid>/` with its own `manifest.json` (`participantId: "obs-mix"`) and `transcription/events.jsonl`.
- **Discord post records**: `discord-posts.json` is a JSON array of `DiscordPostRecord` (`channelID`, `messageIDs`, `completedAt`, `textHash`); use the latest completed record's `channelID` and `messageIDs[0]` when building a jump link.
- **Reference repo for Stage 3+ patterns**: `/Users/ben/Personal_Projects/discord_rpg_rules_bot` (`pyproject.toml`, `scripts/redgreen.py`, `src/rules_bot/{config,credentials,discord_transport,gate,admission,state,retention,bounded,usage,pipeline,admin,testmode}.py`, `src/rules_bot/providers/openrouter.py`, `src/rules_bot/rulesets/corpus.py`, `tests/test_transport.py`). Inspect read-only only.

### Per-Campaign Bridge (`campaign.toml` & `overrides.toml`)

Because `discord_rpg_transcription` does not store character names, pinned session numbers, or manual post-extraction edits on disk, each campaign has a gitignored local config (`config/local/<campaign>.campaign.toml` + optional `overrides.toml`):

- `capture_root`: path to the game's folder in `discord_rpg_transcription`.
- `audience = "player"` and `allowed_summary_styles = ["deep-session-notes", "player-recap"]` (explicit allowlist; any style such as `GM Notes` not listed here is skipped and verified absent).
- `players`: maps `discord_user_id` (and fallback `display_name`) → `character_name`, supporting optional `from_session` / `to_session` ranges when a player changes characters.
- `session_overrides`: optional manual pin of `session_num`, `title`, or `exclude = true` per `session_id` (defaults to `SessionNumberDetector` regex over the first 20 minutes of transcript, falling back to chronological `started_at_utc` ordering).
- `overrides.toml`: non-destructive manual edits to canonical entity names, ASR aliases, event statuses/summaries, or table rulings that survive full SQLite rebuilds without re-running LLM extraction.

### Backfill-Safe Incremental Ingestion

Older sessions currently in raw audio form will be transcribed later and added out of chronological order. To handle this cleanly:

- Every session is keyed stably by `session_id` (with `started_at_utc` and resolved `session_num`), never by ingestion arrival order.
- Per-session extraction sidecars live under `data/<campaign>/extracted/<session_id>.json`, keyed by `source_hash` + `extractor_version` + `model_id`. Adding older Sessions 1–70 later extracts **only** those newly transcribed sessions; existing Sessions 71–80 are reused untouched.
- During SQLite build, all sessions are sorted chronologically (`session_num` when present, then `started_at_utc`) so entity `first_session_num`/`last_session_num`, timelines, and the rolling `campaign_snapshot` recompute cleanly in chronological order.

## 3. Four-Layer SQLite FTS5 Knowledge Archive

The built corpus is an immutable read-only SQLite file (`?mode=ro&immutable=1`) paired with `<corpus>.manifest.json` (SHA-256 checksum, `schema_version`, `campaign_id`, `audience`, `allowed_styles`, `session_count`, `latest_session_num`, `built_at_utc`). Startup fails closed on checksum, schema, campaign, or audience mismatch (e.g., a player profile refuses any corpus where `audience != "player"` or any disallowed style ID appears).

### Core Tables

| Table | Key Columns & Purpose |
| --- | --- |
| `corpus_meta` | `schema_version`, `campaign_id`, `audience`, `allowed_styles_json`, `policy_version`, `session_count`, `earliest_session_num`, `latest_session_num`, `built_at_utc`. |
| `sessions` | `session_id`, `session_num`, `title`, `started_at_utc`, `ended_at_utc`, `has_transcript`, `has_obs`, `capture_gap_count`, `stopping_point`, `recap_channel_id`, `recap_message_id`, `source_hash`. |
| `participants` | `session_id`, `participant_id`, `discord_user_id`, `display_name`, `character_name`. |
| `entities` | `entity_id`, `kind` (`pc`, `npc`, `faction`, `location`, `item`, `quest`, `rule_topic`), `canonical_name`, `short_description`, `first_session_num`, `last_session_num`. |
| `entity_aliases` | `entity_id`, `alias`, `alias_kind` (`spelling`, `asr_variant`, `player_name`, `title`). Maps ASR mishearings (e.g., *Ball Strong* → *Boss Skrawng*) and player names to canonical entities. |
| `scenes` | `scene_id`, `session_id`, `seq`, `start_us`, `end_us`, `location`, `title`, `synopsis`. Compact chronological table of contents per session. |
| `events` | `event_id` (e.g., `S73-E014`), `session_id`, `scene_id`, `start_us`, `end_us`, `category` (`decision`, `discovery`, `combat`, `npc_interaction`, `promise_deal`, `reward_loot`, `quest_update`, `table_ruling`, `location`, `stopping_point`, `fact`), `status` (`confirmed`, `proposed`, `rejected`, `rumor_npc_claim`, `unresolved`, `superseded`, `uncertain`), `summary`, `overlaps_gap`, `confidence`, `review_state`. |
| `event_entities` / `event_evidence` | Links each event to canonical `entity_id`s and supporting `transcript_segments.segment_id`s (material facts require evidence IDs). |
| `campaign_snapshot` | Current state as of `latest_session_num`: `party_location`, `immediate_objective`, `active_threads_json`, `faction_standings_json`, `active_house_rules_json`, `outstanding_items_json`. Derived chronologically from structured events, never recursive prose-of-prose. |
| `summary_sections` | `section_id` (`S73-SUM-03`), `session_id`, `style_id`, `style_name`, `heading`, `body`, `is_edited`. Section-split allowlisted player summaries. |
| `transcript_segments` | `segment_id` (`S73-T0412`), `session_id`, `source_kind` (`recorder`/`obs`), `seq`, `start_us`, `end_us`, `participant_id`, `speaker_label`, `text`. Exact immutable turns. |
| `transcript_passages` | ~60–90 s overlapping windows of `transcript_segments` (`passage_id`, `session_id`, `start_us`, `end_us`, `first_seq`, `last_seq`, `text`) for FTS5 retrieval. |
| `source_warnings` | Capture gaps, disconnects, skipped/trimmed audio ranges per session so answers accurately report missing audio. |

### Dual FTS5 Indexes (Zero Vector DB)

- `entities_fts` (`trigram`): fuzzy/substring matching on canonical names and ASR/player aliases.
- `events_fts` (`porter unicode61 remove_diacritics 2`): weighted search on event summaries, categories, and scene titles/synopses.
- `summaries_fts` (`porter unicode61 remove_diacritics 2`): search over allowlisted summary section headings and bodies.
- `passages_fts` (`porter unicode61 remove_diacritics 2`): fallback and detail search over windowed transcript passages.

Every SQLite query runs on a dedicated single-thread worker under `set_progress_handler` (2.0 s budget) with `PRAGMA cache_size = -4000` (4 MiB cap for Pi 3B memory discipline).

## 4. Runtime Request Lifecycle (Adapted From `discord_rpg_rules_bot`)

1. **Event & auth gate (`gate.py`, `discord_transport.py`)**: Discard bots, webhooks, self, DMs, unsupported message types, forwards/cross-channel refs, wrong `guild_id`, unlisted `channel_id`, and unmentioned messages. Roleless users mentioning the bot in a designated channel receive the rate-limited static D15 reply (`get rekt bitch`) with zero LLM cost.
2. **Event age & durable deduplication (`state.py`)**: Reject stale events (`> 120 s`). Insert `UNIQUE(bot_user_id, guild_id, channel_id, message_id)` in `invocations`; edits and post-restart replays never rerun paid work.
3. **Zero-LLM utility commands**: Handle `@bot usage` (cached OpenRouter `GET /api/v1/key`), `@bot help`, and `@bot report <reason>` before admission.
4. **Admission & fail-closed role recheck (`admission.py`, `pipeline.py`)**: Semaphore (`max_active_requests = 1`), bounded waiting queue (`max_waiting_requests = 2`), max 1 outstanding request per user, per-user cooldown (`15 s`), queue expiry (`120 s`). Re-verify current guild member roles via `guild.fetch_member(author_id)` before running work and again before posting.
5. **Branch loading**: For replies to a known bot message part (in the same channel, unexpired), load root + up to 6 ancestor turns via recursive CTE and reload cited evidence IDs directly from the current corpus (prior bot prose is context only, never canon).
6. **Hybrid scope gate (`scope.py`)**: Free regex/entity screening + small classifier (`classifier_model`, baseline `google/gemini-3.1-flash-lite`, strict JSON `{decision, reason}`, fail-closed).
   - **In scope**: past session events, NPCs, PCs, factions, locations, loot/XP/deals, unresolved quests, timelines, exact quotes/conversations, "where did we leave off?", **and house rules / table rulings decided during play**.
   - **Out of scope**: generic published game-system mechanics (can mention the separate rules bot if appropriate), general chat/creative writing, future/unplayed adventure spoilers.
7. **Deterministic first pass (`retrieval.py`)**:
   - Spot entity names/aliases via `entities_fts` (resolving player names and ASR variants to canonical IDs) and parse explicit session numbers/ranges ("Session 73", "last session").
   - Detect **exhaustive intent** (`all`, `every`, `list`, `unresolved`, `every time`, `all house rules`) deterministically so code runs a full structured-table scan (e.g., all `unresolved` quests/promises or all `confirmed` `table_ruling` events) rather than top-k truncation, reporting exact session coverage.
8. **Single-round bounded planner (`answering.py`, `bounded.py`)**:
   - Call `answer_model` (baseline `google/gemini-3.8-flash`, `reasoning: low`, configurable per profile) with read-only local SQLite tools, **1 round only**, capped at **6 tool calls**:
     - `list_sessions(limit?, after_session?, before_session?)`
     - `get_campaign_state()`
     - `search_events(query, session_from?, session_to?, category?, status?, entity_id?, limit?)`
     - `get_entity_timeline(entity_name_or_id, limit?)`
     - `get_session_overview(session_num)`
     - `search_summaries(query, session_from?, session_to?, limit?)`
     - `search_transcript(query, session_num?, speaker?, limit?)`
     - `get_transcript_context(session_num, start_us, window_seconds?)`
9. **Budgeted evidence packet & cited JSON answer**:
   - Pack retrieved structured events, campaign state, summary excerpts, narrow transcript windows, and overlapping capture-gap warnings into a bounded prompt (target 2,000–8,000 input tokens, hard cap enforced by `BoundedCaller`).
   - Strict JSON answer schema requires direct answer first, concise bold bullets for multi-part answers, explicit distinction between `confirmed` vs. `proposed` / `rejected` / `rumor` / `uncertain`, `citations: [{id, quote}]`, `uncertainty_note`, and `status` (`complete` / `insufficient_evidence` / `clarify`).
10. **Deterministic validation, bounded repair & ping-free delivery**:
    - Verify every cited `id` exists in the rendered evidence packet and the normalized quote matches that evidence record. Allow at most **1 repair call** inside `max_paid_calls_per_request` (default 5 including classifier + planner + answer + repair). Never post unverified model prose.
    - Render `Sources` purely from trusted SQLite metadata: `Session N (YYYY-MM-DD) HH:MM:SS–HH:MM:SS` + citation ID + optional Discord jump link (`https://discord.com/channels/<guild_id>/<recap_channel_id>/<recap_message_id>`) when `discord-posts.json` provided one.
    - Save turn before sending; split cleanly under 2,000 chars with `AllowedMentions.none()`, `mention_author=False`, `suppress_embeds=True`, and 8 s typing indicator; handle partial sends without regenerating inference.

## 5. One-Way Push Contract (Future `RPG Manager.app` Compatibility)

To keep the Mac → Pi boundary clean both now (CLI) and later (optional button in `RPG Manager.app`):

- **Primary flow (Stage 5)**: `uv run session-kb push --campaign <name>` runs on the Mac, builds/verifies `<campaign>-<stamp>.sqlite` + `.manifest.json`, transfers them via `rsync`/SSH to a dedicated incoming directory on the Pi, and invokes `session-kb-admin --profile <p> activate <incoming-path>` over SSH.
- **Pi-side `activate`**: verifies SHA-256, `schema_version`, `campaign_id`, `audience == "player"`, and absence of disallowed summary styles; atomically swaps the `current.sqlite` symlink (preserving `previous.sqlite` for instant rollback); and restarts `discord-session-kb@<campaign>`.
- **Future `RPG Manager.app` integration**: A button in `RPG Manager.app` can simply execute the local Mac `session-kb ingest-and-push` command (or export a sanitized player-only JSON bundle pushed one-way to the Pi) without ever giving the Pi access to the MacBook.

## 6. Verification Record

Moved from `STATE.md` during the move to project-template (2026-11-21). Kinds of evidence are kept apart.

- **Automated tests:** `uv run --offline pytest -q` 230 passed (175 Stages 1–3 + 55 Stage 4, network-free); `ruff check` and `mypy` (strict, 52 files) clean; `scripts/redgreen.py` verified every Stage 4 test case (`m149`–`m184`) red under mutation and green on unmodified code. Details: [archive/stage4.md](archive/stage4.md).
- **Live Discord (2026-11-21):** `--test-answers` dry-run (`$0` paid calls): `@bot` mention handling with Message Content Intent OFF, role gate + D7 deny reply, reply branching, 3-part `long test` split sends, and `help` output.
- **Provider-tested (2026-11-21):** Stage 4 paid model comparison eval: 21 Narkhazar questions (17 ranked) × 5 answer configurations × 3 runs, plus a 2,500-cap rerun of 7 questions; 722 paid calls, `$2.5507` total. Ranked answers graded blind by Claude, not yet by Ben. Final scores /17: Muse Ember 14.83, Gemini 4 Hydrogen 14.83, Gemini 3.8 Flash 14.17, Haiku 5.5 medium 12.83, Haiku 5.5 low 12.33. All 60 trap answers refused. Write-up: [stages/stage4-eval-results.md](stages/stage4-eval-results.md); artifacts in `eval/stage4-2026-11-21/`.
- **Deferred (Ben, 2026-11-21):** same-channel coexistence with `discord_rpg_rules_bot`, until needed / Phase 5.
- **Not run:** Raspberry Pi 3B deployment and memory/latency benchmarks (Phase 5).
