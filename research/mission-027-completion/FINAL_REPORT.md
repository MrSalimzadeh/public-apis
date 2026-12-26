# Mission 027 — Final Report

**Mission:** Rollback integrity, backup preservation & crash recovery
**Branch:** `arena/mission-009-013-public-apis-engineering`
**Starting HEAD:** `c863506d1aabc39191a35e2b7c6c863b7804fa5a` (verified local == remote, clean tree, 9/9 artifact hashes match M026 baseline)
**Final HEAD:** `8af91617af7a26bf2b97232d156fdb6ba823b54d` (feature commit, pushed)
**Base:** `48c3fcf` · 62 commits since base (60 pre-existing + M026 2 + M027 1)

---

## 1. Executive summary

Mission 026 left a critical data-loss vulnerability in the rollback path:
after rollback failed (an injected OSError or a real I/O failure), the
staging directory containing the original files' backups was **deleted**
by the failure-path cleanup. Mission 027 eliminates this:

- Backups are never deleted while restoration is incomplete or uncertain.
- Every backup is SHA-256 verified before it is used; originals are recorded
  with their hash at backup time.
- A successful rollback is re-verified (hash match) before staging is deleted.
- A successful publication is NOT reported as fully clean when recoverable
  leftovers remain.
- Rollback failures never hide the original publication error.
- Process interruption (SIGINT/SIGKILL) leaves staging + backups + manifest
  behind; a documented, explicit recovery procedure (`--restore-backups`)
  restores the pre-publication state with exact SHA-256 verification.

All nine protected committed artifacts remain byte-identical to the starting
baseline.  All regression suites pass.

## 2. Phase A — Failure-path audit (complete)

Inspected and mapped every failure path in `_publish_artifacts`,
`_cleanup_staging`, `_staging_leftover_report`, `_recover_stale_staging`,
`_publish_lock`, and the tests.

### The vulnerability, as reproduced

```
EXTRACT_CATALOG_FAILPOINT="publish_later,rollback" <extractor> --out-dir scratch --force
→ ERROR: extraction failed — publication aborted (injection at publish_later)
→ ROLLBACK FAILED for every file (injected)
→ staging directory deleted → all 6 preserved backups destroyed
→ destination kept the partially-published NEW content; originals LOST
```

This reproduced the data-loss path concretely. Mission 027 fixes it.

### Complete failure-path map

| # | Path | Behavior before M027 | Behavior after M027 |
|---|---|---|---|
| 1 | Input validation | exit 2 | unchanged |
| 2 | Hard extraction error | exit 2 | unchanged |
| 3 | Staging dir creation failure | exit 2; staging deleted | unchanged — staging never created, no backups |
| 4 | Staged file write failure | exit 2; backup-less staging deleted | unchanged — no pre-existing files yet |
| 5 | Staged validation failure | exit 2; no backups yet, staging deleted | unchanged — nothing restored yet |
| 6 | Backup creation failure | exit 2; no backups moved, staging deleted | unchanged — nothing restored yet |
| 7 | First-publication failure (after backups) | staging deleted → **backups destroyed** | staging retained; originals preserved; exit 2 with ROLLBACK FAILED |
| 8 | Subsequent-publication failure (some published) | staging deleted → **backups destroyed** even for unpublished files | staging retained; all originals preserved (hash-verified); exit 2 |
| 9 | Rollback itself fails (injected or OS error) | staging deleted → **unrestored originals destroyed** | staging retained; unresolved backups preserved; exit 2 |
| 10 | Cleanup failure (success path) | staging retained, WARN | unchanged — staging retained; explicit NOT-fully-clean warning |
| 11 | Cleanup failure (failure path) | staging deleted after rollback errors | staging retained if any backup unresolved; cleanup error reported; exit 2 |
| 12 | Process interruption (SIGINT/SIGKILL) | staging retained (no backups deleted in M026) | unchanged — staging + backups + manifest retained; explicit recovery via `--restore-backups` |
| 13 | Concurrency (same destination) | exit 4 | unchanged |
| 14 | Interruption during rollback | staging retained; backups consumed by attempted restorations | staging retained; manifest records restored/unresolved; remaining backups hash-verified |
| 15 | Success path cleanup (no backups) | staging deleted | unchanged |
| 16 | Success path cleanup (with backups) | staging deleted (originals consumed by publication) — correct | unchanged; staging deleted only after committed+verified |

## 3. Transaction-state design

Explicit states recorded in the staging manifest (`version: 2`), updated
atomically at each phase boundary:

```
STAGING → STAGED → VALIDATED → BACKED_UP → PUBLISHING → COMMITTED
                                   │
                    (failure) → ROLLING_BACK → RECOVERED (verified)
                                   │                ↓ (cleanup fails)
                                   │         committed staging retained
                                   └── incomplete? → RECOVERY_REQUIRED (NEVER auto-clean)
```

| State | Meaning | Recovery action |
|---|---|---|
| `STAGING`/`STAGED`/`VALIDATED` | Files staged (incomplete) | Cleanable only if abandoned & no backups |
| `BACKED_UP` | Original files moved into `.backups/` | Restore via `--restore-backups` |
| `PUBLISHING` | Replacing one by one (some published, some backed up) | Restore all backups via `--restore-backups` |
| `COMMITTED` | Publication succeeded | Verify published hashes, then clean staging |
| `ROLLING_BACK` | Rollback in progress/interrupted | Restore remaining backups via `--restore-backups` |
| `RECOVERED` | Rollback verified — staging cleanup pending | Verify targets, clean staging |
| `RECOVERY_REQUIRED` | Unresolved backups remain | **NEVER auto-clean.** Manual recovery + `--restore-backups` |

Manifest records: `version`, `pid`, `created_at`, `stage`, `files`,
`backed_up` (rel → `{hash, size}` original SHA-256 at backup time),
`published`, `restored`, `unresolved`, `published_hashes` (commit time),
`rollback` (none/success/partial/failed), `error`, `cleanup_error`.

## 4. Backup-preservation implementation

- **Original recording** — before any replacement, each pre-existing target
  is moved into `<staging>/.backups/<rel>` and its SHA-256 + size recorded
  in the manifest.
- **Verification before restore** — every backup is hash-verified BEFORE it
  is moved back (never moved before proven intact).  Restore is atomic
  `os.replace` (no prior unlink, no copy-then-delete).
- **Atomic per-file replace** — no file is ever truncated/partial.
- **Rollback verification** — after restore, the destination file's hash is
  checked against the recorded original hash; mismatches are marked
  unresolved.
- **No cleanup of incomplete evidence** — the failure path deletes staging
  ONLY when the rollback is fully verified (all backups restored + verified).
  If any file is unresolved, staging is retained and reported.
- **Success path** — manifest is committed (with `published_hashes`) only
  after every target is replaced; staging deletion happens only after the
  commit; cleanup failures report staging retention explicitly.

## 5. Rollback test matrix

### Deterministic SHA-256 verification tests (new file: `scripts/tests/test_extractor_crash_recovery.py`, 16 tests)

| Test | What it proves |
|---|---|
| `test_rollback_failure_preserves_all_backups_exactly` | Injected rollback failure → all 6 backups retained, hash-verified against baseline, manifest RECOVERY_REQUIRED, recovery restores the destination **exactly** |
| `test_partial_rollback_preserves_unresolved_backups` | Index-qualified `rollback:2` injection → 5 restored, 1 unresolved (hash-verified), recovery completes |
| `test_corrupt_backup_refuses_and_preserves` | Corrupt backup file → recovery exits 5, backup NOT deleted, other files restored |
| `test_missing_backup_refuses_and_preserves` | Backup deleted manually → recovery exits 5, staging preserved |
| `test_missing_manifest_refuses` | Staging without manifest → never cleaned, exit 5 |
| `test_manifest_file_mismatch_refuses` | Manifest lists a backup that doesn't exist → exit 5, evidence preserved |
| `test_recovery_is_idempotent` | Repeat recovery — nothing happens, destination unchanged, exit 0 |
| `test_success_path_cleanup_failed_retains_committed_staging` | Successful publication + cleanup failure → staging retained → recovery verifies published hashes and cleans |
| `test_sigint_after_staged_manifest_completes_cleanly_at_publish` | Interrupted at STAGED state → nothing reached destination; follow-up clean |
| `test_sigint_after_backup_creation` | Interrupted at BACKED_UP → all backups hash-verified; recovery restores destination |
| `test_sigint_after_first_publication` | Interrupted after first replace → backups + mixed destination; recovery restores baseline |
| `test_sigint_during_subsequent_publication` | Interrupted mid-publish → same |
| `test_sigint_during_rollback_preserves_progress` | Interrupted during rollback (after a restore) → remaining backups hash-verified; recovery completes |
| `test_sigint_before_cleanup_committed_publication` | Interrupted at cleanup → COMMITTED staging retained → recovery verifies published hashes and cleans |
| `test_sigkill_during_publication` | Hard SIGKILL mid-publish → staging + backups preserved; recovery restores baseline |
| `test_interrupted_publish_repeats_recovery_safely` | Repeated recovery after interruption — idempotent |

### Deterministic interruption tests (replacing the timing-dependent SIGINT test)

All interruption tests drive the extractor as a subprocess and deliver a
real OS signal at a named transaction stage via
`EXTRACT_CATALOG_SIGINT` (e.g. `backed_up:SIGINT`, `publish_first:SIGINT`,
`publish_later:SIGINT`, `rollback_after:SIGINT:0`, `cleanup:SIGINT`,
`publish_first:SIGKILL`).  No timing, no polling — exactly the same
deterministic principle as the failpoint hooks, now extended to signals.

### Existing tests

| Suite | Count | Status |
|---|---|---|
| Safety (M024 + M025) | 27 | 27/27 OK |
| Reliability (M026) | 20 | 20/20 OK |
| Crash recovery (M027) | 16 | 16/16 OK |
| Full repo suite | 474 | 474 OK (1 skip) |

One existing test was updated per Mission 027's explicit mandate: the M026
test that asserted `staging_dirs == []` after a rollback failure now asserts
the NEW contract — staging retained with every backup hash-verified.  This
was the vulnerability being tested.

## 6. SHA-256 preservation evidence

```
diff /tmp/m026-hashes-before.txt /tmp/m027-hashes-final.txt
→ No output → 9/9 committed artifacts byte-identical
```

| Artifact | Status |
|---|---|
| `research/api-catalog/api-inventory.json` | unchanged |
| `research/api-catalog/api-inventory.csv` | unchanged |
| `research/api-catalog/verification-status.json` | unchanged |
| `research/mcp-catalog/mcp-inventory.json` | unchanged |
| `research/mcp-catalog/mcp-inventory.csv` | unchanged |
| `research/arena-integration/public-apis-runtime-bundle.json` | unchanged |
| `research/arena-integration/runtime-bundle-examples.json` | unchanged |
| `research/arena-integration/public-apis-runtime-bundle.schema.json` | unchanged |
| `research/api-catalog/categories/sports-fitness.md` | unchanged |

The committed runtime bundle checksum `509428fa…` is preserved (verified via
`generate_runtime_bundle.py --check`), and the freshness gate remains STALE
(exit 3, owner-gated, not regenerated).

## 7. SIGINT / hard-crash recovery results

| Stage | Signal | Result |
|---|---|---|
| After staged writes | SIGINT | staging retained; no backups; nothing reached destination; clean re-run |
| After backup creation | SIGINT | all backups hash-verified; destination missing files; recovery restores baseline |
| After first publication | SIGINT | mixed destination; backups hash-verified; recovery restores baseline |
| During subsequent publication | SIGINT | same |
| During rollback (after a restore) | SIGINT | remaining backups hash-verified; recovery completes, destination == baseline |
| Before cleanup (commit) | SIGINT | COMMITTED manifest + published files intact; recovery verifies + cleans |
| Mid-publish (hard kill) | SIGKILL | staging + backups preserved; recovery restores baseline |
| Repeated recovery | — | idempotent; repeated runs are safe |

No power-loss or hardware-crash durability is claimed or tested.  The M027
tests cover process-interruption SIGINT/SIGKILL only.

## 8. Cross-platform verification

| Item | Status |
|---|---|
| POSIX locking (fcntl.flock) | Verified on this Linux sandbox (M026 tests) |
| Windows locking (msvcrt.locking) | Implemented per Mission 026; NOT independently verified (no Windows environment available). Treated as best-effort. |
| POSIX-only lock test | Marked POSIX-only (`skipUnless(sys.platform != 'win32')`) |
| SIGKILL test | Marked `skipUnless(hasattr(signal, 'SIGKILL'))` (POSIX) |
| Test architecture | Subprocess + filesystem only for collision-free real tests; no POSIX-only APIs beyond the lock holder |

The Windows-specific equivalents for locking are NOT verified here; this is
documented, not claimed.

## 9. Full regression results

```
Safety tests (M024+M025):      27/27 OK (1.86 s)
Reliability tests (M026):      20/20 OK (2.4 s)
Crash-recovery tests (M027):   16/16 OK (2.8 s)
Full repo suite:               474 tests OK (1 skip) in 15.5 s

Runtime bundle:  generate_runtime_bundle.py --check → PASS (509428fa…)
Bundle validator:              53/53 PASS
Schema validation:             7/7 PASS
Data audit:                    PASS=52 WARN=3 FAIL=0
Freshness gate:                STALE (exit 3, owner-gated, preserved)
```

## 10. Recovery and idempotency results

`--restore-backups` exercises the full recovery path; a dry-run mode
(`--dry-run --restore-backups`) reports the plan without writing anything.

| Procedure | Result |
|---|---|
| `--restore-backups` (real) | Restores originals, verifies hashes, cleans staging; exit 0 |
| `--restore-backups --dry-run` | Reports plan, exits 0, nothing modified |
| Repeat `--restore-backups` | Nothing to restore, exits 0, destination unchanged |
| Success-path cleanup-failure recovery | Verifies published hashes; cleans staging; exit 0 |

## 11. Known limitations (honest)

- Cross-file atomicity is NOT guaranteed (per-file atomicity only). A hard kill
  mid-publish leaves a partially-replaced set; `--restore-backups` restores the
  pre-publication state from preserved backups — it does NOT fabricate artifacts.
- Rollback is best-effort per file. A hard crash skips the rollback path
  entirely; backups remain in staging and are restored via the documented
  recovery command.
- No fsync on the directory entry — durability across power loss is
  OS-dependent.
- Windows locking is implemented but NOT independently verified in this Linux
  test environment; all tests run on Linux.
- `--restore-backups` restores the pre-publication state; it does not
  fabricate a completed publication.
- Recovery is driven by the staging manifest; hand-edited or unverifiable
  staging (version-mismatch, missing manifest) is reported, never auto-cleaned.
- No cross-destination locking (intentionally — per-destination lock).

## 12. What did NOT change

- Committed catalog inventories (never regenerated; STALE freshness preserved)
- Runtime bundle data, schema, bundle examples, checksums (byte-identical)
- CI workflows, unrelated generated artifacts
- BQP / Arena / FreeLLMAPI research data
- The frozen clone `/home/user/public-apis`
- Mission 026 commits and history (no rewrites, no force-push)
- No merge, PR, release or tag

## 13. Commits

| Commit | Message | SHA |
|---|---|---|
| 1 | M027: rollback integrity, backup preservation & crash recovery | `8af91617` |

## 14. Status (final — verified)

- **Starting HEAD:** `c863506d1aabc39191a35e2b7c6c863b7804fa5a` (verified: local == remote, clean tree)
- **Final HEAD:** `8af91617af7a26bf2b97232d156fdb6ba823b54d` (local == remote)
- **Remote push verification:** `git ls-remote origin arena/mission-009-013-public-apis-engineering` → `8af91617af7a26bf2b97232d156fdb6ba823b54d`
- **Working tree:** clean (M027 feature commit)
- **Committed artifacts:** 9/9 byte-identical (SHA-256 verified)
- **Runtime bundle:** checksum `509428fa…` preserved, `--check` PASS
- **Schema:** 7/7 PASS · **Validator:** 53/53 PASS · **Audit:** PASS=52 WARN=3 FAIL=0
- **Freshness:** STALE (owner-gated, not regenerated) — preserved
- **Tests:** 474 total OK (1 skip), including 16 new deterministic crash-recovery tests
- **Remote:** verified via ls-remote

## 15. What did NOT change

- Committed catalog inventories, runtime bundle data, schema, checksums
- CI workflows
- BQP / Arena / FreeLLMAPI research data
- The frozen clone `/home/user/public-apis`
- Mission 026 final report, Mission 026 commits

Note on circularity: this report records the verified remote HEAD at the time
of the push; the report's own hash cannot be recorded inside itself, so the
final report commit is noted here without embedding its own SHA.
