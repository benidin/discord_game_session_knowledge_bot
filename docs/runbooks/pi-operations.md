# Raspberry Pi Requirements, Coexistence & Operations Runbook

Stage 0 planning only. No service units, deployment scripts, or Pi measurements exist yet; replace planned commands with verified ones during Stage 5.

## 1. Hardware & Coexistence With `discord_rpg_rules_bot`

Target host: **Raspberry Pi 3 Model B** (64-bit quad-core 1.2 GHz, **1 GB RAM**, Raspberry Pi OS Lite 64-bit / Debian Trixie), shared with `discord_rpg_rules_bot` (1–2 services).

### Memory Budget Consideration (Critical)

Running 3–4 separate Python `discord.py` processes on a 1 GB Pi 3B (e.g., 1–2 rules bots + 1–2 session knowledge bots) is viable **only if kept strictly lean and measured together**:

- Disable `discord.py` message/member caches (`max_messages=None`, `MemberCacheFlags.none()`, `chunk_guilds_at_startup=False`).
- Cap SQLite page cache per connection (`PRAGMA cache_size = -4000`, ~4 MiB) and use a single SQLite reader thread + single state writer thread per service.
- Keep `max_active_requests = 1` per service; no vector DB, NumPy/PyTorch, Docker, web server, or local LLM on the Pi.
- All heavy work (audio recording, Apple Speech transcription, summary generation, LLM event extraction, SQLite FTS5 indexing) happens on Ben's **MacBook**, never on the Pi.

### Proposed Combined Pi Launch Gates (Stage 5)

Measure **with all active rules bots and session bots running together**:

- System `MemAvailable >= 200 MiB` under representative bounded load (burst + 1-hour idle/reconnect soak).
- Zero OOM kills, zero sustained swap growth, no undervoltage/thermal throttling, no Discord Gateway heartbeat stalls.
- Warm SQLite retrieval latency p95 `< 2.0 s` (reported separately from OpenRouter network latency).
- Free microSD disk `>= 4 GB` (leaving room for active + previous rollback corpora per campaign).

## 2. Planned Pi Directory & Systemd Layout

- **Code & venv (read-only to services)**: `/opt/discord-session-kb/releases/<commit>/` (pinned commits, no auto `git pull`).
- **Root-managed profiles & credentials**: `/etc/discord-session-kb/<campaign>.toml` and systemd `LoadCredential=` (`$CREDENTIALS_DIRECTORY/<name>`, never in argv, env dumps, or committed files).
- **Versioned read-only corpora**: `/var/lib/discord-session-kb/<campaign>/corpora/<campaign>-<stamp>.sqlite` + `.manifest.json`, with atomic symlinks `current.sqlite` and `previous.sqlite` (readable by the campaign service user; writable only by the deploy/operator account).
- **Writable per-service state**: `/var/lib/discord-session-kb/<campaign>/state/state.sqlite3` (WAL mode, `synchronous = FULL`, accessible only to that campaign's non-root OS user).
- **Incoming drop zone**: `/var/lib/discord-session-kb/<campaign>/incoming/` (target for one-way Mac → Pi push).
- **Systemd template**: `discord-session-kb@<campaign>.service` (non-root user, `NoNewPrivileges=yes`, read-only code & corpora, bounded journald, restart backoff, graceful stop).

## 3. One-Way Weekly Refresh Workflow (Mac → Pi Only)

**Security rule (D5):** The Pi holds **no** SSH keys, credentials, or network access to the MacBook. Every update is initiated manually from the MacBook:

1. Finish recording, transcription, and summary editing in `RPG Manager.app` (`discord_rpg_transcription`).
2. On Mac: run `uv run session-kb ingest --campaign <name>`
   - Reads `<captureRoot>` strictly read-only.
   - Runs incremental OpenRouter ZDR extraction **only** for new, modified, or newly backfilled sessions.
   - Prints a short review summary of flagged uncertain names, numbers, table rulings, or capture gaps.
   - Builds `corpora/<campaign>-<stamp>.sqlite` + `.manifest.json` (with SHA-256 and player-audience verification).
3. *(Optional)* Edit `overrides.toml` for any manual name/number/ruling corrections and re-run `uv run session-kb build --campaign <name>` (deterministic, < 2 s, $0 API cost).
4. On Mac: run `uv run session-kb push --campaign <name>`
   - `rsync`s `<campaign>-<stamp>.sqlite` + `.manifest.json` one-way over SSH to `/var/lib/discord-session-kb/<campaign>/incoming/` on the Pi.
   - Runs `session-kb-admin --profile /etc/discord-session-kb/<campaign>.toml activate <incoming-path>` on the Pi, which verifies SHA-256, schema version, `campaign_id`, and `audience == "player"`, atomically rotates `current.sqlite` → `previous.sqlite` and activates the new corpus, then restarts `discord-session-kb@<campaign>`.
5. *(Future)* An optional button in `RPG Manager.app` can invoke this exact Mac-side push command.

## 4. Operator Controls & Failure Recovery

Planned local CLI (`session-kb-admin --profile <path>`):

- `validate` — checks TOML profile, credentials presence, corpus SHA-256/schema/audience, and state DB integrity (`PRAGMA quick_check`).
- `activate <sqlite_path>` — validates an incoming corpus, swaps symlinks atomically, preserves rollback copy.
- `rollback` — flips `current.sqlite` back to `previous.sqlite` and verifies manifest.
- `audit [--limit N]` — prints unexpired audit records and player `@bot report` flags as JSONL.
- `forget <message_id> --yes` — deletes a stored conversation branch and its audit/report records.
- `purge-expired` — deletes expired conversations, audit records, and reports.

### Failure Modes

- **Crash/reboot mid-request**: Startup recovery marks unfinished invocations `interrupted` and in-flight paid attempts `unknown` without replaying paid API calls.
- **OpenRouter exhaustion / billing refusal (401/402/403)**: Pauses paid answering with a static unavailable reply until `@bot usage` reflects restored allowance; never falls back to another campaign's key.
- **Bad corpus push**: `activate` rejects corrupt SHA-256, wrong campaign/schema, or disallowed GM styles before touching `current.sqlite`; running bot stays undisturbed.
- **Emergency stop**: Stop `discord-session-kb@<campaign>` and disable/revoke its OpenRouter key in OpenRouter. Separate keys keep other campaign bots and rules bots unaffected.
