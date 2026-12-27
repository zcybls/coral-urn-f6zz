# Offline validation of paper-evidence-talk

All three Python commands ran from the package root with bytecode disabled. Temporary workspaces
were kept inside the package and removed on exit. The blocks below include the full console output,
with line endings normalized. The exception and missing-field messages inside passing tests are
intentional fault injections.

The smoke demo rendered two slides with a 60-second schedule. Twelve probes passed. The full suite
passed 115 tests, including the original 71 methods and 44 new methods, with zero failures, errors or skips.
The original 71 methods also passed before editing in 44.039 seconds.

## Smoke demo

```powershell
python -B demo\smoke_demo.py
```

Exit code `0`.

```text
{"slide_count": 2, "max_slides": null, "duration_seconds": 60, "starter": "talk.starter.json", "warnings": []}
Two slides and 60 seconds verified, including a standalone replay.
Proof mode: render | WCAG minimum: 4.8587
```

## Guardrail probes

```powershell
python -B demo\guardrail_probes.py
```

Exit code `0`.

```text
PASS 01 citations, Fig. 1 and two-sentence narration
PASS 02 main finding beside an untested scale-up
PASS 03 invented nonnumeric quotation
PASS 04 genuine quotation on the wrong physical page
PASS 05 changed measurements and units in titles, beats and speech
PASS 06 group swaps in bilingual prose, native charts and tables
PASS 07 reversed scope, significance and single-sample claims
PASS 08 percentage points and rounded relative gain with provenance
PASS 09 wrong arithmetic, invented baseline and exaggerated doubling
PASS 10 prior attribution, cover ID, copied speech and slide budget
PASS 11 300 DPI vector crops, edited workbook and edited three-rule table
PASS 12 template safety, Chinese labels and --finalize-values verification
GUARDRAIL PROBES: 12/12 passed
```

## Unit tests

```powershell
python -B -m unittest discover -s tests -v
```

Exit code `0`.

```text
test_bad_contract_data_never_confirms_an_empty_delivery (test_assemble_briefing.OutputChecks.test_bad_contract_data_never_confirms_an_empty_delivery) ... ok
test_closed_schema_rejects_escape_and_missing_fields (test_assemble_briefing.OutputChecks.test_closed_schema_rejects_escape_and_missing_fields) ... ok
test_named_artifacts_and_optional_schema_fields (test_assemble_briefing.OutputChecks.test_named_artifacts_and_optional_schema_fields) ... ok
test_presence_tracks_real_files_and_does_not_override_review (test_assemble_briefing.OutputChecks.test_presence_tracks_real_files_and_does_not_override_review) ... ok
test_cli_help_without_optional_libraries (test_assemble_briefing.PaperTalk.test_cli_help_without_optional_libraries) ... ok
test_early_contract_and_immutable_case (test_assemble_briefing.PaperTalk.test_early_contract_and_immutable_case) ... ok
test_editable_table_and_contrast_on_dark_template (test_assemble_briefing.PaperTalk.test_editable_table_and_contrast_on_dark_template) ... ok
test_optional_timeout_and_repeated_cue_are_warnings (test_assemble_briefing.PaperTalk.test_optional_timeout_and_repeated_cue_are_warnings) ... ok
test_render_reopen_and_delivery (test_assemble_briefing.PaperTalk.test_render_reopen_and_delivery) ... ok
test_repeated_notes_and_unverified_claims_refused (test_assemble_briefing.PaperTalk.test_repeated_notes_and_unverified_claims_refused) ... ok
test_rollback_keeps_the_best_proof (test_assemble_briefing.PaperTalk.test_rollback_keeps_the_best_proof) ... ok
test_template_xml_roundtrip_and_no_autofit (test_assemble_briefing.PaperTalk.test_template_xml_roundtrip_and_no_autofit) ... ok
test_time_weights_and_fixed_schedule (test_assemble_briefing.PaperTalk.test_time_weights_and_fixed_schedule) ... ok
test_utf16_readonly_paper_and_notes_without_powerpoint (test_assemble_briefing.PaperTalk.test_utf16_readonly_paper_and_notes_without_powerpoint) ... Install python-pptx to build the editable talk. Evidence and notes are available.
Unresolved result fields: deck, previews
ok
test_worksheet_and_wireframe_do_not_publish_scratch (test_assemble_briefing.PaperTalk.test_worksheet_and_wireframe_do_not_publish_scratch) ... ok
test_wrong_sign_or_swapped_groups_stops_publication (test_assemble_briefing.PaperTalk.test_wrong_sign_or_swapped_groups_stops_publication) ... ok
test_advisory_brief_cannot_change_contract_or_force_free_text_numbers (test_briefing_upgrade.BriefingUpgrade.test_advisory_brief_cannot_change_contract_or_force_free_text_numbers) ... ok
test_annotations_optional_task_and_dark_default_cover (test_briefing_upgrade.BriefingUpgrade.test_annotations_optional_task_and_dark_default_cover) ... ok
test_bilingual_matrix_survives_plan_build_and_verification (test_briefing_upgrade.BriefingUpgrade.test_bilingual_matrix_survives_plan_build_and_verification) ... ok
test_chinese_badges_and_paraphrase_label (test_briefing_upgrade.BriefingUpgrade.test_chinese_badges_and_paraphrase_label) ... ok
test_cli_plan_check_runs_without_site_packages (test_briefing_upgrade.BriefingUpgrade.test_cli_plan_check_runs_without_site_packages) ... ok
test_distinct_cue_explains_a_long_metric_and_rejects_reading_bullets (test_briefing_upgrade.BriefingUpgrade.test_distinct_cue_explains_a_long_metric_and_rejects_reading_bullets) ... ok
test_explicit_image_fill_keeps_its_relationship (test_briefing_upgrade.BriefingUpgrade.test_explicit_image_fill_keeps_its_relationship) ... ok
test_gradient_template_is_inherited_and_content_avoids_decorations (test_briefing_upgrade.BriefingUpgrade.test_gradient_template_is_inherited_and_content_avoids_decorations) ... ok
test_identifier_in_chinese_or_cover_speech_is_blocked (test_briefing_upgrade.BriefingUpgrade.test_identifier_in_chinese_or_cover_speech_is_blocked) ... ok
test_page_numbers_cannot_supply_missing_computation_operands (test_briefing_upgrade.BriefingUpgrade.test_page_numbers_cannot_supply_missing_computation_operands) ... ok
test_restricted_png_previews_and_audits_match (test_briefing_upgrade.BriefingUpgrade.test_restricted_png_previews_and_audits_match) ... ok
test_standalone_png_separate_from_the_cited_text (test_briefing_upgrade.BriefingUpgrade.test_standalone_png_separate_from_the_cited_text) ... ok
test_allowlist_reroute_and_non_mapping_issue (test_delivery_values.DeliveryValues.test_allowlist_reroute_and_non_mapping_issue) ... Inspect unmatched rows
Unresolved result fields: ratio
ok
test_incomplete_claim_wrong_case_wrong_type_and_changed_artifact (test_delivery_values.DeliveryValues.test_incomplete_claim_wrong_case_wrong_type_and_changed_artifact) ... Unresolved result fields: details, enabled, note, ratio, values
ok
test_linked_output_is_rejected_before_writing (test_delivery_values.DeliveryValues.test_linked_output_is_rejected_before_writing) ... ok
test_mid_publish_error_restores_previous_artifacts_and_receipt (test_delivery_values.DeliveryValues.test_mid_publish_error_restores_previous_artifacts_and_receipt) ... Simulated interruption
ok
test_nested_defaults_dotted_fields_and_verified_type_conflict (test_delivery_values.DeliveryValues.test_nested_defaults_dotted_fields_and_verified_type_conflict) ... Unresolved result fields: fit.p, policy.version
Unresolved result fields: n
ok
test_open_draft_rerun_and_typed_finalize (test_delivery_values.DeliveryValues.test_open_draft_rerun_and_typed_finalize) ... Unresolved result fields: details, enabled, note, ratio, values
Unresolved result fields: details, enabled, note, ratio, values
ok
test_parent_escape_rejected_before_writing (test_delivery_values.DeliveryValues.test_parent_escape_rejected_before_writing) ... ok
test_chart_corruption_stops_release (test_empirical_bars.NativeBars.test_chart_corruption_stops_release) ... ok
test_cli_audits_without_site_packages (test_empirical_bars.NativeBars.test_cli_audits_without_site_packages) ... ok
test_reject_bad_categories_and_inexact_data (test_empirical_bars.NativeBars.test_reject_bad_categories_and_inexact_data) ... ok
test_signed_worksheet_cache_and_native_columns (test_empirical_bars.NativeBars.test_signed_worksheet_cache_and_native_columns) ... ok
test_singleton_and_zero_only_ranges (test_empirical_bars.NativeBars.test_singleton_and_zero_only_ranges) ... ok
test_workbook_only_tampering_fails_with_intact_cache (test_empirical_bars.NativeBars.test_workbook_only_tampering_fails_with_intact_cache) ... ok
test_corrupt_encrypted_blank_and_nonuniform_scans_are_distinguished (test_intake_upgrade.IntakeUpgrade.test_corrupt_encrypted_blank_and_nonuniform_scans_are_distinguished) ... ok
test_english_brief_and_ambiguous_requirements_remain_advisory (test_intake_upgrade.IntakeUpgrade.test_english_brief_and_ambiguous_requirements_remain_advisory) ... ok
test_independent_images_keep_pixels_and_original_input (test_intake_upgrade.IntakeUpgrade.test_independent_images_keep_pixels_and_original_input) ... ok
test_language_precedence_and_chinese_starter (test_intake_upgrade.IntakeUpgrade.test_language_precedence_and_chinese_starter) ... ok
test_layout_order_master_header_footer_and_theme_mapping (test_intake_upgrade.IntakeUpgrade.test_layout_order_master_header_footer_and_theme_mapping) ... ok
test_multicolumn_pdf_raster_vector_and_rotation (test_intake_upgrade.IntakeUpgrade.test_multicolumn_pdf_raster_vector_and_rotation) ... ok
test_structured_text_and_tex_preserve_auditable_pages (test_intake_upgrade.IntakeUpgrade.test_structured_text_and_tex_preserve_auditable_pages) ... ok
test_task_suggestions_are_separate_from_structured_limits (test_intake_upgrade.IntakeUpgrade.test_task_suggestions_are_separate_from_structured_limits) ... ok
test_autofit_conflict_and_east_asian_font (test_paper_intake.IntakeAndRelease.test_autofit_conflict_and_east_asian_font) ... ok
test_cover_already_counts_and_conflicts_block (test_paper_intake.IntakeAndRelease.test_cover_already_counts_and_conflicts_block) ... ok
test_first_notes_preserve_exact_design_inventory (test_paper_intake.IntakeAndRelease.test_first_notes_preserve_exact_design_inventory) ... ok
test_inspect_starter_uses_real_relative_paths_and_reopens_the_built_talk (test_paper_intake.IntakeAndRelease.test_inspect_starter_uses_real_relative_paths_and_reopens_the_built_talk) ... ok
test_integer_counts_and_durations_at_all_levels (test_paper_intake.IntakeAndRelease.test_integer_counts_and_durations_at_all_levels) ... ok
test_missing_mandatory_proof_blocks (test_paper_intake.IntakeAndRelease.test_missing_mandatory_proof_blocks) ... ok
test_notes_cannot_clone_multiple_bullets (test_paper_intake.IntakeAndRelease.test_notes_cannot_clone_multiple_bullets) ... ok
test_optional_renderer_and_explicit_allowlist (test_paper_intake.IntakeAndRelease.test_optional_renderer_and_explicit_allowlist) ... ok
test_pdf_page_index_and_missing_fonts (test_paper_intake.IntakeAndRelease.test_pdf_page_index_and_missing_fonts) ... ok
test_physical_pages_and_caption_digest (test_paper_intake.IntakeAndRelease.test_physical_pages_and_caption_digest) ... ok
test_potx_dark_background_and_relationship_lock (test_paper_intake.IntakeAndRelease.test_potx_dark_background_and_relationship_lock) ... ok
test_schematic_separation_and_prior_baseline (test_paper_intake.IntakeAndRelease.test_schematic_separation_and_prior_baseline) ... ok
test_starting_deck_change_log_and_nested_name (test_paper_intake.IntakeAndRelease.test_starting_deck_change_log_and_nested_name) ... ok
test_summary_warning_keeps_slide_and_native_data (test_paper_intake.IntakeAndRelease.test_summary_warning_keeps_slide_and_native_data) ... ok
test_utf8_package_name_and_plus (test_paper_intake.IntakeAndRelease.test_utf8_package_name_and_plus) ... ok
test_verified_calculation_and_untrusted_expressions (test_paper_intake.IntakeAndRelease.test_verified_calculation_and_untrusted_expressions) ... ok
test_300_dpi_pdf_and_automatic_crop (test_source_trace.EvidenceTrace.test_300_dpi_pdf_and_automatic_crop) ... ok
test_caption_selects_same_column_on_rotated_page (test_source_trace.EvidenceTrace.test_caption_selects_same_column_on_rotated_page) ... ok
test_exact_unicode_and_physical_page (test_source_trace.EvidenceTrace.test_exact_unicode_and_physical_page) ... ok
test_figure_regions (test_source_trace.EvidenceTrace.test_figure_regions) ... ok
test_native_table_rejects_transposed_or_invented_readings (test_source_trace.EvidenceTrace.test_native_table_rejects_transposed_or_invented_readings) ... ok
test_notes_and_claim_fidelity (test_source_trace.EvidenceTrace.test_notes_and_claim_fidelity) ... ok
test_pairing_signs_and_reverse_order (test_source_trace.EvidenceTrace.test_pairing_signs_and_reverse_order) ... ok
test_physical_pdf_typography_preserves_numbers_and_symbols (test_source_trace.EvidenceTrace.test_physical_pdf_typography_preserves_numbers_and_symbols) ... ok
test_prior_attribution (test_source_trace.EvidenceTrace.test_prior_attribution) ... ok
test_reject_path_escape_and_unsupported_reference (test_source_trace.EvidenceTrace.test_reject_path_escape_and_unsupported_reference) ... ok
test_respectively_and_explicitly_labeled_units (test_source_trace.EvidenceTrace.test_respectively_and_explicitly_labeled_units) ... ok
test_schematic_stages_are_supplied (test_source_trace.EvidenceTrace.test_schematic_stages_are_supplied) ... ok
test_signed_readings_cannot_move_to_another_strain (test_source_trace.EvidenceTrace.test_signed_readings_cannot_move_to_another_strain) ... ok
test_standalone_cli_and_dependency_gaps (test_source_trace.EvidenceTrace.test_standalone_cli_and_dependency_gaps) ... ok
test_weak_anchor_keeps_signed_readings_and_checks_the_actual_page (test_source_trace.EvidenceTrace.test_weak_anchor_keeps_signed_readings_and_checks_the_actual_page) ... ok
test_cli_help_and_json_input (test_talk_proof.TalkProof.test_cli_help_and_json_input) ... ok
test_complete_reading_and_duplicate_assignment (test_talk_proof.TalkProof.test_complete_reading_and_duplicate_assignment) ... ok
test_failed_office_export_does_not_return_an_old_pdf (test_talk_proof.TalkProof.test_failed_office_export_does_not_return_an_old_pdf) ... ok
test_geometry_rejects_overlap_and_bad_frame (test_talk_proof.TalkProof.test_geometry_rejects_overlap_and_bad_frame) ... ok
test_long_label_and_out_of_bounds_on_wireframe (test_talk_proof.TalkProof.test_long_label_and_out_of_bounds_on_wireframe) ... ok
test_office_uses_isolated_profiles_and_no_lock_dialogs (test_talk_proof.TalkProof.test_office_uses_isolated_profiles_and_no_lock_dialogs) ... ok
test_page_mismatch_and_picture_frames (test_talk_proof.TalkProof.test_page_mismatch_and_picture_frames) ... ok
test_real_pdf_text_and_preview (test_talk_proof.TalkProof.test_real_pdf_text_and_preview) ... ok
test_rendered_text_overflow_is_reported (test_talk_proof.TalkProof.test_rendered_text_overflow_is_reported) ... ok
test_true_pdf_wrapping_and_partial_token_failure (test_talk_proof.TalkProof.test_true_pdf_wrapping_and_partial_token_failure) ... ok
test_wireframe_is_honest_when_renderer_missing (test_talk_proof.TalkProof.test_wireframe_is_honest_when_renderer_missing) ... ok
test_academic_abbreviations_and_speech_budget (test_trace_upgrade.LocalEvidence.test_academic_abbreviations_and_speech_budget) ... ok
test_ambiguous_or_unrelated_assignments_are_not_swaps (test_trace_upgrade.LocalEvidence.test_ambiguous_or_unrelated_assignments_are_not_swaps) ... ok
test_bounded_calculation_and_recomputed_evidence (test_trace_upgrade.LocalEvidence.test_bounded_calculation_and_recomputed_evidence) ... ok
test_comparison_does_not_transfer_prior_ownership (test_trace_upgrade.LocalEvidence.test_comparison_does_not_transfer_prior_ownership) ... ok
test_counts_comments_group_letters_and_translated_legend (test_trace_upgrade.LocalEvidence.test_counts_comments_group_letters_and_translated_legend) ... ok
test_independent_operand_page_and_aggregation (test_trace_upgrade.LocalEvidence.test_independent_operand_page_and_aggregation) ... ok
test_native_percentages_category_labels_and_table_swaps (test_trace_upgrade.LocalEvidence.test_native_percentages_category_labels_and_table_swaps) ... ok
test_role_swaps_in_both_languages_and_all_text_fields (test_trace_upgrade.LocalEvidence.test_role_swaps_in_both_languages_and_all_text_fields) ... ok
test_scoped_boundary_reversal_does_not_suppress_other_results (test_trace_upgrade.LocalEvidence.test_scoped_boundary_reversal_does_not_suppress_other_results) ... ok
test_series_and_category_major_readings (test_trace_upgrade.LocalEvidence.test_series_and_category_major_readings) ... ok
test_signed_counts_and_percentages_stay_bound (test_trace_upgrade.LocalEvidence.test_signed_counts_and_percentages_stay_bound) ... ok
test_source_units_do_not_float_to_a_different_number (test_trace_upgrade.LocalEvidence.test_source_units_do_not_float_to_a_different_number) ... ok
test_summary_keeps_the_matched_sentence_only (test_trace_upgrade.LocalEvidence.test_summary_keeps_the_matched_sentence_only) ... ok
test_unsupported_quote_and_wrong_page_are_always_hard_errors (test_trace_upgrade.LocalEvidence.test_unsupported_quote_and_wrong_page_are_always_hard_errors) ... ok
test_wrong_baseline_dimensions_formula_and_double (test_trace_upgrade.LocalEvidence.test_wrong_baseline_dimensions_formula_and_double) ... ok
test_bad_series_are_rejected_before_writing (test_visual_upgrade.EditableCharts.test_bad_series_are_rejected_before_writing) ... ok
test_multiseries_reopens_with_standard_library_only (test_visual_upgrade.EditableCharts.test_multiseries_reopens_with_standard_library_only) ... ok
test_multiseries_workbook_cache_order_and_type_tampering (test_visual_upgrade.EditableCharts.test_multiseries_workbook_cache_order_and_type_tampering) ... ok
test_single_series_line_bar_and_single_category (test_visual_upgrade.EditableCharts.test_single_series_line_bar_and_single_category) ... ok
test_three_chart_types_and_signed_two_to_four_series (test_visual_upgrade.EditableCharts.test_three_chart_types_and_signed_two_to_four_series) ... ok
test_blank_detection_distinguishes_black_text_from_empty_page (test_visual_upgrade.ProofAndRehearsal.test_blank_detection_distinguishes_black_text_from_empty_page) ... ok
test_office_lookup_includes_windows_console_entry (test_visual_upgrade.ProofAndRehearsal.test_office_lookup_includes_windows_console_entry) ... ok
test_rehearsal_flags_only_affected_pages_and_preserves_titles (test_visual_upgrade.ProofAndRehearsal.test_rehearsal_flags_only_affected_pages_and_preserves_titles) ... ok
test_wireframes_have_svg_and_marked_png_per_page (test_visual_upgrade.ProofAndRehearsal.test_wireframes_have_svg_and_marked_png_per_page) ... ok

----------------------------------------------------------------------
Ran 115 tests in 55.092s

OK
```

## Source sizes in bytes

```powershell
Get-Item -LiteralPath SKILL.md | ForEach-Object { "{0} {1}" -f $_.Name, $_.Length }; Get-ChildItem -File -LiteralPath scripts | Sort-Object Name | ForEach-Object { "scripts/{0} {1}" -f $_.Name, $_.Length }
```

Exit code `0`.

```text
SKILL.md 5053
scripts/assemble_briefing.py 45761
scripts/delivery.py 23871
scripts/empirical_bars.py 23841
scripts/evidence_bundle.py 6109
scripts/paper_intake.py 43858
scripts/source_trace.py 63360
scripts/talk_proof.py 24327
```

## Git status

```powershell
git status --short -- .
```

Exit code `1`.

```text
fatal: not a git repository (or any of the parent directories): .git
```

Git did not recognize a working tree. The package was checked directly for generated media,
bytecode and temporary files. The following inventory covers the package only.

## Package residue scan

```powershell
$files = Get-ChildItem -Force -Recurse; $residue = @($files | Where-Object { $_.Name -eq '__pycache__' -or $_.Name -like 'ferm_*' -or $_.Extension -in '.pyc','.pyo','.pptx','.potx','.pdf','.png','.jpg','.jpeg','.xlsx','.zip' }); "Residue count = $($residue.Count)"; $residue | Select-Object -ExpandProperty FullName; "Unexpected file types = $(@($files | Where-Object { -not $_.PSIsContainer -and $_.Extension -notin '.md','.py' }).Count)"
```

Exit code `0`.

```text
Residue count = 0
Unexpected file types = 0
```

