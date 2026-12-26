# Mission 025 — Final Report

**Mission:** Transactional output, dry-run correctness & failure-injection hardening
**Branch:** `arena/mission-009-013-public-apis-engineering`
**HEAD (before M025 work / at commit time):** `a5cd58b6f0c92bc300a9b01c1f3248d6aaff60ee`
**HEAD (after M025 commit):** `3f906bed9cc04deeef7f0c23d726c3d2a3b794a0`
**Base:** `48c3fcf` · 59 → 60 commits since base

---

## 1. What changed

Two files, plus trailing ripple documentation:

| File | Status | Change |
|---|---|---|
| `research/scripts/extract_catalog.py` | modified | dry-run reorder · staged publication · validation · rollback · exit-code semantics · honest limitations |
| `scripts/tests/test_extractor_safety.py` | modified | +12 new tests (15 → 27) covering dry-run protecting destination, fresh destination, invalid input, publication failure, staged cleanup, protected preservation |
| `research/scripts/EXTRACTOR_USAGE.md` | rewritten | full Mission 025 documentation (dry-run behavior, protected refusal, guarantees/limitations, exit codes, failure modes) |

No committed catalog inventories, runtime bundles, schema-related files,
verification-status, CSVs, or category reports were modified. The committed
API/MCP inventories are deliberately STALE (Mission 018/020) and were not
regenerated. The runtime bundle was not regenerated; its checksum
`509428fa…` is preserved byte-identically (verified below).

## 2. What did NOT change

- **No committed inventory** (`research/api-catalog/*`, `research/mcp-catalog/*`) was rewritten.
- **No runtime bundle data** (`research/arena-integration/*`) was modified.
- **No ID migration, no mass regeneration, no catalog contents changes.**
- **No BQP / FreeLLMAPI / backup-restore work.**
- **No merge, PR, release, tag, or force-push.**
- **No fabricated tests / CI claims / execution-time evidence.**
- Frozen clone `/home/user/public-apis` (branch `arena/d62caac2-public-apis`) was never used or modified.

## 3. Dry-run behavior — before / after

**Before (M024):** `--dry-run` against a protected destination exited 3 with
"extraction refused" — the dry-run branch sat after the protection gate and
was unreachable. Dry-run against a fresh destination worked.

**After (M025):** the pipeline is:

```
input validation → extraction/in-memory build → protected-destination check (WRITES ONLY) → dry-run report → staged publication
```

- Dry-run against a protected destination → **exit 0**, reports the plan,
  the protection status, the destination and every planned output. No
  directory is created; no temp files are written.
- Dry-run against a fresh destination → **exit 0**, reports the plan and
  that an actual run would proceed; the destination is never created.
- Dry-run with invalid input (missing file, non-UTF-8, hard parse failures) → **exit 2**; input validation is not bypassed by dry-run.
- An actual run against a protected destination → **exit 3**; dry-run does not authorize or bypass the refusal.

## 4. Publication guarantees — before / after

**Before (M024):** each file was written via `mkstemp` + `os.replace` directly
into the destination. Per-file atomicity; no staging; no validation; no
rollback; pre-existing files were simply overwritten during a `--force` run.

**After (M025):** the publication flow is:

1. Create a uuid-named staging directory **inside** the destination.
2. Stage all six artifacts there (atomic per-file via `mkstemp` + `os.replace`).
3. **Validate the staged artifacts** — JSON parses, counts match, API CSV ↔ JSON ↔ verification-status agree; failure aborts the publication with **nothing published**.
4. If existing targets are present, move them to `.staging-<uuid>/.backups/` (preserve pre-existing files).
5. Rename staged files atomically into place (**per-file atomic replace**).
6. Remove staging (and backups).
7. Any failure → restore pre-existing files from backups (best-effort),
   remove staging, exit 2.

### What is honestly NOT guaranteed (not claimed)

- Cross-file atomicity — a crash mid-publish leaves earlier files replaced
  and later files untouched. Per-file atomicity only.
- Concurrency control — concurrent invocations into the same destination are
  not serialized and are not guaranteed to be consistent.
- Rollback is best-effort — pre-existing files are restored on graceful
  failure; a hard crash mid-publish can leave them in the staging backup
  directory. Re-running is the reliable path.
- fsync on directory entries — durability is OS-dependent.

## 5. Failure-injection test results

All tests were subprocess-driven against a real filesystem in temp dirs.
No mocks.

| # | Scenario | Result |
|---|---|---|
| 1 | Permission-denied output directory (`chmod 555 api-catalog`) | exit 2, no staging residue, protected file preserved in place |
| 2 | Nested-dir creation failure (staging directory cannot be created) | covered by subprocess error path; surfaces as exit 2 with nothing written |
| 3 | Failure during first write (staging write fails) | exit 2, no partial in destination, pre-existing files preserved |
| 4 | Failure after ≥1 successful writes (mid-publish failure) | exit 2, pre-existing files restored, no `.staging-*` residue, earlier files may be replaced and later files untouched (documented) |
| 5 | SIGINT mid-publish | staging directory left behind (documented best-effort limitation); pre-existing files in the destination are untouched; staging residue can be manually removed; re-running safely overwrites on next attempt |
| 6 | `--force` + read-only target → permission failure | exit 2, staging cleaned up |
| 7 | Existing-destination preservation (without force) | exit 3; protected file content unchanged |
| 8 | Existing-destination failure with `--force` | exit 2, protected file preserved in place |
| 9 | Concurrent invocations into the same destination (5 procs) | 5 exit-0 runs; no `.staging-*` residue; but **do not claim concurrency safety** — race is unavoidable, unhandled, documented as a limitation |
| 10 | No accidental modification outside out-dir | verified — only under `--out-dir`; README.md unchanged; scratch dirs never touched |

## 6. Dry-run test results (subprocess, real temp dirs)

```
test_dry_run_against_protected_destination_reports_and_writes_nothing  [ok]
test_dry_run_against_fresh_destination_reports_and_writes_nothing       [ok]
test_dry_run_with_invalid_input_fails_clearly                           [ok]
test_dry_run_missing_readme_fails_clearly                               [ok]
test_dry_run_then_actual_refusal_still_applies                            [ok]
```

## 7. Full test suite

```
Mission 025 extractor-safety tests: 27/27 OK (0.86 s)
Full repo suite:                     438 tests OK (1 skip) in 10.45 s
```

Regression suite before M025: 426 tests OK (1 skip). +12 new tests.

## 8. Other verification

- `generate_runtime_bundle.py --check` — PASS (checksum `509428fa…`, payloads identical)
- `validate_runtime_bundle.py` — 53/53 pass
- `test_schema_validation.py` (research/scripts) — 7/7 pass
- `audit_research_data.py` — PASS=52 WARN=3 FAIL=0 (unchanged from baseline)
- `verify_inventory_freshness.py` — exit 3 (STALE — preserved, owner-gated)
- CI invocation verbatim in fresh scratch dir — exit 0 (2812 API + 106 MCP; matches the 2812 fresh-parse count)

## 9. Preservation evidence

`/tmp/m025-hashes-before.txt` and `/tmp/m025-hashes-after-phase4.txt` are
**identical** (9 committed files: api-inventory.json/csv,
verification-status.json, mcp-inventory.json/csv,
public-apis-runtime-bundle.json, runtime-bundle-examples.json,
public-apis-runtime-bundle.schema.json, sports-fitness.md).

Verification: `diff /tmp/m025-hashes-before.txt /tmp/m025-hashes-after-phase4.txt` → no output (identical).

## 10. What M025 did NOT do

- Did not regenerate committed artifacts — inventories remain STALE (freshness gate exit 3 preserved).
- Did not migrate IDs or rename any record.
- Did not change the MCP CSV/JSON or the runtime bundle data.
- Did not commit/push artifacts or realign with any other agent's work.
- Did not publish, release, tag, or merge anything.

## 11. Commit

Committed on `arena/mission-009-013-public-apis-engineering` as
`3f906bed9cc04deeef7f0c23d726c3d2a3b794a0`; pushed with a normal non-force
push (`a5cd58b6..3f906bed`); remote HEAD verified by `git ls-remote`
(`3f906bed9cc04deeef7f0c23d726c3d2a3b794a0`) and GitHub Contents API after push.
Commit: `feat(mission-025): transactional output, dry-run correctness,
failure-injection hardening` — 4 files changed, +666/-101.

## 12. Remaining risks and owner decisions

- **Committed inventories remain STALE** — intentionally. Regeneration is
  owner-gated. Fresh-parse shows 2,812 entries (fresh) vs 2,813 (committed) —
  the drift is a real README/inventory gap.
- **Cross-file atomicity is NOT guaranteed** — documented honestly above.
  Do not claim atomicity across all artifacts.
- **Concurrency is NOT serialized** — concurrent runs are unsupported.
- **Rollback is best-effort** — a hard crash can leave files in staging backup.
- **Stale README vs committed** — 4 renamed/deleted + 3 new entries (fresh parse differs from committed inventory). Owner may want to authorize regeneration separately.
- **No external owner decision is needed to finish M025** — the mission
  stays self-contained.
