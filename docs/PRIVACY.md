# Privacy, Spoiler Isolation, and Disclosure

2026-11-18. Planned privacy contract for `discord_game_session_knowledge_bot`, adapted from `discord_rpg_rules_bot` with additional safeguards for recorded friend transcripts and campaign spoilers.

## 1. Discord Data Minimization

- **Minimal intents**: `guilds` and `guild_messages` ONLY. `message_content`, `members`, `presences`, `dm_messages`, `voice`, and `typing` intents remain **OFF**.
- **No history scraping**: Never call channel `.history()`, `fetch_message()`, or resolve arbitrary referenced messages (enforced by a static source test matching `discord_rpg_rules_bot/tests/test_transport.py`). Note: `READ_MESSAGE_HISTORY` channel permission remains required by Discord for reply-style bot posts (else HTTP 403); privacy wording must not claim the token lacks that permission.
- **No library caching**: `max_messages=None`, `MemberCacheFlags.none()`, `chunk_guilds_at_startup=False`. `on_error` logs only exception type and traceback — never raw message content or gateway payloads.
- **Explicit activation only**: Only messages explicitly mentioning `@bot` from an authorized role in a configured channel are admitted. Unmentioned replies, ordinary channel chat, DMs, attachments, and URLs are ignored and never recorded.

## 2. Recorded Transcript Privacy

Session transcripts contain friends' real spoken conversations, table jokes, and off-topic remarks. Accordingly:

- **Hardcoded OpenRouter ZDR (D10)**: Every OpenRouter request — both offline Mac-side event extraction and Pi-side runtime Q&A — sends `provider: {zdr: true, data_collection: "deny", require_parameters: true}` in code (cannot be weakened by profile config).
- **Bounded excerpts only**: Runtime queries send only small, question-relevant evidence packets (typically 2,000–8,000 tokens of structured events, summary excerpts, and narrow 30–90 s transcript windows) — never whole-campaign transcripts.
- **No bulk transcript dump**: No Discord command may export full session transcripts.
- **Strict repository hygiene**: Real transcripts, `campaign.toml`, `overrides.toml`, extracted JSON sidecars, built `.sqlite` corpora, runtime state databases, credentials, and private eval files are gitignored and never committed or pushed to any remote.
- **OS isolation on the Pi**: Each campaign service runs under its own non-root service account and can read only its own credentials, corpus, and writable state directory.

## 3. Player-Facing Spoiler Boundary (D4)

- Player-facing corpora explicitly allowlist player-visible summary styles (e.g., `deep-session-notes`, `player-recap`) at build time and verify at startup that `audience == "player"` and no disallowed style (such as `GM Notes`) is present.
- `campaign-names.json` (imported from Foundry adventure modules) is used **offline only** as a spelling aid for names spoken in recorded sessions and is never added to the runtime corpus as unvisited entities or facts.
- Future/unplayed adventure questions are refused or explicitly bounded to what the party has experienced in recorded sessions.

## 4. Retention, Audit Mode, and Forgetting

- **Conversation state**: Persists only admitted `@bot` questions, validated public answers, minimal provenance/citation IDs, and output message IDs.
- **Rolling retention (D9)**: Two calendar months (UTC with month-end clamping) from the conversation's latest successfully posted bot answer. Access stops immediately at expiry even before background pruning runs.
- **Audit mode (D13)**: Enabled initially per profile (`[audit] enabled = true`) to evaluate answer quality, recording admitted questions, outcomes, posted replies, raw model output, chosen lookups, and cited evidence IDs under the same two-month rolling retention. Player quality flags via `@bot report <reason>` share the same retention. Ben can disable audit mode anytime once satisfied with quality.
- **Operator-only forgetting**: `session-kb-admin --profile <path> forget <message_id> --yes` deletes a stored conversation branch along with its audit/report records. Forgetting local state does not delete Discord messages.

## 5. Draft Channel Privacy Notice (Pin Before Pilot)

> **Session History Bot — Privacy & Usage Notice**
> - Mention `@<BotName>` in this channel to ask about past sessions (events, NPCs, deals, loot, timelines, quotes, or house rules/table rulings we made during play). Reply with `@<BotName>` to follow up.
> - **What it reads:** Only messages that directly mention `@<BotName>` in this channel. Ordinary chat, unmentioned replies, DMs, attachments, and links are ignored.
> - **How answers are generated:** Your question, bounded follow-up context from that reply chain, and narrow relevant excerpts from our session summaries/transcripts are sent to **OpenRouter** using **zero-data-retention (ZDR), no-training** endpoints.
> - **What is stored:** Admitted questions, bot answers, and temporary quality-audit logs (plus any `@<BotName> report` flags) are stored locally on Ben's Raspberry Pi and expire automatically **2 calendar months** after the last bot reply in a thread. Ask Ben if you want a stored thread deleted sooner.
> - **Scope:** Player-visible session history and table rulings only (no GM prep notes or future spoilers). Use `@<BotName> help` for commands or `@<BotName> usage` to check API key allowance.

*(Review and update this notice whenever audit mode, model provider, or retention changes, matching `discord_rpg_rules_bot` D29.)*
