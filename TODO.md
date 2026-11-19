# TODO (Open Work Only)

Completed stages and evidence belong in [STATE.md](STATE.md) and [docs/stages/](docs/stages/).

## Stage 2 — Incremental Event, Ruling & Entity Extractor (Mac)

- [ ] Implement incremental OpenRouter ZDR extractor (`extractor.py`) producing per-session JSON sidecars (`scenes`, `events`, `table_rulings`, `entities` + ASR `aliases`) keyed by `source_hash` and `model_id`, using `campaign-names.json` offline as a spelling aid only.
- [ ] Enforce deterministic validation (every material event cites valid transcript `segment_id`s; explicit `confirmed` / `proposed` / `rejected` / `rumor_npc_claim` / `unresolved` / `uncertain` statuses; capture-gap overlap flags).
- [ ] Compute rolling chronological `campaign_snapshot` from structured events (backfill-safe when older sessions are added later).
- [ ] Produce concise post-ingest review report highlighting flagged uncertain names, numbers, rulings, conflicts, and capture gaps.
- [ ] Run a small Ben-approved extraction check on 1–3 real sessions and verify the Session 73 benchmark questions can be answered from archive operations.

## Stage 3 — Bot Foundation & Discord Plumbing

- [ ] Port and adapt core modules from `discord_rpg_rules_bot`: `config.py`, `credentials.py`, `discord_transport.py` (with static no-history test), `gate.py`, `admission.py`, `state.py`, `retention.py`, `bounded.py`, `providers/openrouter.py`, `usage.py`, `pipeline.py`, `admin.py`, `testmode.py`, and `config/examples/profile.example.toml`.
- [ ] Verify offline suite (`pytest`, `ruff`, `mypy --strict`, `redgreen.py`).
- [ ] Run live Discord dry-run (`--test-answers`, $0 paid calls) verifying `@bot` mention rules, role gate + D15 reply, reply branching, split sends, and clean coexistence in a channel with `discord_rpg_rules_bot`.

## Stage 4 — Session Q&A Engine & Model Eval

- [ ] Implement session-tuned `scope.py` (admits past session events + house rules/table rulings; rejects generic rulebook questions, general chat, and future spoilers).
- [ ] Implement deterministic first-pass entity/session spotting, exhaustive-query handler, 1-round bounded planner over campaign SQLite tools, budgeted evidence packet, cited JSON answer + validator/repair, and Discord output formatting with optional recap jump links.
- [ ] Run offline abuse/retry/restart/spoiler-exclusion test suite.
- [ ] Run a small Ben-approved paid eval (~15–20 real campaign questions) comparing `google/gemini-3.8-flash` against newer Google ZDR models and record chosen models in `docs/DECISIONS.md`.

## Stage 5 — One-Way Mac → Pi Push, Coexistence & Pilot

- [ ] Implement Mac-side one-way push (`session-kb push`) and Pi-side `session-kb-admin activate` / `rollback` with zero Pi → Mac credentials.
- [ ] Add hardened `deploy/systemd/discord-session-kb@.service` template and verify installation on Pi 3B.
- [ ] Measure combined Pi 3B RAM (`MemAvailable >= 200 MiB`), warm p95 retrieval `< 2 s`, reboot/reconnect recovery, and atomic corpus swap while running alongside `discord_rpg_rules_bot`.
- [ ] Finalize and pin channel privacy notice; run single-campaign pilot.

## Stage 6 — Deferred (On Ben's Request)

- [ ] Add second campaign profile/service from the same release.
- [ ] Add optional "Push to Knowledge Bot" button in `discord_rpg_transcription` (`RPG Manager.app`).
- [ ] Backfill older sessions once raw audio recordings are transcribed.
- [ ] Evaluate hybrid semantic retrieval only if measured real-world misses show alias-aware FTS5 + structured events is insufficient.
