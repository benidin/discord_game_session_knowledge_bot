# Instructions for future agents

## Read and establish scope

1. Read `STATE.md`, `docs/DECISIONS.md`, `PLAN.md`, and `TODO.md` before changing anything.
2. Read the relevant design document (`docs/ARCHITECTURE.md`, `docs/PRIVACY.md`, `docs/RUNBOOK.md`) and stage notes under `docs/stages/` for the stage being worked on.
3. Inspect `git status` and recent commits. Preserve unrelated user changes.
4. State the stage and bounded deliverable. Work only within the current user's authorization. This initial Stage 0 repository is a planning deliverable; it does not itself authorize implementation, paid API calls, or live deployment. A later instruction supplies that authorization.
5. Resolve material open choices with Ben. Do not silently turn a recommendation, placeholder, or guessed default into an accepted requirement.

## Project boundaries

- This repository is independent of `/Users/ben/Personal_Projects/discord_rpg_rules_bot` and `/Users/ben/Personal_Projects/discord_rpg_transcription`.
  - Inspect `discord_rpg_rules_bot` as reference only; do not modify it, import from it by path, or read its credentials or runtime databases.
  - Read `discord_rpg_transcription` session directories strictly **read-only** when ingesting; never modify audio, manifests, transcripts, or summaries in that repository unless Ben explicitly authorizes a separate change there (e.g., a future push button in `RPG Manager.app`).
- One maintained codebase supporting multiple campaigns/games via separate profiles, credentials, corpora, state databases, and service instances.
- Keep the approved mention/privacy contract, explicit guild/channel/role authorization, player-facing audience isolation (no GM notes or unvisited adventure spoilers), OpenRouter ZDR enforcement, OpenRouter-managed dollar caps, bounded work limits, and one-way Mac → Pi push boundary mandatory. No model output may choose a profile, key, model, corpus, or access policy.
- Never give the Pi network/SSH access into the MacBook. Data flows strictly Mac → Pi.
- No raw gateway payload logging, ordinary message archives, channel-history collection (enforced by static source test), attachment download, URL fetching, shell tools, or general chatbot mode.
- Never commit credentials, real deployment profiles, real `campaign.toml`, transcripts, extracted campaign sidecars, built corpora, runtime databases, or private evaluation inputs. Example values must be visibly fake.
- No paid API calls, live Discord posts, or Pi deployment merely to finish an offline stage.
- Do not claim deployed privacy, cost containment, spoiler isolation, or Pi adequacy from code review or mocks alone. Separate planned, implemented, automated-tested, live-Discord-tested, provider-tested, and actual-Pi-tested evidence.

## Tests (once implementation begins)

- Run the full suite (`uv run pytest`), `uv run ruff check`, and `uv run mypy` before every commit, and fix failures before committing.
- Add tests that guard real boundaries, failure modes, accepted decisions, or regressions — never tests that restate constants or cannot fail.
- Verify every new or changed test goes red, then green using `scripts/redgreen.py <test IDs>` (mutation in a scratch copy, never in real files). Record verification in stage notes.
- Keep unit tests network-free.

## Git and handoffs

- Local Git only unless Ben explicitly requests a remote or push. Never push corpora, transcripts, or campaign data to a public remote.
- Use `codex/<short-stage>` or `stage/<short-stage>` for new work branches unless directed otherwise. Do not reset existing user work.
- Commit coherent chunks of work locally as each completes; update `STATE.md` and `TODO.md` alongside code/docs.
- Record new or changed decisions in `docs/DECISIONS.md` with date, rationale, and source of authorization; supersede older decisions rather than leaving conflicting policies.
- `TODO.md` holds open work only; completed evidence belongs in `STATE.md` and `docs/stages/<stage>.md`.
