"""Mac-side CLI for incremental extraction, corpus building, review, and local search."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

import aiohttp

from session_bot.ingest.builder import BuildError, build_corpus, format_timestamp_us
from session_bot.ingest.extractor import (
    ExtractionError,
    build_review_report,
    extract_campaign,
    format_review_report,
    load_sidecars_from_dir,
)
from session_bot.ingest.overrides import (
    CampaignConfigError,
    OverridesConfig,
    load_campaign_config,
    load_overrides,
)
from session_bot.ingest.transcription_reader import IngestError, discover_sessions
from session_bot.knowledge.corpus import CorpusError, open_corpus
from session_bot.knowledge.retrieval import (
    get_campaign_state,
    get_transcript_context,
    list_sessions,
    resolve_entities,
    search_events,
    search_summaries,
    search_transcript,
)
from session_bot.providers.openrouter import DEFAULT_TIMEOUT_SECONDS, OpenRouterProvider


def _default_sidecars_dir(campaign_id: str) -> Path:
    return Path("data") / campaign_id / "extracted"


def _resolve_api_key(args: argparse.Namespace) -> str:
    key_file = getattr(args, "api_key_file", None)
    if key_file is not None:
        raw = Path(key_file).read_text(encoding="utf-8").strip()
        if raw:
            return raw
        raise ExtractionError(f"API key file {key_file} is empty")
    env_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if env_key:
        return env_key
    raise ExtractionError(
        "OpenRouter API key not found; set OPENROUTER_API_KEY or pass --api-key-file"
    )


def _parse_timestamp_us(raw: str) -> int:
    stripped = raw.strip()
    if stripped.isdigit():
        return int(stripped)
    parts = stripped.split(":")
    if len(parts) == 2:
        minutes, seconds = int(parts[0]), int(parts[1])
        if minutes < 0 or seconds < 0:
            raise ValueError(f"invalid negative timestamp {raw!r}")
        return (minutes * 60 + seconds) * 1_000_000
    if len(parts) == 3:
        hours, minutes, seconds = int(parts[0]), int(parts[1]), int(parts[2])
        if hours < 0 or minutes < 0 or seconds < 0:
            raise ValueError(f"invalid negative timestamp {raw!r}")
        return (hours * 3600 + minutes * 60 + seconds) * 1_000_000
    raise ValueError(f"invalid timestamp {raw!r} (expected microseconds or [HH:]MM:SS)")


def _build_stats_payload(stats: object) -> dict[str, object]:
    from session_bot.ingest.builder import BuildStats

    assert isinstance(stats, BuildStats)
    return {
        "out_path": str(stats.out_path),
        "manifest_path": str(stats.manifest_path),
        "sha256": stats.sha256,
        "bytes": stats.bytes_size,
        "campaign_id": stats.campaign_id,
        "audience": stats.audience,
        "session_count": stats.session_count,
        "earliest_session_num": stats.earliest_session_num,
        "latest_session_num": stats.latest_session_num,
        "segment_count": stats.segment_count,
        "passage_count": stats.passage_count,
        "summary_section_count": stats.summary_section_count,
        "entity_count": stats.entity_count,
        "scene_count": stats.scene_count,
        "event_count": stats.event_count,
        "table_ruling_count": stats.table_ruling_count,
        "warning_count": stats.warning_count,
        "excluded_summary_styles": stats.excluded_summary_styles,
        "skipped_session_count": stats.skipped_session_count,
        "built_at_utc": stats.built_at_utc,
    }


def _cmd_build(args: argparse.Namespace) -> int:
    config = load_campaign_config(Path(args.campaign))
    overrides: OverridesConfig | None = None
    if args.overrides is not None:
        overrides = load_overrides(Path(args.overrides))

    extracted_dir: Path | None = None
    if not args.no_extracted:
        if args.extracted_dir is not None:
            extracted_dir = Path(args.extracted_dir)
        else:
            default_dir = _default_sidecars_dir(config.campaign_id)
            if default_dir.is_dir():
                extracted_dir = default_dir

    stats = build_corpus(
        config,
        Path(args.out),
        overrides=overrides,
        extracted_dir=extracted_dir,
        overwrite=bool(args.overwrite),
    )
    print(json.dumps(_build_stats_payload(stats), indent=2))
    return 0


async def _run_ingest_async(
    *,
    api_key: str,
    config_path: Path,
    overrides_path: Path | None,
    sidecars_dir: Path | None,
    model_id: str | None,
    force: bool,
    out_path: Path | None,
    overwrite: bool,
) -> int:
    config = load_campaign_config(config_path)
    overrides = load_overrides(overrides_path) if overrides_path is not None else None
    resolved_sidecars = sidecars_dir or _default_sidecars_dir(config.campaign_id)
    discovery = discover_sessions(
        config,
        extra_session_overrides=overrides.sessions if overrides is not None else None,
    )

    timeout = aiohttp.ClientTimeout(total=DEFAULT_TIMEOUT_SECONDS)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        provider = OpenRouterProvider(session, api_key)
        batch = await extract_campaign(
            config=config,
            sessions=discovery.sessions,
            client=provider,
            sidecars_dir=resolved_sidecars,
            model_id=model_id,
            force=force,
        )

    report = build_review_report(
        campaign_id=config.campaign_id,
        sessions=discovery.sessions,
        sidecars=batch.sidecars,
        overrides=overrides,
    )
    print(
        f"Ingested {config.campaign_id}: extracted={len(batch.extracted_sessions)} "
        f"reused={len(batch.reused_sessions)} calls={batch.total_calls} "
        f"tokens={batch.total_input_tokens}+{batch.total_output_tokens} "
        f"cost=${batch.total_cost_usd:.4f}"
    )
    print(format_review_report(report))

    if out_path is not None:
        stats = build_corpus(
            config,
            out_path,
            overrides=overrides,
            sidecars=batch.sidecars,
            overwrite=overwrite,
        )
        print("\nBuilt corpus:")
        print(json.dumps(_build_stats_payload(stats), indent=2))
    return 0


def _cmd_ingest(args: argparse.Namespace) -> int:
    api_key = _resolve_api_key(args)
    return asyncio.run(
        _run_ingest_async(
            api_key=api_key,
            config_path=Path(args.campaign),
            overrides_path=Path(args.overrides) if args.overrides else None,
            sidecars_dir=Path(args.sidecars_dir) if args.sidecars_dir else None,
            model_id=args.model,
            force=bool(args.force),
            out_path=Path(args.out) if args.out else None,
            overwrite=bool(args.overwrite),
        )
    )


def _cmd_review(args: argparse.Namespace) -> int:
    config = load_campaign_config(Path(args.campaign))
    overrides = load_overrides(Path(args.overrides)) if args.overrides else None
    sidecars_dir = (
        Path(args.sidecars_dir) if args.sidecars_dir else _default_sidecars_dir(config.campaign_id)
    )
    discovery = discover_sessions(
        config,
        extra_session_overrides=overrides.sessions if overrides is not None else None,
    )
    sidecars = load_sidecars_from_dir(sidecars_dir)
    report = build_review_report(
        campaign_id=config.campaign_id,
        sessions=discovery.sessions,
        sidecars=sidecars,
        overrides=overrides,
    )
    print(format_review_report(report))
    return 0


def _cmd_inspect(args: argparse.Namespace) -> int:
    con, info = open_corpus(Path(args.corpus))
    try:
        sessions = list_sessions(con)
        entities_count = con.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
        aliases_count = con.execute("SELECT COUNT(*) FROM entity_aliases").fetchone()[0]
        scenes_count = con.execute("SELECT COUNT(*) FROM scenes").fetchone()[0]
        events_count = con.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        rulings_count = con.execute(
            "SELECT COUNT(*) FROM events WHERE category = 'table_ruling'"
        ).fetchone()[0]
        warnings_count = con.execute("SELECT COUNT(*) FROM source_warnings").fetchone()[0]
    finally:
        con.close()

    print(
        f"Campaign: {info.campaign_name} ({info.campaign_id}) | audience={info.audience} | "
        f"sessions={info.session_count} | entities={entities_count} | "
        f"aliases={aliases_count} | scenes={scenes_count} | events={events_count} "
        f"(rulings={rulings_count}) | warnings={warnings_count}"
    )
    print(f"Allowed styles: {', '.join(info.allowed_styles)} | sha256={info.sha256[:12]}...")
    for s in sessions:
        label = f"Session {s.session_num}" if s.session_num is not None else "Session ?"
        obs_tag = " +OBS" if s.has_obs else ""
        recap_tag = (
            f" recap={s.recap_channel_id}/{s.recap_message_id}"
            if s.recap_channel_id and s.recap_message_id
            else ""
        )
        print(
            f"  [{s.chronological_seq}] {label} ({s.started_at_utc[:10]}) id={s.session_id} "
            f"segs={s.segment_count} summaries={s.summary_section_count} "
            f"gaps={s.capture_gap_count}{obs_tag}{recap_tag}"
        )
    return 0


def _cmd_search(args: argparse.Namespace) -> int:
    if args.limit < 1:
        raise ValueError("--limit must be >= 1")
    con, info = open_corpus(Path(args.corpus))
    try:
        entities = resolve_entities(con, args.query, limit=args.limit)
        events = search_events(
            con,
            args.query,
            session_from=args.session,
            session_to=args.session,
            limit=args.limit,
        )
        summaries = search_summaries(
            con, args.query, session_num=args.session, limit=args.limit
        )
        passages = search_transcript(
            con, args.query, session_num=args.session, limit=args.limit
        )
    finally:
        con.close()

    print(f"Query: {args.query!r} ({info.campaign_id})")
    if entities:
        print("\nEntities:")
        for ent in entities:
            aliases = f" [aliases: {', '.join(ent.aliases)}]" if ent.aliases else ""
            print(f"  - {ent.entity_id} ({ent.kind}): {ent.canonical_name}{aliases}")
    if events:
        print("\nEvents:")
        for ev in events:
            slabel = f"Session {ev.session_num}" if ev.session_num is not None else ev.session_id
            ts_tag = f" {ev.start_ts}-{ev.end_ts}" if ev.start_ts and ev.end_ts else ""
            gap_tag = " [OVERLAPS_GAP]" if ev.overlaps_gap else ""
            print(
                f"  - [{ev.event_id}] {slabel}{ts_tag} "
                f"({ev.category}/{ev.status}){gap_tag}: {ev.summary}"
            )
    if summaries:
        print("\nSummary sections:")
        for sh in summaries:
            slabel = f"Session {sh.session_num}" if sh.session_num is not None else sh.session_id
            snippet = " ".join(sh.body.split())[:220]
            print(
                f"  - [{sh.section_id}] {slabel} ({sh.style_id}) "
                f"## {sh.heading}: {snippet}"
            )
    if passages:
        print("\nTranscript passages:")
        for ph in passages:
            slabel = f"Session {ph.session_num}" if ph.session_num is not None else ph.session_id
            snippet = " ".join(ph.text.split())[:240]
            print(
                f"  - [{ph.passage_id}] {slabel} [{ph.source_kind} "
                f"{ph.start_ts}-{ph.end_ts}]: {snippet}"
            )
    if not entities and not events and not summaries and not passages:
        print("No matches.")
    return 0


def _cmd_events(args: argparse.Namespace) -> int:
    if args.limit < 1:
        raise ValueError("--limit must be >= 1")
    con, _ = open_corpus(Path(args.corpus))
    try:
        entity_id: str | None = None
        if args.entity:
            hits = resolve_entities(con, args.entity, limit=1)
            if not hits:
                print(f"No entity matching {args.entity!r}.")
                return 0
            entity_id = hits[0].entity_id
        events = search_events(
            con,
            args.query,
            session_from=args.session,
            session_to=args.session,
            category=args.category,
            status=args.status,
            entity_id=entity_id,
            limit=args.limit,
        )
    finally:
        con.close()

    if not events:
        print("No matching events.")
        return 0
    for ev in events:
        slabel = f"Session {ev.session_num}" if ev.session_num is not None else ev.session_id
        ts = f" {ev.start_ts}-{ev.end_ts}" if ev.start_ts and ev.end_ts else ""
        ev_segs = f" segs={','.join(ev.evidence_segment_ids)}" if ev.evidence_segment_ids else ""
        gap_tag = " [OVERLAPS_GAP]" if ev.overlaps_gap else ""
        print(
            f"[{ev.event_id}] {slabel}{ts} ({ev.category}/{ev.status}, "
            f"conf={ev.confidence}, review={ev.review_state}){gap_tag}: {ev.summary}{ev_segs}"
        )
    return 0


def _cmd_state(args: argparse.Namespace) -> int:
    con, info = open_corpus(Path(args.corpus))
    try:
        state = get_campaign_state(con)
    finally:
        con.close()

    payload = {
        "campaign_id": info.campaign_id,
        "as_of_session_num": state.as_of_session_num,
        "party_location": state.party_location,
        "immediate_objective": state.immediate_objective,
        "active_threads": list(state.active_threads),
        "faction_standings": list(state.faction_standings),
        "active_house_rules": list(state.active_house_rules),
        "outstanding_items": list(state.outstanding_items),
    }
    print(json.dumps(payload, indent=2))
    return 0


def _cmd_context(args: argparse.Namespace) -> int:
    center_us = _parse_timestamp_us(args.at)
    con, _ = open_corpus(Path(args.corpus))
    try:
        ctx = get_transcript_context(
            con,
            session_num=args.session,
            session_id=args.session_id,
            center_us=center_us,
            window_seconds=args.window_s,
        )
    finally:
        con.close()

    if ctx is None:
        print("Session not found.", file=sys.stderr)
        return 1

    slabel = f"Session {ctx.session_num}" if ctx.session_num is not None else ctx.session_id
    print(
        f"{slabel} ({ctx.started_at_utc[:10]}) "
        f"{format_timestamp_us(ctx.window_start_us)}-{format_timestamp_us(ctx.window_end_us)}"
    )
    for w in ctx.warnings:
        print(f"  ! [{w.warning_type}] {w.detail}")
    for seg in ctx.segments:
        print(f"  [{seg.segment_id} {seg.start_ts}] {seg.speaker_label}: {seg.text}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="session-kb", description="Session knowledge archive CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_ingest = sub.add_parser(
        "ingest",
        help="Incrementally extract events/entities via OpenRouter ZDR and print review checklist",
    )
    p_ingest.add_argument("--campaign", required=True, help="Path to campaign.toml")
    p_ingest.add_argument("--overrides", help="Optional path to overrides.toml")
    p_ingest.add_argument("--sidecars-dir", help="Directory for per-session extracted JSON")
    p_ingest.add_argument("--model", help="Override OpenRouter extraction model ID")
    p_ingest.add_argument("--api-key-file", help="Path to file containing OpenRouter API key")
    p_ingest.add_argument("--force", action="store_true", help="Re-extract even if cache matches")
    p_ingest.add_argument("--out", help="Optional SQLite output path to build after extraction")
    p_ingest.add_argument("--overwrite", action="store_true", help="Overwrite existing --out")
    p_ingest.set_defaults(func=_cmd_ingest)

    p_build = sub.add_parser("build", help="Build SQLite archive + .manifest.json from captures")
    p_build.add_argument("--campaign", required=True, help="Path to campaign.toml")
    p_build.add_argument("--overrides", help="Optional path to overrides.toml")
    p_build.add_argument("--extracted-dir", help="Optional directory of extracted JSON sidecars")
    p_build.add_argument(
        "--no-extracted",
        action="store_true",
        help="Build without loading any extracted JSON sidecars",
    )
    p_build.add_argument("--out", required=True, help="Output SQLite file path")
    p_build.add_argument("--overwrite", action="store_true", help="Overwrite existing output file")
    p_build.set_defaults(func=_cmd_build)

    p_review = sub.add_parser("review", help="Print post-ingest review checklist without LLM calls")
    p_review.add_argument("--campaign", required=True, help="Path to campaign.toml")
    p_review.add_argument("--overrides", help="Optional path to overrides.toml")
    p_review.add_argument("--sidecars-dir", help="Directory of extracted JSON sidecars")
    p_review.set_defaults(func=_cmd_review)

    p_inspect = sub.add_parser("inspect", help="Inspect a built corpus read-only")
    p_inspect.add_argument("--corpus", required=True, help="Path to built .sqlite corpus")
    p_inspect.set_defaults(func=_cmd_inspect)

    p_search = sub.add_parser(
        "search", help="Search entities, events, summaries, and transcript passages"
    )
    p_search.add_argument("--corpus", required=True, help="Path to built .sqlite corpus")
    p_search.add_argument("--session", type=int, help="Optional session number filter")
    p_search.add_argument("--limit", type=int, default=8, help="Max results per layer")
    p_search.add_argument("query", help="Search query")
    p_search.set_defaults(func=_cmd_search)

    p_events = sub.add_parser("events", help="Query structured events and table rulings")
    p_events.add_argument("--corpus", required=True, help="Path to built .sqlite corpus")
    p_events.add_argument("--session", type=int, help="Optional session number filter")
    p_events.add_argument("--category", help="Filter by event category")
    p_events.add_argument("--status", help="Filter by event status")
    p_events.add_argument("--entity", help="Filter by entity name or alias")
    p_events.add_argument("--limit", type=int, default=25, help="Max results")
    p_events.add_argument("query", nargs="?", default="", help="Optional FTS5 search query")
    p_events.set_defaults(func=_cmd_events)

    p_state = sub.add_parser("state", help="Print rolling campaign_snapshot state")
    p_state.add_argument("--corpus", required=True, help="Path to built .sqlite corpus")
    p_state.set_defaults(func=_cmd_state)

    p_ctx = sub.add_parser("context", help="Print transcript window around a timestamp")
    p_ctx.add_argument("--corpus", required=True, help="Path to built .sqlite corpus")
    grp = p_ctx.add_mutually_exclusive_group(required=True)
    grp.add_argument("--session", type=int, help="Session number")
    grp.add_argument("--session-id", help="Session ID")
    p_ctx.add_argument("--at", required=True, help="Center timestamp (microseconds or [HH:]MM:SS)")
    p_ctx.add_argument("--window-s", type=int, default=90, help="Window size in seconds")
    p_ctx.set_defaults(func=_cmd_context)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        rc: int = args.func(args)
        return rc
    except (
        CampaignConfigError,
        IngestError,
        ExtractionError,
        BuildError,
        CorpusError,
        ValueError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
