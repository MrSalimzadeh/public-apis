# MISSION 015 — STABLE IDENTITY ARCHITECTURE & MIGRATION SAFETY

**Mission:** 015 — Stable identity architecture & migration safety
**Date:** 2026-12-26
**Branch:** `arena/mission-009-013-public-apis-engineering`
**Status:** COMPLETE (diagnostics produced; no migration executed)

## Audit tool

`research/scripts/audit_identity_migration.py` — read-only, no writes, no
mass regeneration. Outputs a full migration audit report
(JSON to stdout): unchanged/remapped/renamed/deleted/new/ambiguous counts,
duplicate-name/URL groups, line-match accounting.

## Historical reconciliation (corrected arithmetic, both partitions)

| Measure | Value |
|---|---|
| Committed entries | 2813 |
| Fresh parse | 2812 |
| Same name+URL+same ID (**unchanged**) | **449** |
| Same name+URL, different positional ID (**remapped**) | **2360** |
| Same name, URL changed | 0 (mechanical name+URL match) |
| Deleted (committed, gone from fresh) | 4 (Cito UFC API / OpenFoot API / The Color API / isitdownstatus) |
| New (fresh, not in committed) | 3 (Cito UFC / OpenFoot / The Color) |
| Ambiguous (same name, multiple URLs) | [] |
| Duplicate name groups (committed) | 27 |
| Duplicate URL groups (committed) | 8 |
| Line-number match (committed → fresh) | 444 / 2813 (15.8%) |
| Fresh parse diagnostics | 0 errors, 1 warning |

The historical "3 renamed + 1 deleted" figure from the earlier session is
confirmed as a **human classification**:

- The Color API → The Color (same service; "API" label removed)
- Cito UFC API → Cito UFC (same service; "API" label removed)
- OpenFoot API → OpenFoot (same service; "API" label removed)
- **isitdownstatus** — deleted with no rename candidate (genuine deletion)

The mechanical partition above is exact; the rename classification is a
report for human/owner review. No rename is silently adopted as proof.
That distinction is load-bearing: **do not assume a matching URL/name always
means the same API.** Duplicate records with the same name but distinct URLs
are kept (not deduplicated).

## Identity-preservation invariants (verified by tests)

- ID prefix namespacing: `api-` vs `mcp-` (no cross-namespace ID collisions).
- Positional ID format: `^api-\d{4}-`.
- No duplicate catalog_ids within or across the committed inventories.
- Duplicate-name groups preserved (not deduped).
- Duplicate-URL groups preserved (same URL, distinct names — kept).
- Empty names never emitted; empty names and empty URLs are dropped with
  structured error/warning diagnostics, not silently accepted.
- `build_ids` is deterministic given the same source order (no dependence on
  the machine's wall clock).
- `provenance.source_id` == `catalog_id` for all committed records
  (verified in test_schema_contract.py).

## Ambiguous-matching classification

- **No ambiguous name-pair cases in the current tree** (name→URL-cell matrix
  is consistent).
- Ambiguity arises only from the 27 duplicate-name groups (distinct values
  for the same name) — kept as distinct rows; identity aware of their name.
- Duplicate-URL groups (8) are also distinct records — never silently merged.

## Rename / URL-change detection rules (documented)

- Exact match (name+URL+ID) → unchanged.
- Exact match on name+URL, ID shifted → remapped (positional).
- Exact match on name, URL differs → rename/URL-change detected
  (**0 current cases**).
- Name absent → deleted (**4 cases**); pairing-by-prefix ("X API"→"X") is
  reported for human/owner review (**3 cases**) and is NOT mechanically
  resolved as renames.
- URL match only (name differs) → flagged in audit output (**0 current cases**).

## Deletion classification

- Mechanical: committed record absent from fresh parse (**4 cases**).
- Human/owner classification: 3 of the 4 are renames of the same service
  with the "API" suffix dropped; isitdownstatus is a genuine deletion.
- No record is silently dropped — the 4 cases are all surfaced in the report
  and in the freshness gate (exit 3).

## Migration invariants (summary)

- No existing IDs change unless the fresh parse is explicitly authorized
  (no mass ID migration executed).
- `audit_identity_migration.py` must remain read-only: never re-parses
  committed inventories, never writes.
- Fresh-parse diagnostics are zero errors / 1 warning (expected: 1 benign
  warning at extraction time).

## Historical compatibility

The runtime bundle + examples + inventories are the historical surface
consumers read. No ID migration = every committed `catalog_id` continues to
resolve identically for consumers. New consumers get the 2.0.0 bundle
unchanged.

## Known limitations

- Executed in a read-only mode only; no regeneration of committed artifacts.
- Migration-audit tool uses current-session parse — candidate-diff
  classifications depend on the README at session time.
- Rename classification is documented, not mechanically proven.
