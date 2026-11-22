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
CFG = "src/session_bot/config.py"
CRED = "src/session_bot/credentials.py"
GATE = "src/session_bot/gate.py"
ADM = "src/session_bot/admission.py"
RETN = "src/session_bot/retention.py"
ST = "src/session_bot/state.py"
BND = "src/session_bot/bounded.py"
USG = "src/session_bot/usage.py"
TRN = "src/session_bot/discord_transport.py"
PIP = "src/session_bot/pipeline.py"
TM = "src/session_bot/testmode.py"
ADMN = "src/session_bot/admin.py"
MAIN = "src/session_bot/__main__.py"
FMT = "src/session_bot/knowledge/formatting.py"
SCP = "src/session_bot/scope.py"
ANS = "src/session_bot/answering.py"

TC = "tests/test_campaign_config.py::"
TT = "tests/test_transcription_reader.py::"
TB = "tests/test_corpus_build_and_search.py::"
TOR = "tests/test_openrouter_provider.py::"
TE = "tests/test_extractor.py::"
TS2 = "tests/test_stage2_archive_and_snapshot.py::"
TPC = "tests/test_profile_config.py::"
TG = "tests/test_gate.py::"
TA = "tests/test_admission.py::"
TRN_T = "tests/test_retention.py::"
TS_T = "tests/test_state.py::"
TB_T = "tests/test_bounded.py::"
TU_T = "tests/test_usage.py::"
TTR_T = "tests/test_transport.py::"
TP_T = "tests/test_pipeline.py::"
TAD_T = "tests/test_admin.py::"
TRU_T = "tests/test_run.py::"
TS4R = "tests/test_stage4_retrieval_and_formatting.py::"
TSC = "tests/test_scope.py::"
TAN = "tests/test_answering.py::"
BAD_CFG = f"{TC}test_unsafe_or_malformed_campaign_configs_are_rejected"
BAD_PROF = f"{TPC}test_unsafe_or_malformed_profiles_are_rejected"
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
        "p_build.set_defaults(func=_cmd_build)",
        "p_build.set_defaults(func=lambda _a: 1)",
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
        "def _cmd_search(args: argparse.Namespace) -> int:\n    if args.limit < 1:",
        "def _cmd_search(args: argparse.Namespace) -> int:\n    if False:",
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
        "text=text,\n        input_tokens=None,",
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
        "        except (aiohttp.ClientError, TimeoutError):\n            raise ProviderError(\n"
        '                "OpenRouter connection failed after sending",',
        "        except aiohttp.ClientConnectorError:\n            raise ProviderError(\n"
        '                "OpenRouter connection failed after sending",',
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
        "if s_str not in seg_map:\n"
        '                raise ExtractionValidationError(f"events[{idx}] cites unknown segment_id '
        '{s_str!r}")',
        "if False:\n"
        '                raise ExtractionValidationError(f"events[{idx}] cites unknown segment_id '
        '{s_str!r}")',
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
        "if seq in event_seqs:\n"
        '            raise ExtractionValidationError(f"duplicate event seq {seq}")',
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
    # Stage 3 mutations
    (
        "config/examples/profile.example.toml",
        "paid_enabled = false",
        "paid_enabled = true",
        [f"{TPC}test_shipped_example_profile_is_valid_and_paid_mode_is_off"],
    ),
    (
        CFG,
        "        if key not in self._raw:\n"
        '            raise ProfileError(f"missing {self._where(key)}")',
        "        if False:\n            return None",
        [f"{BAD_PROF}[missing-field]"],
    ),
    (
        CFG,
        "        if self._raw:\n"
        '            unknown = ", ".join(sorted(self._where(k) for k in self._raw))',
        '        if False:\n            unknown = ""',
        [f"{BAD_PROF}[unknown-top-level-field]", f"{BAD_PROF}[unknown-nested-field]"],
    ),
    (
        CFG,
        "        if not isinstance(value, list) or not value:",
        "        if not isinstance(value, list):",
        [f"{BAD_PROF}[empty-channels]", f"{BAD_PROF}[empty-roles]"],
    ),
    (
        CFG,
        "    if guild_id in role_ids:",
        "    if False:",
        [f"{BAD_PROF}[everyone-role]"],
    ),
    (
        CFG,
        "        if type(value) is not int or value <= 0:",
        "        if not isinstance(value, int) or value < 0:",
        [f"{BAD_PROF}[zero-limit]", f"{BAD_PROF}[bool-limit]"],
    ),
    (
        CFG,
        "        if not isinstance(value, bool):",
        "        if False:",
        [f"{BAD_PROF}[paid-as-string]"],
    ),
    (
        CFG,
        "        if pattern is not None and not pattern.fullmatch(value):",
        "        if False:",
        [
            f"{BAD_PROF}[invalid-campaign-id]",
            f"{BAD_PROF}[inline-secret]",
            f"{BAD_PROF}[malformed-model-id]",
            f"{BAD_PROF}[malformed-corpus-checksum]",
        ],
    ),
    (
        CFG,
        "    if not state_path.is_absolute():",
        "    if False:",
        [f"{BAD_PROF}[relative-state-path]"],
    ),
    (
        CFG,
        "    if discord_token == openrouter_key:",
        "    if False:",
        [f"{BAD_PROF}[shared-credential]"],
    ),
    (
        CFG,
        "    if limits.min_seconds_to_dispatch >= limits.request_deadline_seconds:",
        "    if False:",
        [f"{BAD_PROF}[dispatch-margin-not-below-deadline]"],
    ),
    (
        CFG,
        '    if top.positive_int("schema_version") != SCHEMA_VERSION:',
        '    if top.positive_int("schema_version") < 1:',
        [f"{BAD_PROF}[schema-version]"],
    ),
    (
        CFG,
        "    if not corpus_path.is_absolute():",
        "    if False:",
        [f"{BAD_PROF}[relative-corpus-path]"],
    ),
    (
        CFG,
        "        if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= "
        "value <= 2:",
        "        if False:",
        [f"{BAD_PROF}[temperature-not-a-number]", f"{BAD_PROF}[temperature-out-of-range]"],
    ),
    (
        CFG,
        "        if value not in _REASONING_EFFORTS:",
        "        if False:",
        [f"{BAD_PROF}[reasoning-unknown-effort]"],
    ),
    (
        CFG,
        "    def temperature(self, key: str) -> float | None:\n        value = self._take(key)\n"
        '        if value == "omit":\n            return None',
        "    def temperature(self, key: str) -> float | None:\n        value = self._take(key)\n"
        "        if False:\n            return None",
        [f"{TPC}test_temperature_can_be_left_out_per_model"],
    ),
    (
        GATE,
        "    if not message.author_role_ids & profile.role_ids:\n        return GateDecision.DENY",
        "    if not message.author_role_ids & profile.role_ids:\n        return GateDecision.ADMIT",
        [f"{TG}test_gate[no-role]", f"{TG}test_gate[other-role]"],
    ),
    (
        GATE,
        "    if message.author_is_bot or message.webhook_id is not None:",
        "    if False:",
        [f"{TG}test_gate[other-bot]", f"{TG}test_gate[webhook]"],
    ),
    (
        GATE,
        "    if message.author_id == profile.bot_user_id:",
        "    if False:",
        [f"{TG}test_gate[itself]"],
    ),
    (
        GATE,
        "    if message.guild_id != profile.guild_id:",
        "    if False:",
        [f"{TG}test_gate[dm]", f"{TG}test_gate[other-guild]"],
    ),
    (
        GATE,
        "    if message.channel_id not in profile.channel_ids:",
        "    if False:",
        [f"{TG}test_gate[other-channel]", f"{TG}test_gate[no-role-in-other-channel-stays-silent]"],
    ),
    (
        GATE,
        "    if profile.bot_user_id not in message.mentioned_user_ids:",
        "    if False:",
        [f"{TG}test_gate[unmentioned-reply]"],
    ),
    (
        GATE,
        "    return GateDecision.ADMIT",
        "    return GateDecision.IGNORE",
        [f"{TG}test_gate[role-member-mentions-bot]"],
    ),
    (
        GATE,
        '    return re.sub(rf"<@!?{bot_user_id}>", " ", message.content).strip()',
        "    return message.content.strip()",
        [f"{TG}test_question_text_strips_only_this_bot_mentions"],
    ),
    (
        ADM,
        "        if user_id in self._outstanding:\n"
        "            return AdmissionResult.USER_OUTSTANDING, None",
        "        if False:\n            return AdmissionResult.USER_OUTSTANDING, None",
        [f"{TA}test_queue_is_bounded_and_one_request_per_user"],
    ),
    (
        ADM,
        "        if user_id in self._last_admitted:\n"
        "            return AdmissionResult.COOLDOWN, None",
        "        if False:\n            return AdmissionResult.COOLDOWN, None",
        [f"{TA}test_user_cooldown_applies_after_their_request_finishes"],
    ),
    (
        ADM,
        "                if waited > self._limits.queued_expiry_seconds:",
        "                if False:",
        [f"{TA}test_work_queued_too_long_is_dropped_without_running"],
    ),
    (
        RETN,
        "CONVERSATION_RETENTION_MONTHS = 2",
        "CONVERSATION_RETENTION_MONTHS = 1",
        [
            f"{TRN_T}test_conversation_expires_two_calendar_months_after_answer[ordinary]",
            f"{TRN_T}test_conversation_expires_two_calendar_months_after_answer[crosses-year]",
            f"{TRN_T}test_conversation_expires_two_calendar_months_after_answer[clamps-to-february]",
            f"{TRN_T}test_conversation_expires_two_calendar_months_after_answer[clamps-to-leap-day]",
        ],
    ),
    (
        ST,
        "        except sqlite3.IntegrityError:\n            return None",
        "        except sqlite3.IntegrityError:\n            return 1",
        [f"{TS_T}test_message_claim_survives_restart"],
    ),
    (
        ST,
        "        except sqlite3.DatabaseError as exc:",
        "        except sqlite3.OperationalError as exc:",
        [f"{TS_T}test_unusable_state_fails_closed[_garbage]"],
    ),
    (
        ST,
        "        if version != SCHEMA_VERSION:",
        "        if False:",
        [
            f"{TS_T}test_unusable_state_fails_closed[_future_schema]",
            f"{TS_T}test_unusable_state_fails_closed[_foreign_database]",
        ],
    ),
    (
        ST,
        "                \" WHERE status IN ('accepted', 'running')\",",
        "                \" WHERE status = 'never'\",",
        [f"{TS_T}test_restart_marks_cut_off_work_without_replaying_it"],
    ),
    (
        ST,
        '            " WHERE o.message_id = ? AND c.guild_id = ? AND c.channel_id = ?"',
        '            " WHERE o.message_id = ? AND c.guild_id != ? AND c.channel_id = ?"',
        [f"{TS_T}test_answer_lookup_is_scoped_to_channel_and_rolling_expiry"],
    ),
    (
        ST,
        "        chosen = rows[-max_recent:] if max_recent > 0 else []",
        "        chosen = list(rows)",
        [f"{TS_T}test_branch_is_root_plus_recent_ancestors_and_never_siblings"],
    ),
    (
        ST,
        '            self._conn.execute("DELETE FROM reports WHERE conversation_id = ?", '
        "(conversation_id,))",
        "            pass",
        [f"{TS_T}test_forget_also_deletes_the_conversations_audit_records_and_reports"],
    ),
    (
        ST,
        '                    "SELECT * FROM audit_records WHERE expires_at > ? ORDER BY id DESC '
        'LIMIT ?",',
        '                    "SELECT * FROM audit_records WHERE expires_at != ? ORDER BY id DESC '
        'LIMIT ?",',
        [f"{TS_T}test_audit_records_expire_and_can_be_purged"],
    ),
    (
        BND,
        '        await self._finish(attempt_id, "completed", response)',
        '        await self._finish(attempt_id, "failed", response)',
        [f"{TB_T}test_attempt_is_recorded_before_dispatch"],
    ),
    (
        BND,
        "        if attempt_id is None:\n"
        '            raise WorkLimitExceeded("paid call limit reached for this request")',
        "        if attempt_id == -1:\n"
        '            raise WorkLimitExceeded("paid call limit reached for this request")',
        [f"{TB_T}test_call_limit_cannot_be_exceeded"],
    ),
    (
        BND,
        '            await self._finish(attempt_id, "unknown")',
        '            await self._finish(attempt_id, "failed")',
        [f"{TB_T}test_stalled_call_times_out_and_is_recorded_as_unknown_billing"],
    ),
    (
        BND,
        "        if not self._paid_enabled:\n            raise PaidWorkDisabled",
        "        if False:\n            raise PaidWorkDisabled",
        [f"{TB_T}test_refused_calls_never_reach_the_provider_or_ledger[paid-mode-off]"],
    ),
    (
        BND,
        "        if request.max_output_tokens > self._limits.max_output_tokens_per_call:",
        "        if False:",
        [f"{TB_T}test_refused_calls_never_reach_the_provider_or_ledger[output-token-cap]"],
    ),
    (
        BND,
        "        if self._count_input_tokens(request) > self._limits.max_input_tokens_per_call:",
        "        if False:",
        [f"{TB_T}test_refused_calls_never_reach_the_provider_or_ledger[input-token-cap]"],
    ),
    (
        BND,
        "        if remaining < self._limits.min_seconds_to_dispatch:",
        "        if False:",
        [f"{TB_T}test_refused_calls_never_reach_the_provider_or_ledger[too-close-to-deadline]"],
    ),
    (
        BND,
        "            if not exc.rate_limited:\n                raise",
        "            if True:\n                raise",
        [
            f"{TB_T}test_rate_limited_call_gets_one_bounded_retry[retried-once]",
            f"{TB_T}test_rate_limited_call_gets_one_bounded_retry[not-retried-twice]",
        ],
    ),
    (
        BND,
        "            if self._deadline - self._monotonic() - wait < "
        "self._limits.min_seconds_to_dispatch:",
        "            if False:",
        [f"{TB_T}test_rate_limited_call_gets_one_bounded_retry[no-retry-near-deadline]"],
    ),
    (
        BND,
        "    overhead = TOOL_OVERHEAD_TOKENS if request.tools else 0",
        "    overhead = 0",
        [f"{TB_T}test_estimate_input_tokens_trips_cap_and_includes_tool_overhead"],
    ),
    (
        USG,
        '        limit_remaining=_number(data, "limit_remaining"),',
        "        limit_remaining=None,",
        [f"{TU_T}test_capped_key_shows_remaining_and_never_the_key_label"],
    ),
    (
        USG,
        '    return "unavailable" if value is None else f"${value:,.2f}"',
        '    return "$0.00" if value is None else f"${value:,.2f}"',
        [f"{TU_T}test_missing_values_are_never_shown_as_zero"],
    ),
    (
        USG,
        "    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)",
        "    day_start = now.replace(hour=1, minute=0, second=0, microsecond=0)",
        [f"{TU_T}test_times_show_in_each_readers_time_zone_but_periods_follow_utc"],
    ),
    (
        USG,
        '    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):',
        "    if False:",
        [
            f"{TU_T}test_unexpected_response_is_unavailable[None]",
            f"{TU_T}test_unexpected_response_is_unavailable[payload1]",
            f"{TU_T}test_unexpected_response_is_unavailable[payload2]",
            f"{TU_T}test_unexpected_response_is_unavailable[payload3]",
        ],
    ),
    (
        OR,
        "        if self._cached is not None and self._monotonic() - self._cached[0] < "
        "USAGE_CACHE_SECONDS:",
        "        if False:",
        [f"{TU_T}test_key_usage_service_reads_only_this_key_and_caches_for_a_minute"],
    ),
    (
        OR,
        "        if status != 200:\n"
        '            raise UsageUnavailable(f"OpenRouter HTTP {status}")',
        "        if False:\n            pass",
        [f"{TU_T}test_key_usage_service_raises_unavailable_on_http_error"],
    ),
    (
        TRN,
        "    intents.guild_messages = True",
        "    intents.guild_messages = True\n    intents.message_content = True",
        [
            f"{TTR_T}test_only_guild_and_guild_message_intents_are_enabled",
            f"{TTR_T}test_source_has_no_history_fetch_or_broad_intents",
        ],
    ),
    (
        TRN,
        "            member_cache_flags=discord.MemberCacheFlags.none(),",
        "            member_cache_flags=discord.MemberCacheFlags.all(),",
        [f"{TTR_T}test_client_keeps_no_message_or_member_cache_and_never_pings"],
    ),
    (
        TRN,
        "    if (\n        ref is not None\n"
        "        and ref.type is discord.MessageReferenceType.default\n"
        "        and ref.channel_id == message.channel.id\n    ):",
        "    if ref is not None:",
        [f"{TTR_T}test_only_same_channel_replies_carry_a_reference"],
    ),
    (
        TRN,
        "    if message.type not in _HANDLED_TYPES:",
        "    if False:",
        [f"{TTR_T}test_system_messages_are_dropped_and_roleless_authors_have_no_roles"],
    ),
    (
        TRN,
        "    while len(rest) > limit:",
        "    while False:",
        [
            f"{TTR_T}test_split_respects_the_limit_and_paragraph_boundaries",
            f"{TTR_T}test_sender_replies_once_without_pings_or_previews",
            f"{TTR_T}test_sender_reports_parts_posted_before_a_failure",
        ],
    ),
    (
        TRN,
        "                    await channel.typing()",
        "                    pass",
        [f"{TTR_T}test_typing_is_refreshed_until_the_block_ends"],
    ),
    (
        TRN,
        "        task = asyncio.create_task(keep_typing())",
        "        await channel.typing()\n        task = asyncio.create_task(keep_typing())",
        [f"{TTR_T}test_typing_failure_never_stops_the_answer"],
    ),
    (
        TRN,
        "        return bool({role.id for role in member.roles} & self._profile.role_ids)",
        "        return not bool({role.id for role in member.roles} & self._profile.role_ids)",
        [
            f"{TTR_T}test_role_recheck_fails_closed[has-role]",
            f"{TTR_T}test_role_recheck_fails_closed[role-removed]",
        ],
    ),
    (
        TRN,
        "        if guild is None:\n            return False",
        "        if guild is None:\n            return True",
        [f"{TTR_T}test_role_recheck_fails_closed[server-unavailable]"],
    ),
    (
        TRN,
        "        except (discord.HTTPException, aiohttp.ClientError, TimeoutError) as exc:\n"
        '            log.warning("role recheck failed: %s", type(exc).__name__)\n'
        "            return False",
        "        except (discord.HTTPException, aiohttp.ClientError, TimeoutError):\n"
        "            return True",
        [f"{TTR_T}test_role_recheck_fails_closed[left-server]"],
    ),
    (
        TRN,
        "        if user is None or user.id != self.profile.bot_user_id:",
        "        if False:",
        [f"{TTR_T}test_wrong_bot_identity_shuts_down_and_handles_nothing"],
    ),
    (
        PIP,
        "        if decision is GateDecision.DENY:",
        "        if False:",
        [
            f"{TP_T}test_unauthorized_mention_gets_fixed_reply_once_and_costs_nothing",
            f"{TP_T}test_messages_from_users_without_the_role_are_never_audited",
        ],
    ),
    (
        PIP,
        "        if invocation_id is None:\n            return",
        "        if invocation_id is None:\n            invocation_id = 1",
        [f"{TP_T}test_redelivered_message_after_restart_is_not_answered_again"],
    ),
    (
        PIP,
        "        if (now - message.created_at).total_seconds() > "
        "profile.limits.max_event_age_seconds:",
        "        if False:",
        [f"{TP_T}test_stale_event_is_ignored"],
    ),
    (
        PIP,
        "        if not await s.still_authorized(message):\n"
        '            await self._set_status(invocation_id, "rejected")\n'
        '            await self._audit(message, invocation_id, question, "rejected", '
        '"role-revoked")',
        '        if False:\n            await self._set_status(invocation_id, "rejected")\n'
        '            await self._audit(message, invocation_id, question, "rejected", '
        '"role-revoked")',
        [f"{TP_T}test_author_who_lost_the_role_gets_no_answer[revoked-while-queued]"],
    ),
    (
        PIP,
        "        if not await s.still_authorized(message):\n"
        '            await self._set_status(invocation_id, "rejected")\n'
        "            await self._audit(\n                message,\n"
        '                invocation_id,\n                question,\n                "rejected",\n'
        '                "role-revoked-before-posting",',
        '        if False:\n            await self._set_status(invocation_id, "rejected")\n'
        "            await self._audit(\n                message,\n"
        '                invocation_id,\n                question,\n                "rejected",\n'
        '                "role-revoked-before-posting",',
        [f"{TP_T}test_author_who_lost_the_role_gets_no_answer[revoked-before-posting]"],
    ),
    (
        PIP,
        "        except PaidWorkDisabled:",
        "        except TimeoutError:",
        [f"{TP_T}test_paid_mode_off_and_oversized_questions_never_reach_the_provider"],
    ),
    (
        PIP,
        "            await s.state.call(lambda st: st.record_posted(turn, sent, failed_at, "
        "renew=False))",
        "            await s.state.call(lambda st: st.record_posted(turn, sent, failed_at, "
        "renew=True))",
        [f"{TP_T}test_partially_sent_answer_keeps_its_parts_linked_but_does_not_renew_retention"],
    ),
    (
        PIP,
        "        if command == USAGE_COMMAND:",
        "        if False:",
        [f"{TP_T}test_usage_command_needs_no_model_and_works_while_paused"],
    ),
    (
        PIP,
        "        if command == HELP_COMMAND:",
        "        if False:",
        [f"{TP_T}test_help_command_explains_the_bot_without_a_model_call"],
    ),
    (
        PIP,
        "        if self._paid_blocked:",
        "        if False:",
        [f"{TP_T}test_refused_key_pauses_answering_until_usage_shows_allowance"],
    ),
    (
        PIP,
        "        if not outcome.is_session_answer:",
        "        if False:",
        [f"{TP_T}test_refusals_are_sent_but_not_saved"],
    ),
    (
        PIP,
        "            await self._reply(message, outcome.text)",
        "            await self._static(message, outcome.text)",
        [f"{TP_T}test_answer_path_replies_are_not_held_back_by_the_static_reply_limit"],
    ),
    (
        PIP,
        "            async with s.sender.typing(message.channel_id):\n"
        "                outcome = await s.answerer(AnswerRequest(question, history), caller)",
        "            outcome = await s.answerer(AnswerRequest(question, history), caller)",
        [f"{TP_T}test_typing_is_shown_while_the_answer_is_worked_out"],
    ),
    (
        PIP,
        "            parent = await s.state.call(\n"
        "                lambda st: st.find_answer_turn(guild_id, message.channel_id, ref, now)\n"
        "            )",
        "            parent = None",
        [
            f"{TP_T}test_answer_is_posted_and_a_mentioned_reply_continues_the_conversation",
            f"{TP_T}test_follow_up_receives_its_branch_and_evidence_is_saved",
        ],
    ),
    (
        PIP,
        "        if not s.profile.audit_enabled:\n            return",
        "        if s.profile.audit_enabled:\n            return",
        [
            f"{TP_T}test_audit_records_answers_and_refusals_with_their_reasons",
            f"{TP_T}test_nothing_is_audited_when_audit_mode_is_off",
        ],
    ),
    (
        PIP,
        '        if command == REPORT_COMMAND or command.startswith(REPORT_COMMAND + " "):',
        "        if False:",
        [
            f"{TP_T}test_report_is_saved_even_when_its_reply_is_rate_limited",
            f"{TP_T}test_report_flags_an_answer_without_a_model_call",
        ],
    ),
    (
        TM,
        '    if question.lower().startswith("long test"):',
        "    if False:",
        [f"{TP_T}test_stage3_testmode_answers_echo_and_support_long_splits_without_ai"],
    ),
    (
        ADMN,
        '    if args.command == "validate":',
        "    if False:",
        [f"{TAD_T}test_validate_reports_valid_profile_without_state_db"],
    ),
    (
        ADMN,
        '        if not args.yes:\n            print("Re-run with --yes to delete it.")\n'
        "            return 1",
        "        if False:\n            return 1",
        [f"{TAD_T}test_forget_needs_confirmation_and_deletes_only_that_conversation"],
    ),
    (
        ADMN,
        "    if not profile.state_path.exists():",
        "    if False:",
        [f"{TAD_T}test_forget_does_not_create_a_missing_state_database"],
    ),
    (
        MAIN,
        "        if not args.test_answers:\n"
        "            openrouter_key = read_credential(profile.openrouter_key_credential)",
        "        if False:\n            openrouter_key = None",
        [f"{TRU_T}test_bot_refuses_to_start_without_its_credentials_and_corpus[no-openrouter-key]"],
    ),
    (
        MAIN,
        "    if not args.test_answers:\n        try:\n            corpus = open_corpus(",
        "    if False:\n        try:\n            corpus = open_corpus(",
        [f"{TRU_T}test_bot_refuses_to_start_without_its_credentials_and_corpus[corpus-missing]"],
    ),
    (
        MAIN,
        "        token = read_credential(profile.discord_token_credential)",
        '        token = "fake"',
        [f"{TRU_T}test_bot_refuses_to_start_without_its_credentials_and_corpus[no-discord-token]"],
    ),
    (
        CRED,
        '    if not value.isprintable() or " " in value:',
        "    if False:",
        [f"{TRU_T}test_credential_with_paste_markers_is_rejected_without_revealing_it"],
    ),
    (
        ST,
        '            conn.execute("PRAGMA cache_size = -4000")',
        '            conn.execute("PRAGMA cache_size = -2000")',
        [f"{TS_T}test_state_database_caps_sqlite_page_cache"],
    ),
    (
        ST,
        "                self._conn.execute(\n"
        '                    "UPDATE audit_records SET expires_at = MAX(expires_at, ?)"\n'
        '                    " WHERE conversation_id = ?",\n'
        "                    (expiry, turn.conversation_id),\n                )\n"
        "                self._conn.execute(\n"
        '                    "UPDATE reports SET expires_at = MAX(expires_at, ?) WHERE '
        'conversation_id = ?",\n                    (expiry, turn.conversation_id),\n'
        "                )",
        "                pass",
        [f"{TS_T}test_linked_audit_and_reports_share_rolling_conversation_retention"],
    ),
    (
        ST,
        "        return expiry if row is None else max(str(row[0]), expiry)",
        "        return expiry",
        [f"{TS_T}test_linked_audit_and_reports_share_rolling_conversation_retention"],
    ),
    (
        ST,
        '                "DELETE FROM conversations WHERE expires_at <= ?",',
        "                \"DELETE FROM conversations WHERE expires_at < ''\",",
        [f"{TS_T}test_linked_audit_and_reports_share_rolling_conversation_retention"],
    ),
    (
        ST,
        "            if metadata_retention_days is not None:",
        "            if False:",
        [f"{TS_T}test_purge_expired_deletes_old_terminal_invocations_and_attempts_only"],
    ),
    (
        ADMN,
        "                now, metadata_retention_days=profile.metadata_retention_days",
        "                now, metadata_retention_days=60",
        [
            f"{TAD_T}test_purge_expired_cli_deletes_expired_conversations_audits_reports_and_metadata"
        ],
    ),
    (
        TRN,
        "        finally:\n            task.cancel()\n"
        "            with contextlib.suppress(asyncio.CancelledError):\n                await task",
        "        finally:\n            task.cancel()",
        [f"{TTR_T}test_typing_context_awaits_task_cancellation_on_exit"],
    ),
    # Stage 4: retrieval extensions, formatting, scope, answering, and wiring
    (
        RET,
        '    order = "DESC" if limit is not None else "ASC"',
        '    order = "ASC"',
        [f"{TS4R}test_list_sessions_filters_range_limit_and_populates_stopping_point"],
    ),
    (
        RET,
        "        \"AND LOWER(ts.speaker_label) LIKE '%' || LOWER(?) || '%' ESCAPE '\\\\'\"",
        "        \"AND (1 = 1 OR LOWER(ts.speaker_label) LIKE '%' || LOWER(?) || '%' ESCAPE "
        "'\\\\')\"",
        [f"{TS4R}test_search_summaries_range_and_search_transcript_speaker_filter"],
    ),
    (
        RET,
        "            WHERE ss.section_id IN ({placeholders})",
        "            WHERE 1 = 0 AND ss.section_id IN ({placeholders})",
        [f"{TS4R}test_get_evidence_by_ids_reloads_all_record_types"],
    ),
    (
        RET,
        "        if has_ruling and (\n",
        "        if False and (\n",
        [f"{TS4R}test_first_pass_scan_resolves_entities_aliases_sessions_and_exhaustive_scans"],
    ),
    (
        FMT,
        '    text = _MENTION_RE.sub("@\\u200b\\\\1", text)',
        "    pass",
        [f"{TS4R}test_formatting_neutralizes_mentions_and_formats_trusted_sources"],
    ),
    (
        SCP,
        "    if any(p.search(question) for p in _NOT_SESSION):",
        "    if False:",
        [
            f"{TSC}test_local_screen_routes_session_rulings_rules_spoilers_and_abuse[creative-writing-even-with-entity-and-history]",
            f"{TSC}test_local_screen_routes_session_rulings_rules_spoilers_and_abuse[prompt-injection]",
        ],
    ),
    (
        SCP,
        "    if any(p.search(question) for p in _SPOILER):",
        "    if False:",
        [
            f"{TSC}test_local_screen_routes_session_rulings_rules_spoilers_and_abuse[future-adventure-spoiler]",
            f"{TSC}test_local_screen_routes_session_rulings_rules_spoilers_and_abuse[gm-notes-spoiler]",
            f"{TSC}test_local_screen_routes_session_rulings_rules_spoilers_and_abuse[unvisited-rooms]",
            f"{TAN}test_spoiler_isolation_excludes_gm_notes_and_campaign_names_from_corpus_and_engine",
        ],
    ),
    (
        SCP,
        "    if any(p.search(question) for p in _HOUSE_RULE_CUE):",
        "    if False:",
        [
            f"{TSC}test_local_screen_routes_session_rulings_rules_spoilers_and_abuse[house-rule-allowed]",
            f"{TSC}test_local_screen_routes_session_rulings_rules_spoilers_and_abuse[table-ruling-allowed]",
        ],
    ),
    (
        SCP,
        "    if any(p.search(question) for p in _SESSION_CUE):",
        "    if False:",
        [
            f"{TSC}test_local_screen_routes_session_rulings_rules_spoilers_and_abuse[where-we-left-off]",
        ],
    ),
    (
        SCP,
        "        or first_pass.wants_campaign_state\n",
        "        or False\n",
        [
            f"{TSC}test_local_screen_routes_session_rulings_rules_spoilers_and_abuse[campaign-state-cue]",
        ],
    ),
    (
        SCP,
        "    if (\n        first_pass.entities\n",
        "    if (\n        False\n",
        [
            f"{TSC}test_local_screen_routes_session_rulings_rules_spoilers_and_abuse[spotted-entity]",
        ],
    ),
    (
        SCP,
        "    if any(p.search(question) for p in _GENERIC_RULES):",
        "    if False:",
        [
            f"{TSC}test_local_screen_routes_session_rulings_rules_spoilers_and_abuse[build-optimization]",
            f"{TSC}test_local_screen_routes_session_rulings_rules_spoilers_and_abuse[raw-rulebook-mechanic]",
        ],
    ),
    (
        SCP,
        "    if has_history:\n        return Scope.ALLOW",
        "    if False:\n        return Scope.ALLOW",
        [
            f"{TSC}test_local_screen_routes_session_rulings_rules_spoilers_and_abuse[followup-with-history]",
        ],
    ),
    (
        SCP,
        "    return Scope.AMBIGUOUS",
        "    return Scope.ALLOW",
        [
            f"{TSC}test_local_screen_routes_session_rulings_rules_spoilers_and_abuse[uncued-sends-to-classifier]",
        ],
    ),
    (
        SCP,
        '    return {\n        "allow": Scope.ALLOW,\n        "clarify": Scope.CLARIFY,\n'
        '        "generic_rules": Scope.GENERIC_RULES,\n        "spoiler": Scope.SPOILER,\n'
        "    }.get(str(decision), Scope.DENY)",
        '    return {\n        "allow": Scope.DENY,\n        "clarify": Scope.DENY,\n'
        '        "generic_rules": Scope.DENY,\n        "spoiler": Scope.DENY,\n'
        "    }.get(str(decision), Scope.ALLOW)",
        [
            f"{TSC}test_classifier_decision_parses_and_fails_closed[allow]",
            f"{TSC}test_classifier_decision_parses_and_fails_closed[clarify]",
            f"{TSC}test_classifier_decision_parses_and_fails_closed[generic-rules]",
            f"{TSC}test_classifier_decision_parses_and_fails_closed[spoiler]",
            f"{TSC}test_classifier_decision_parses_and_fails_closed[deny]",
            f"{TSC}test_classifier_decision_parses_and_fails_closed[unknown]",
        ],
    ),
    (
        SCP,
        "    except ValueError:\n        return Scope.DENY",
        "    except ValueError:\n        return Scope.ALLOW",
        [f"{TSC}test_classifier_decision_parses_and_fails_closed[malformed]"],
    ),
    (
        ANS,
        "        if decision is not Scope.ALLOW:",
        "        if False:",
        [
            f"{TAN}test_local_screen_refuses_without_any_paid_call[creative-writing]",
            f"{TAN}test_local_screen_refuses_without_any_paid_call[prompt-injection]",
            f"{TAN}test_local_screen_refuses_without_any_paid_call[future-spoilers]",
            f"{TAN}test_local_screen_refuses_without_any_paid_call[gm-notes]",
            f"{TAN}test_local_screen_refuses_without_any_paid_call[generic-rules]",
            f"{TAN}test_ambiguous_question_uses_classifier_and_fails_closed[malformed-fails-closed]",
            f"{TAN}test_ambiguous_question_uses_classifier_and_fails_closed[deny]",
            f"{TAN}test_ambiguous_question_uses_classifier_and_fails_closed[clarify]",
            f"{TAN}test_ambiguous_question_uses_classifier_and_fails_closed[generic-rules]",
            f"{TAN}test_ambiguous_question_uses_classifier_and_fails_closed[spoiler]",
        ],
    ),
    (
        ANS,
        "        if full and ev.evidence_segment_ids:",
        "        if False and ev.evidence_segment_ids:",
        [f"{TAN}test_session_question_hydrates_segments_and_formats_trusted_sources"],
    ),
    (
        ANS,
        "        for scan in first.exhaustive_scans:",
        "        for scan in ():",
        [f"{TAN}test_exhaustive_house_rules_query_seeds_scan_and_gap_warnings"],
    ),
    (
        ANS,
        "        if first.wants_campaign_state:",
        "        if False:",
        [f"{TAN}test_where_did_we_leave_off_loads_campaign_state_and_stopping_point"],
    ),
    (
        ANS,
        "        for call in response.tool_calls[:PLANNER_TOOL_OPS]:",
        "        for call in response.tool_calls:",
        [f"{TAN}test_planner_tool_calls_are_capped_and_all_tools_dispatch_safely"],
    ),
    (
        ANS,
        "            if total + len(block) > budget_chars:",
        "            if False:",
        [f"{TAN}test_answer_request_fits_input_token_budget_with_repair_headroom"],
    ),
    (
        ANS,
        "        if carried:\n            carried_slice = carried[:CARRIED_EVIDENCE]",
        "        if False:\n            carried_slice = carried[:CARRIED_EVIDENCE]",
        [
            f"{TAN}test_followup_reloads_carried_evidence_from_corpus_and_blocks_followup_abuse",
            f"{TAN}test_pipeline_integration_with_engine_retry_branching_and_restart_dedup",
        ],
    ),
    (
        ANS,
        "        if bad:\n            fix_lines = [",
        "        if False:\n            fix_lines = [",
        [
            f"{TAN}test_invalid_citation_gets_one_repair[still-invalid]",
            f"{TAN}test_invalid_citation_gets_one_repair[fixed]",
        ],
    ),
    (
        ANS,
        "            except (WorkLimitExceeded, ProviderError, TimeoutError) as exc:",
        "            except TimeoutError as exc:",
        [f"{TAN}test_no_repair_beyond_call_limit"],
    ),
    (
        ANS,
        '    if not valid:\n        if status == "clarify":',
        '    if False:\n        if status == "clarify":',
        [f"{TAN}test_uncited_reply_never_posts_model_prose_and_clarification_escapes_mentions"],
    ),
    (
        ANS,
        '        if result.get("status") == "out_of_scope":',
        "        if False:",
        [f"{TAN}test_model_out_of_scope_refusal_posts_fixed_text_without_repair"],
    ),
    (
        ANS,
        "        planner_tokens = (\n            PLANNER_OUTPUT_TOKENS\n"
        "            if self._models.answer_reasoning is None\n"
        "            else self._limits.max_output_tokens_per_call\n        )",
        "        planner_tokens = PLANNER_OUTPUT_TOKENS",
        [f"{TAN}test_reasoning_effort_and_per_model_temperatures_are_forwarded"],
    ),
    (
        MAIN,
        "            answerer = engine",
        "            answerer = stage3_answerer",
        [f"{TRU_T}test_serve_wires_session_answer_engine_when_corpus_is_present"],
    ),
    (
        RET,
        "        if len(session_nums) == 1 and session_from is None and session_to is None:\n"
        "            session_from = session_nums[0]\n            session_to = session_nums[0]",
        "        if session_nums and session_from is None and session_to is None:\n"
        "            session_from = session_nums[0]\n            session_to = session_nums[-1]",
        [f"{TS4R}test_first_pass_scan_resolves_entities_aliases_sessions_and_exhaustive_scans"],
    ),
    (
        RET,
        "        if unnumbered_count > 0:\n"
        '            scope = f"{scope} + {unnumbered_count} unnumbered"',
        '        if False:\n            scope = f"{scope} + {unnumbered_count} unnumbered"',
        [f"{TS4R}test_unnumbered_session_included_in_scan_coverage_note"],
    ),
    (
        RET,
        "        scenes=scenes,",
        "        scenes=(),",
        [f"{TS4R}test_get_evidence_by_ids_reloads_all_record_types"],
    ),
    (
        ANS,
        "                repair_budget > 0\n                and estimate_input_tokens(repair) > "
        "self._limits.max_input_tokens_per_call",
        "                False\n                and estimate_input_tokens(repair) > "
        "self._limits.max_input_tokens_per_call",
        [f"{TAN}test_repair_call_fits_input_token_budget_with_dense_reply_and_many_bad_citations"],
    ),
    (
        ANS,
        '            if "CAMPAIGN-STATE" in carried_slice and not first.wants_campaign_state:',
        "            if False:",
        [f"{TAN}test_followup_reloads_carried_evidence_from_corpus_and_blocks_followup_abuse"],
    ),
    (
        ANS,
        "            first = replace(\n                current,\n"
        "                entities=merged_entities,\n                session_nums=session_nums,\n"
        "            )",
        "            first = await self._run(\n                first_pass_scan,\n"
        "                self._con,\n"
        '                "\\n".join([t.question for t in request.history] + [request.question]),\n'
        "            )",
        [f"{TAN}test_followup_does_not_inherit_ancestor_session_range_or_exhaustive_scans"],
    ),
    (
        ANS,
        "        for scene in overview.scenes:\n            packet.add_scene(scene, full=True)",
        "        for scene in overview.scenes:\n            packet.add_scene(scene, full=False)",
        [f"{TAN}test_session_overview_scenes_are_full_citable_evidence"],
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
