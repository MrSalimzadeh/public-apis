# MISSION 013 — CONSUMER COMPATIBILITY MATRIX

Every row: scenario → consumer action → contract decision → executed test.

| # | Scenario | Consumer expectation | Contract behavior | Test | Executed |
|---|---|---|---|---|---|
| 1 | Old consumer reads committed new catalog (bundle 2.0.0) | Bundle parses; all records count; checksum matches | zero errors/warnings | test_committed_bundle_validates_with_zero_errors_and_zero_warnings | ✓ (executed) |
| 2 | Old consumer summary counts | apis 2813 / mcp 106 | summary counts match | test_committed_bundle_summary_counts | ✓ (executed) |
| 3 | Old consumer tolerates new optional field in API record | warning only, not error | forward-compat | test_old_consumer_tolerates_new_optional_field_in_api_record | ✓ |
| 4 | Old consumer tolerates new optional field in MCP record | warning only, not error | forward-compat | test_old_consumer_tolerates_new_optional_field_in_mcp_record | ✓ |
| 5 | Old consumer tolerates deprecation flag | tolerates, surfaces flag | forward-compat | test_old_consumer_tolerates_deprecation_flag | ✓ |
| 6 | Old consumer tolerates new auth_class enum value | warning only | forward-compat | test_old_consumer_tolerates_unknown_auth_enum_value | ✓ |
| 7 | Old consumer tolerates new auth_mechanism enum value | warning only | forward-compat | test_old_consumer_tolerates_unknown_auth_mechanism_enum_value | ✓ |
| 8 | Old consumer tolerates new claimed transport | warning only | forward-compat | test_old_consumer_tolerates_new_claimed_transport | ✓ |
| 9 | Old consumer tolerates NULL in nullable fields | tolerates | nullability | test_old_consumer_tolerates_nullable_fields_null | ✓ |
| 10 | Old consumer tolerates missing optional fields | (decision: required-marker must stay — hard error) | required-field absence | test_old_consumer_tolerates_missing_optional_fields | ✓ (hard error asserted) |
| 11 | New consumer accepts older known schema major (1.0.0) | accepted | backward-compat | test_new_consumer_accepts_older_known_schema_major | ✓ |
| 12 | New consumer rejects unknown schema major (7.0.0) | hard error | rejected | test_new_consumer_rejects_unknown_schema_major | ✓ |
| 13 | New consumer rejects missing schema version | hard error | rejected | test_new_consumer_rejects_missing_schema_version | ✓ |
| 14 | Enum expansion tolerated (execution_readiness 'oauth2_executable') | warning only | forward-compat | test_enum_expansion_is_forward_compatible_warning_not_error | ✓ |
| 15 | Enum removal / narrowing (stale value) | forward-compat warning | tolerated | test_enum_narrowing_stale_value_is_forward_compat_warning | ✓ |
| 16 | Required-field removal (API) | hard reject | hard error | test_missing_required_api_field_is_hard_error | ✓ |
| 17 | Required-field removal (MCP) | hard reject | hard error | test_missing_required_mcp_field_is_hard_error | ✓ |
| 18 | Required top-level field removal | hard reject | hard error | test_missing_required_top_level_field_is_hard_error | ✓ |
| 19 | Record removal by new-version catalog | tolerate summary | tolerated | test_record_removal_tolerated_by_consumer_summary | ✓ |
| 20 | Deprecation flag surfaced | tolerates and surfaces | tolerated | test_deprecation_flag_surfaces | ✓ |
| 21 | Duplicate catalog_id | hard reject | hard error | test_catalog_id_collision_is_hard_error | ✓ |
| 22 | Same name + URL, different catalog_id | NOT a duplicate | distinct records kept | test_same_name_and_url_with_different_ids_is_not_duplicate | ✓ |
| 23 | API/MCP namespace collision | hard reject | hard error | test_api_mcp_namespace_collision_is_hard_error | ✓ |
| 24 | entry_count mismatch | hard reject | hard error | test_entry_count_mismatch_is_hard_error | ✓ |
| 25 | Checksum mismatch | hard reject | hard error | test_checksum_mismatch_is_hard_error | ✓ |
| 26 | Missing checksum | hard reject | hard error | test_missing_checksum_is_hard_error | ✓ |
| 27 | Matching checksum | pass | pass | test_matching_checksum_passes | ✓ |
| 28 | Missing provenance (API) | hard reject | hard error | test_missing_provenance_is_hard_error | ✓ |
| 29 | Incomplete provenance (partial) | tolerate | tolerated | test_incomplete_provenance_is_tolerated | ✓ |
| 30 | Missing provenance (MCP) | hard reject | hard error | test_mcp_missing_provenance_is_hard_error | ✓ |
| 31 | Unparseable bundle | hard reject | hard error | test_unparseable_bundle_is_hard_error | ✓ |
| 32 | Bundle root not an object | hard reject | hard error | test_bundle_root_not_an_object_is_hard_error | ✓ |
| 33 | Record not an object | hard reject | hard error | test_record_not_an_object_is_hard_error | ✓ |
| 34 | Executable readiness without endpoint definition | hard reject | hard error | test_executable_readiness_requires_endpoint_definition | ✓ |
| 35 | Non-boolean mcp_compatible | hard reject | hard error | test_mcp_record_with_non_boolean_mcp_compatible_is_hard_error | ✓ |
| 36 | Structurally distinct API vs MCP (via helper) | tolerate distinction | helper discrimination | test_api_and_mcp_records_are_structurally_distinct | ✓ |

Executed: **36/36 (all pass)** — `cd scripts && python -m unittest tests.test_consumer_compatibility`.

Mutation testing status: Not executed for the adapter module in this session
(session-time budget). The adapter is small and read-only; covered by the 36
above tests.
