"""Red/green check for the test suite (see the Tests section of AGENTS.md).

For each mutation, copy the repo to a temp dir, break one behavior, and confirm the named
tests fail with a real failure, not an import or syntax error. Then confirm every test passes
on the unmodified copy, and that every collected test has at least one verified red.
The repo itself is never modified.

    uv run python scripts/redgreen.py tests/test_campaign_config.py
    uv run python scripts/redgreen.py --all
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PY = sys.executable

OV = "src/session_bot/ingest/overrides.py"
TR = "src/session_bot/ingest/transcription_reader.py"
BLD = "src/session_bot/ingest/builder.py"
EXT = "src/session_bot/ingest/extractor.py"
CLI = "src/session_bot/ingest/__main__.py"
CORP = "src/session_bot/knowledge/corpus.py"
RET = "src/session_bot/knowledge/retrieval.py"
OR = "src/session_bot/providers/openrouter.py"

TC = "tests/test_campaign_config.py::"
TT = "tests/test_transcription_reader.py::"
TB = "tests/test_corpus_build_and_search.py::"
TOR = "tests/test_openrouter_provider.py::"
TE = "tests/test_extractor.py::"
TS2 = "tests/test_stage2_archive_and_snapshot.py::"
BAD_CFG = f"{TC}test_unsafe_or_malformed_campaign_configs_are_rejected"
FAIL_OPEN = f"{TB}test_open_corpus_fails_closed_on_tamper_or_policy_violation"

MUTATIONS: list[tuple[str, str, str, list[str]]] = [
    (
        "config/examples/campaign.example.toml",
        'audience = "player"',
        'audience = "gm"',
        [f"{TC}test_example_campaign_toml_is_valid"],
    ),
    (
        OV,
        'raise CampaignConfigError(f"missing {self._loc(key)}")',
        "return None",
        [f"{BAD_CFG}[missing-campaign-id-toml_text0]"],
    ),
    (
        OV,
        "        if self._raw:\n",
        "        if False:\n",
        [
            f"{BAD_CFG}[unknown-top-level-toml_text1]",
            f"{BAD_CFG}[unknown-nested-player-toml_text2]",
        ],
    ),
    (
        OV,
        "if not capture_root.is_absolute():",
        "if False:",
        [f"{BAD_CFG}[relative-capture-root-toml_text3]"],
    ),
    (
        OV,
        "if audience != AUDIENCE_PLAYER:",
        "if False:",
        [f"{BAD_CFG}[non-player-audience-toml_text4]"],
    ),
    (
        OV,
        "if non_empty and not out:",
        "if False:",
        [f"{BAD_CFG}[empty-allowed-styles-toml_text5]"],
    ),
    (
        OV,
        "if style.lower() in DISALLOWED_PLAYER_STYLES:",
        "if False:",
        [f"{BAD_CFG}[gm-style-in-allowlist-toml_text6]"],
    ),
    (
        OV,
        "if type(val) is not int or val <= 0:",
        "if not isinstance(val, int) or val <= 0:",
        [f"{BAD_CFG}[bool-as-session-num-toml_text7]"],
    ),
    (
        OV,
        "if from_session is not None and to_session is not None and to_session < from_session:",
        "if False:",
        [f"{BAD_CFG}[inverted-session-range-toml_text8]"],
    ),
    (
        OV,
        "if discord_user_id is None and display_name is None:",
        "if False:",
        [f"{BAD_CFG}[player-missing-identity-toml_text9]"],
    ),
    (
        OV,
        'if "/" in dname or "\\\\" in dname or dname in {".", ".."}:',
        "if False:",
        [f"{BAD_CFG}[exclude-dir-traversal-toml_text10]"],
    ),
    (
        OV,
        "if kind not in VALID_ENTITY_KINDS:",
        "if False:",
        [f"{TC}test_overrides_toml_validation_and_character_range_resolution"],
    ),
    (
        TR,
        "if active_runs is not None and run_id not in active_runs:",
        "if False:",
        [f"{TT}test_reader_filters_runs_deduplicates_sorts_and_prefers_edited_summary"],
    ),
    (
        TR,
        "if first >= 20 and match.group(2) is not None:",
        "if match.group(2) is not None:",
        [f"{TT}test_session_number_detector_matches_digits_words_and_20_min_window"],
    ),
    (
        TR,
        "if not target.is_relative_to(obs_root) or target == obs_root:",
        "if False:",
        [f"{TT}test_obs_fallback_and_path_traversal_rejection"],
    ),
    (
        TR,
        "if session_id in seen_session_ids:",
        "if False:",
        [f"{TT}test_duplicate_session_id_across_folders_is_rejected_unless_excluded"],
    ),
    (
        TR,
        "if style_id.lower() in DISALLOWED_PLAYER_STYLES or style_id not in allowed_set:",
        "if False:",
        [f"{TB}test_audience_isolation_excludes_gm_notes_and_campaign_names_leaves_zero_trace"],
    ),
    (
        BLD,
        "    out.sort(\n        key=lambda s: (",
        "    if False:\n        out.sort(key=lambda s: (",
        [f"{TB}test_out_of_order_backfill_recomputes_chronology_and_preserves_stable_ids"],
    ),
    (
        BLD,
        "if out_path.exists() and not overwrite:",
        "if False:",
        [f"{TB}test_build_refuses_to_overwrite_existing_output_unless_explicit"],
    ),
    (
        CORP,
        'if sha != manifest.get("sha256"):',
        "if False:",
        [f"{FAIL_OPEN}[tamper_db]"],
    ),
    (
        CORP,
        'if manifest.get("audience") != expected_audience:',
        "if False:",
        [f"{FAIL_OPEN}[gm_manifest]"],
    ),
    (
        CORP,
        "expected_campaign_id is not None",
        "False",
        [f"{FAIL_OPEN}[wrong_campaign]"],
    ),
    (
        CORP,
        "if expected_sha256 is not None and sha != expected_sha256:",
        "if False:",
        [f"{FAIL_OPEN}[wrong_sha]"],
    ),
    (
        CORP,
        "if style.lower() in DISALLOWED_PLAYER_STYLES or style not in effective_allowed:",
        "if False:",
        [f"{FAIL_OPEN}[gm_row]"],
    ),
    (
        CORP,
        '"?mode=ro&immutable=1"',
        '"?mode=rwc"',
        [f"{TB}test_corpus_is_opened_read_only_and_slow_query_is_stopped"],
    ),
    (
        CORP,
        "con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, PROGRESS_STEPS)",
        "con.set_progress_handler(lambda: 0, PROGRESS_STEPS)",
        [f"{TB}test_corpus_is_opened_read_only_and_slow_query_is_stopped"],
    ),
    (
        RET,
        "tri = _trigram_query(cleaned)",
        "tri = None",
        [f"{TB}test_trigram_entity_resolution_summary_search_and_transcript_context_window"],
    ),
    (
        CLI,
        'p_build.set_defaults(func=_cmd_build)',
        'p_build.set_defaults(func=lambda _a: 1)',
        [f"{TB}test_cli_build_inspect_search_context_end_to_end"],
    ),
    (
        TR,
        'hashed_files.append(entry / "manifest.json")',
        "pass",
        [f"{TT}test_obs_only_source_hash_and_parent_manifest_warnings"],
    ),
    (
        TR,
        "sort_key = (_parse_iso_utc(completed_at or created_at), run_dir.name)",
        "sort_key = (completed_at or created_at, run_dir.name)",
        [f"{TT}test_iso8601_fractional_seconds_timestamp_sorting"],
    ),
    (
        RET,
        "bm25(summaries_fts, 0.0, 0.0, 0.0, 2.0, 1.0) AS rank",
        "bm25(summaries_fts, 2.0, 1.0) AS rank",
        [f"{TB}test_bm25_column_weights_rank_heading_and_canonical_name_higher"],
    ),
    (
        TR,
        "exclude=base.exclude or extra.exclude,",
        "exclude=extra.exclude,",
        [f"{TB}test_session_overrides_merge_field_by_field"],
    ),
    (
        RET,
        "SELECT DISTINCT e.entity_id",
        "SELECT e.entity_id",
        [f"{TB}test_resolve_entities_distinct_before_limit_and_unicode_word_re"],
    ),
    (
        CORP,
        'if manifest.get("schema_version") != SCHEMA_VERSION:',
        "if False:",
        [f"{TB}test_open_corpus_rejects_corrupt_meta_and_manifest_mismatch"],
    ),
    (
        CLI,
        "if args.limit < 1:",
        "if False:",
        [f"{TB}test_retrieval_edge_cases_limits_obs_warnings_and_negative_cli_ts"],
    ),
    (
        BLD,
        'now_utc = built_at_utc or dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")',
        'now_utc = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")',
        [f"{TB}test_build_corpus_is_byte_for_byte_deterministic"],
    ),
    (
        OR,
        '"provider": dict(PROVIDER_PREFERENCES),',
        '"provider": {},',
        [f"{TOR}test_request_body_hardcodes_zdr_and_optional_parameters"],
    ),
    (
        OR,
        'text=text,\n        input_tokens=_int_count("prompt_tokens"),',
        'text=text,\n        input_tokens=None,',
        [f"{TOR}test_openrouter_provider_parses_usage_and_never_logs_bodies"],
    ),
    (
        OR,
        "if status in _BILLING_REFUSED_STATUSES:",
        "if False:",
        [
            f"{TOR}test_openrouter_provider_classifies_http_errors[402-headers0-expected_flags0]",
            f"{TOR}test_openrouter_provider_classifies_http_errors[401-headers1-expected_flags1]",
        ],
    ),
    (
        OR,
        "if status == 429:",
        "if False:",
        [
            f"{TOR}test_openrouter_provider_classifies_http_errors[429-headers2-expected_flags2]",
        ],
    ),
    (
        OR,
        "if status >= 500:",
        "if False:",
        [
            f"{TOR}test_openrouter_provider_classifies_http_errors[503-headers3-expected_flags3]",
        ],
    ),
    (
        OR,
        "except (aiohttp.ClientError, TimeoutError):",
        "except aiohttp.ClientConnectorError:",
        [f"{TOR}test_openrouter_provider_handles_timeout_as_ambiguous_retryable"],
    ),
    (
        EXT,
        "if detected is not None and detected in chapters:",
        "if False:",
        [f"{TE}test_campaign_names_aid_prioritizes_level_and_never_leaks_unvisited_entities"],
    ),
    (
        EXT,
        "if s_str not in seg_map:\n                raise ExtractionValidationError(\n                    f\"events[{idx}] cites unknown segment_id {s_str!r}\"",
        "if False:\n                raise ExtractionValidationError(\n                    f\"events[{idx}] cites unknown segment_id {s_str!r}\"",
        [f"{TE}test_extractor_rejects_unknown_segment_ids_and_supports_single_repair"],
    ),
    (
        EXT,
        "if not force and sidecar_path.is_file():",
        "if False:",
        [f"{TE}test_extractor_incremental_cache_chunking_and_gap_overlap"],
    ),
    (
        EXT,
        "if exc.billing_refused or not exc.retryable or attempt >= MAX_TRANSIENT_RETRIES:",
        "if attempt >= MAX_TRANSIENT_RETRIES:",
        [f"{TE}test_extractor_stops_immediately_on_billing_refusal"],
    ),
    (
        EXT,
        '("confirmed" in statuses and "rejected" in statuses)',
        "False",
        [f"{TE}test_review_report_highlights_gaps_uncertain_rulings_and_conflicts"],
    ),
    (
        OV,
        "if raw_effort not in _VALID_REASONING_EFFORTS:",
        "if False:",
        [f"{TS2}test_campaign_extraction_config_and_event_overrides_validation"],
    ),
    (
        BLD,
        'if status in ("superseded", "rejected") or ev.quest_effect in (',
        "if False and (",
        [f"{TS2}test_backfill_chronological_snapshot_and_non_destructive_overrides"],
    ),
    (
        BLD,
        'if suffix.startswith("T") and suffix[1:].isdigit() and suffix in seg_by_suffix:',
        "if False:",
        [f"{TS2}test_pinning_session_num_after_extraction_remaps_segments_and_rejects_bad_ids"],
    ),
    (
        RET,
        'if status is not None:\n        filters.append("AND e.status = ?")',
        'if False:\n        filters.append("AND e.status = ?")',
        [f"{TS2}test_stage2_retrieval_operations_and_cli_benchmark"],
    ),
    (
        EXT,
        'if seq in event_seqs:\n            raise ExtractionValidationError(f"duplicate event seq {seq}")',
        'if False:\n            raise ExtractionValidationError(f"duplicate event seq {seq}")',
        [f"{TE}test_extractor_rejects_duplicate_or_nonpositive_event_seq"],
    ),
    (
        EXT,
        'if suffix.startswith("T") and suffix[1:].isdigit() and suffix in seg_by_suffix:',
        "if False:",
        [f"{TE}test_extractor_preserves_cache_hit_when_session_num_pinned"],
    ),
    (
        BLD,
        'elif status in ("superseded", "rejected"):\n                    for rk in rule_eids:',
        "elif False:\n                    for rk in rule_eids:",
        [f"{TS2}test_snapshot_evicts_superseded_rulings_and_resolved_items"],
    ),
    (
        BLD,
        "target_eid = name_kind_lookup.get((ent.kind, slugify_id(ent.canonical_name)))",
        "target_eid = None",
        [f"{TS2}test_builder_avoids_entity_slug_collision_and_merges_punctuation_variants"],
    ),
]

BAD_RED = (
    "ImportError",
    "ModuleNotFoundError",
    "SyntaxError",
    "NameError",
    "IndentationError",
    "errors during collection",
)


def copy_repo(dest: Path) -> None:
    for item in ("src", "tests", "config", "pyproject.toml"):
        src = REPO / item
        if src.is_dir():
            shutil.copytree(src, dest / item, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copy2(src, dest / item)


def run(cwd: Path, test: str) -> tuple[int, str]:
    proc = subprocess.run(
        [PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", test],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=60,
        env={"PYTHONPATH": str(cwd / "src") + ":" + str(cwd), "PATH": "/usr/bin:/bin"},
    )
    return proc.returncode, proc.stdout + proc.stderr


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("tests", nargs="*", help="test ID prefixes to verify")
    parser.add_argument("--all", action="store_true", help="verify every mutation")
    args = parser.parse_args()
    if not args.tests and not args.all:
        parser.error("name the new or changed tests to verify, or pass --all")

    def selected(test: str) -> bool:
        return args.all or any(test.startswith(prefix) for prefix in args.tests)

    chosen = [(n, m) for n, m in enumerate(MUTATIONS) if any(selected(t) for t in m[3])]
    if not chosen:
        print("no mutations target those tests; add one to MUTATIONS first")
        return 1

    problems: list[str] = []
    covered: set[str] = set()
    with tempfile.TemporaryDirectory() as tmp:
        clean = Path(tmp) / "clean"
        clean.mkdir()
        copy_repo(clean)
        check = subprocess.run(
            [PY, "-c", "import session_bot; print(session_bot.__file__)"],
            cwd=clean,
            capture_output=True,
            text=True,
            env={"PYTHONPATH": str(clean / "src")},
        )
        assert str(clean) in check.stdout, check.stdout + check.stderr

        for n, (path, old, new, tests) in chosen:
            work = Path(tmp) / f"m{n}"
            shutil.copytree(clean, work)
            target = work / path
            text = target.read_text(encoding="utf-8")
            if text.count(old) != 1:
                problems.append(f"m{n} {path}: mutation anchor found {text.count(old)} times")
                continue
            target.write_text(text.replace(old, new), encoding="utf-8")
            for test in filter(selected, tests):
                code, out = run(work, test)
                bad = [b for b in BAD_RED if b in out]
                if code != 1 or bad or f"FAILED {test}" not in out:
                    problems.append(
                        f"m{n} {test}: not a clean red (exit {code}, {bad})\n{out[-800:]}"
                    )
                else:
                    covered.add(test)
                    print(f"red   m{n:<2} {test}")
            shutil.rmtree(work)

        for test in sorted(covered):
            code, out = run(clean, test)
            if code != 0:
                problems.append(f"green failed: {test}\n{out[-800:]}")
        print(f"green {len(covered)} tests pass on the unmodified copy")

        if not args.all:
            return report(problems)
        all_ids = subprocess.run(
            [PY, "-m", "pytest", "--collect-only", "-p", "no:cacheprovider"],
            cwd=clean,
            capture_output=True,
            text=True,
            env={"PYTHONPATH": str(clean / "src") + ":" + str(clean), "PATH": "/usr/bin:/bin"},
        ).stdout.split()
        all_ids = [t for t in all_ids if "::" in t]
        assert len(all_ids) >= 20, all_ids[:5]
        print(f"collected {len(all_ids)} tests")
        missing = sorted(set(all_ids) - covered)
        if missing:
            problems.append("tests with no verified red:\n  " + "\n  ".join(missing))
    return report(problems)


def report(problems: list[str]) -> int:
    for p in problems:
        print("PROBLEM", p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
