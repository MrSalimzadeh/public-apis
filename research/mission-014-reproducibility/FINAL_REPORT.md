# MISSION 014 — CLEAN-ROOM REPRODUCIBILITY & FULL PIPELINE VERIFICATION

**Mission:** 014 — Clean-room reproducibility & full pipeline verification
**Agent:** Agent 2 — Public APIs Engineering
**Date:** 2026-12-26
**Branch:** `arena/mission-009-013-public-apis-engineering` (HEAD `033bbac3`)
**Status:** COMPLETE (verified; regeneration performed in a disposable clone, not committed)

## Clean-room clone

```
git clone -q /tmp/mssn-009-013 /tmp/clean-room-014     # full history, 7844 commits, HEAD 033bbac3
```

Working tree before any checks: clean (0 changes).

## Pipeline reconstruction (every stage)

| Stage | Command | Result |
|---|---|---|
| README → Parser → inventory | fresh parse in-memory | 2812 API entries (2801 standard + 11 APILayer); 106 MCP entries; 0 errors, 1 warning (committed 2813 — STALE) |
| Bundle (deterministic) | `generate_runtime_bundle.py --check` | fresh 509428fa... == committed 509428fa... = PASS |
| Bundle regeneration determinism | `generate_runtime_bundle.py` (clean-room only) | **identical canonical payload**; only `generated_at` differs (timestamp); 1 leaf diff total |
| 53-check validator | `validate_runtime_bundle.py` | **53/53 PASS** |
| Schema validation | `test_schema_validation.py` | **7/7 PASS** |
| Structural audit | `audit_research_data.py` | **PASS=52 WARN=3 FAIL=0** |
| Freshness gate (read-only) | `verify_inventory_freshness.py` | **STALE, exit 3** (444/2813 = 15.8% line match; 4 missing: Cito UFC API / OpenFoot API / The Color API / isitdownstatus; 3 new: Cito UFC / OpenFoot / The Color) |
| Examples regeneration | `generate_runtime_examples.py` (clean-room only) | **byte-identical** (sha256 5f67dfa0…) |
| Category reports regeneration | `generate_category_reports.py` (clean-room only) | **51/52 identical; sports-fitness.md differs** (documented: committed report predates the data-integrity normalization commit 42da63c, and the committed inventory was normalized without re-generating reports — same root cause as Mission 009's documented stale-report finding) |
| Full test suite | `unittest discover tests/` | **411/411 PASS** (1 documented skip) |

## Provenance / reproducibility checks

| Check | Method | Result |
|---|---|---|
| SHA-256 of committed artifacts | `sha256sum` before pipeline verification | 9 files, all match after pipeline (no files modified) |
| Working tree after pipeline | `git status --short` | clean at 033bbac3 (nothing accidentally written) |
| Working tree after regenerations | `git status --short`, then restore via `git checkout --` | clean; disposable clone not committed |
| Source provenance | `generate_runtime_bundle.py` embedded `source.commit` (c68ab5b6…) | full-history checkout resolved the data-snapshot commit honestly |
| Bundle canonical payload vs fresh | `--check` | payloads identical: True |

## Unexpected differences investigated

1. `sports-fitness.md` category report differs on regeneration — investigated:
   the committed report was generated from a pre-normalization inventory;
   regenerated from the committed (normalized) inventory it differs by 5
   lines (backticked Yes/Unknown cells written as clean values). Root cause
   is the same documented finding from Mission 009 (stale generated reports).
   **Not regenerated in-tree** — committed artifacts are preserved; the
   disposition requires the same ID-migration/normalization decision.
2. Fresh parse count = 2812 vs committed 2813 — reconciliation carried to
   Mission 015 (4 missing / 3 new / 3 renames + 1 deletion; line-match 15.8%).

## Safety properties verified

- No committed artifact was modified (working tree clean; only regenerations
  inside a disposable clone).
- No mass ID migration was performed.
- No bundle/example/report was silently overwritten.
- No network access, no external probes.
- Bundle/examples checksums confirmed reproducible from committed source.

## Known limitations

- Category-report regeneration drift (sports-fitness) is data debt, not a
  generator defect — documented for the owner.
- Bundle/examples regeneration is verified in a disposable clone only
  (deliberate; committed artifacts are not regenerated).
- Freshness remains STALE by design — owner approval required to regenerate.
