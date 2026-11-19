"""Mac-side CLI for deterministic corpus building and local read-only search."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from session_bot.ingest.builder import BuildError, build_corpus, format_timestamp_us
from session_bot.ingest.overrides import (
    CampaignConfigError,
    OverridesConfig,
    load_campaign_config,
    load_overrides,
)
from session_bot.ingest.transcription_reader import IngestError
from session_bot.knowledge.corpus import CorpusError, open_corpus
from session_bot.knowledge.retrieval import (
    get_transcript_context,
    list_sessions,
    resolve_entities,
    search_summaries,
    search_transcript,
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


def _cmd_build(args: argparse.Namespace) -> int:
    config = load_campaign_config(Path(args.campaign))
    overrides: OverridesConfig | None = None
    if args.overrides is not None:
        overrides = load_overrides(Path(args.overrides))
    stats = build_corpus(
        config,
        Path(args.out),
        overrides=overrides,
        overwrite=bool(args.overwrite),
    )
    payload = {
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
        "warning_count": stats.warning_count,
        "excluded_summary_styles": stats.excluded_summary_styles,
        "skipped_session_count": stats.skipped_session_count,
        "built_at_utc": stats.built_at_utc,
    }
    print(json.dumps(payload, indent=2))
    return 0


def _cmd_inspect(args: argparse.Namespace) -> int:
    con, info = open_corpus(Path(args.corpus))
    try:
        sessions = list_sessions(con)
        entities_count = con.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
        aliases_count = con.execute("SELECT COUNT(*) FROM entity_aliases").fetchone()[0]
        warnings_count = con.execute("SELECT COUNT(*) FROM source_warnings").fetchone()[0]
    finally:
        con.close()

    print(
        f"Campaign: {info.campaign_name} ({info.campaign_id}) | audience={info.audience} | "
        f"sessions={info.session_count} | entities={entities_count} | "
        f"aliases={aliases_count} | warnings={warnings_count}"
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
    if not entities and not summaries and not passages:
        print("No matches.")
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

    p_build = sub.add_parser("build", help="Build SQLite archive + .manifest.json from captures")
    p_build.add_argument("--campaign", required=True, help="Path to campaign.toml")
    p_build.add_argument("--overrides", help="Optional path to overrides.toml")
    p_build.add_argument("--out", required=True, help="Output SQLite file path")
    p_build.add_argument("--overwrite", action="store_true", help="Overwrite existing output file")
    p_build.set_defaults(func=_cmd_build)

    p_inspect = sub.add_parser("inspect", help="Inspect a built corpus read-only")
    p_inspect.add_argument("--corpus", required=True, help="Path to built .sqlite corpus")
    p_inspect.set_defaults(func=_cmd_inspect)

    p_search = sub.add_parser("search", help="Search entities, summaries, and transcript passages")
    p_search.add_argument("--corpus", required=True, help="Path to built .sqlite corpus")
    p_search.add_argument("--session", type=int, help="Optional session number filter")
    p_search.add_argument("--limit", type=int, default=8, help="Max results per layer")
    p_search.add_argument("query", help="Search query")
    p_search.set_defaults(func=_cmd_search)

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
    except (CampaignConfigError, IngestError, BuildError, CorpusError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
