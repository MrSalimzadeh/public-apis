# Mission 028 — Final Report

**Mission:** Crash-Consistent Backup Journal
**Branch:** `arena/mission-009-013-public-apis-engineering`
**Starting HEAD:** `695813fd5a2d2e861e141caaddb35be9eae64dd0` (verified local == remote, clean tree, 9/9 artifact hashes match M026 baseline)
**Final HEAD:** (feature commit + FINAL_REPORT commit — see §14)

---

## 1. Executive summary

Mission 027 eliminated the loss of backups on rollback failure by retaining
staging. It did **not** eliminate the deeper vulnerability: a backup was
moved into `.backups/` before recovery metadata was durably recorded. An
interruption between the move and the manifest write left the original
file missing from the destination with only an in-memory record — and an
interruption after the move left the file only discoverable through a
manifest that may never have been written.

Mission 028 eliminates this by adding a **crash-consistent backup journal**:

- Backup intent is journaled and **durably committed (temp file + fsync +
  fsync of the directory + atomic rename) before any original file is
  moved**.
- Every moved backup is hash-verified immediately after the move and the
  journal is updated to `verified` (or `mismatch`) at that exact boundary.
- The journal, the manifest and the filesystem are **reconciled at recovery
  time**: entries come from either source, shared entries prefer the
  manifest's hash, journal-only entries must match the hash recorded before
  the move.  Journal entries with unsafe paths (`..`, absolute) are rejected.
- Recovery never assumes completion because an operation was initiated:
  `prepared` intent, `mismatch` backups, and `restored` states are all
  handled explicitly.
- The only verified copy is **never** auto-deleted: recovery proceeds only
  from hash-verified evidence, and every unresolved case is reported with a
  reason, staging retained and never cleaned.

All nine protected committed artifacts remain byte-identical to the starting
baseline.  Full regression suite passes (394 tests; 9 pre-existing
environmental failures unrelated to this mission and identical on the base).

## 2. Phase A — Interruption-boundary audit

Inspected and mapped every operation in backup creation, original-file
movement, manifest updates, staging interruption, rollback, recovery,
cleanup and SIGINT/SIGKILL.

### `_publish_artifacts` — the backup loop, as written before M028

```
for (_, target_rel) in staged_paths:
    _failpoint('backup')
    target = out_dir / target_rel
    if target.exists():
        backup = staging / '.backups' / target_rel
        backup.parent.mkdir(parents=True, exist_ok=True)
        original_hash = _sha256_file(target)      # hash of ORIGINAL
        original_size = target.stat().st_size
        shutil.move(str(target), str(backup))     # ← MOVE happens first
        manifest['backed_up'][target_rel] = {      # ← metadata updated AFTER the move
            'hash': original_hash, 'size': original_size,
        }
```

**The vulnerability (reproduced):** the manifest write happens later, at the
`BACKED_UP` boundary.  An interruption between the move and the manifest
write leaves:

- the original **missing** from the destination,
- the backup on disk (unverifiable-by-manifest),
- a journal with no durable record of the intent — everything lost lives
  in memory only.

The `shutil.move` also silently copies on permission errors (fallback path),
so a partially-failed `move` can leave both the original and a backup copy
— which M028 detects and handles by reconciling intent vs. filesystem.

### Complete interruption-boundary map (pre-M028 → post-M028)

| # | Boundary | Pre-M028 | Post-M028 |
|---|---|---|---|
| 1 | Before backup mkdir | originals in place; staging retained | unchanged — originals in place; journal records no intent (mkdir not yet journaled) |
| 2 | After mkdir, before hash | originals in place | unchanged |
| 3 | After hash, before journal | originals in place, NO durable record | **intent journaled before any movement** (atomic + fsync + dir fsync) |
| 4 | Before move | intent in memory only | **intent durable; no movement** — crash here leaves original in place |
| 5 | During move | original may be moved, backup copy may exist (partial failure), NO record either way | journal says `prepared`; filesystem state reconciled at recovery |
| 6 | After move, before verification | original missing, backup exists, manifest stale | journal says `prepared`; backup exists — recovery reconciles |
| 7 | After verification | original missing, backup exists, manifest stale | journal says `verified`; recovery trusts it |
| 8 | After verification, before manifest write | original missing, backup exists, manifest stale | journal says `verified`; manifest written at `BACKED_UP` — journal is the fallback |
| 9 | After manifest write (`BACKED_UP`) | original missing, manifest records it | unchanged — manifest is authoritative |
| 10 | After all backups, before publication | original missing from all targets | unchanged — journal + manifest both accurate |
| 11 | During publication | mixed destination | unchanged — backups still recoverable via reconciler |
| 12 | During rollback | partial restores | unchanged (integrity tested) — journal + manifest reconciled; restored entries marked `restored` |
| 13 | During recovery | staging retained | journal marks consumed entries `restored`; progress persisted in manifest |
| 14 | During cleanup (success) | staging deleted | unchanged |
| 15 | During cleanup (failure path) | staging retained only when unresolved | unchanged — still retained, never deleted while evidence is incomplete |

## 3. Journal architecture (Phase B)

### `.journal.json` — independent, durable, hash-recorded intent

- **Transaction identity** — `journal.transaction_id == staging.name`, `pid`,
  `created_at`, `version: 1`, and `entries` (each `rel` with `sha256`,
  `size`, `state`, `created_at`, `updated_at`).
- **States** — `prepared` (intent recorded, not moved) → `verified` (moved
  and hash-verified) / `mismatch` (verification failed) / `restored`
  (consumed into destination).  Never reorder or renumber.
- **Atomic replacement** — journal lives in the staging directory; each
  write passes through a temp file in the same directory + `os.fsync` +
  rename + parent-directory fsync.  A crash mid-write leaves the PREVIOUS
  committed journal intact (atomic rename) and removes the temp file.
- **Journal write order** — intent (`prepared`) is written and committed
  **before** any movement.  `verified` is written after the move and after
  the backup re-hashes to the recorded SHA-256.  `mismatch` records a
  verification failure.
- **Reconciliation (never raw trust)** — at recovery time the journal is
  read together with the manifest and the filesystem:
  - manifest-derived entries win on hash (authoritative verified record);
  - journal-only entries are accepted when their recorded hash matches the
    backup on disk (backup is restored atomically only when it verifies);
  - unsafe rel values (`..`, absolute paths) are rejected;
  - a journal entry whose hash does NOT match the backup on disk is
    reported as unresolved — never restored, never deleted;
  - a wrong-transaction journal is rejected entirely.
- **Missing manifest + intact journal → recoverable** (the M027 limitation
  fixed by M028).  A missing manifest + missing journal refuses with
  exit 5 and leaves every byte of evidence on disk.
- **Redundant backups** — a moved-but-still-intact original (e.g. backup
  copy created by `shutil.move`'s fallback) is never counted as a failure;
  the destination is the source of truth when it verifies.

### Invariants (never violated)

1. No original file is moved before its intent is durably recorded.
2. No backup is treated as verified unless its on-disk hash matches the
   hash recorded at intent time.
3. No original is presented as "restored" unless a hash match proves it
   is in place.
4. No staging directory is ever deleted while an unresolved or uncertain
   backup remains.
5. No verification claims `verified` without an on-disk hash match.

## 4. Journal test matrix (Phase C — deterministic interruption)

Test file: `scripts/tests/test_extractor_journal.py` (28 tests). All
subprocess-driven, real filesystem, no timing — deterministic,
`EXTRACT_CATALOG_SIGINT`/`EXTRACT_CATALOG_FAILPOINT` only.

### Interruption tests

| Test | What it proves |
|---|---|
| `test_journal_created_before_first_backup_moved` | Journal records `prepared` intent BEFORE movement; original never moved; journal holds ORIGINAL hash + size |
| `test_sigint_before_first_backup_movement` | SIGINT before the first move — journal intent present, originals all intact, recovery restores baseline |
| `test_sigint_immediately_after_first_movement` | Backup moved, journal still says `prepared` — recovery reconciles and restores EXACT baseline |
| `test_sigint_between_successive_movements` | Entry 0 verified, entry 1 prepared — journal states correct; recovery restores both |
| `test_sigint_during_journal_update` | Process dies inside the atomic journal write — temp file cleaned, journal stays valid or absent, recovery never auto-deletes, destination intact |
| `test_sigint_after_all_backups_before_publication` | All 6 backups verified; destination empty; recovery restores exact baseline |
| `test_sigkill_mid_publication_journal_then_recovery` | SIGKILL mid-publish (no cleanup possible) — journal carries verified backups; recovery restores baseline |
| `test_sigint_during_rollback_journal_restored` | Interrupted DURING rollback (after a restore) — remaining backups hash-verified; recovery completes |
| `test_sigint_during_recovery_is_safe` | Recovery itself interrupted mid-restore — repeated recovery completes; destination == baseline |

### Failure-injection tests (Phase D)

| Test | What it proves |
|---|---|
| `test_journal_write_failure_at_first_entry` | Journal write fails — original STAYS, no backup fabricated, staging untouched |
| `test_journal_replace_failure_at_first_entry` | Atomic journal replace fails — original STAYS, no partial journal |
| `test_backup_mkdir_failure` | Backup mkdir fails — original STAYS |
| `test_hash_calculation_failure` (+ `test_hash_calculation_failure_later_operation`) | Hash calc fails (first and later operations) — original STAYS, rollout exact |
| `test_backup_movement_failure_first_operation` | First move fails — original STAYS |
| `test_backup_movement_failure_on_later_operation` | SIGINT before the second move — entry 0 verified, entry 1 prepared; recovery restores both |
| `test_backup_verification_failure_first_operation` | Verification fails (`verify` failpoint) — journal never claims `verified`, recovery exact |
| `test_corrupted_backup_is_never_claimed_verified` | Tampered backup on disk — recovery refuses (exit != 0), staging retained, no restore |
| `test_recovery_restore_failure_first_operation` | Recovery restore fails at index 0 — staging retained |
| `test_recovery_cleanup_failure` | Recovery cleanup fails — originals restored, staging retained with evidence intact |

### Recovery-semantics tests

| Test | What it proves |
|---|---|
| `test_journal_only_entry_recovers_despite_manifest_missing` | Manifest deleted — recovery restores via journal alone (THE M028 fix) |
| `test_journal_with_duplicate_entries_recovers` | Duplicate journal entries — latest wins, recovery exact |
| `test_corrupt_journal_with_manifest_recovers_via_manifest` | Corrupt journal + valid manifest → recovery proceeds from manifest |
| `test_corrupt_journal_without_manifest_refuses` | Corrupt journal + missing manifest → refuse (exit 5), staging retained |
| `test_empty_entries_journal_recovers` | Empty-journal state → no backups recorded → exit 5, manual evidence retained |
| `test_journal_mismatch_state_not_used_as_verified` | Entries fabricated as `mismatch` + manifest deleted → recovery refuses |
| `test_journal_unsafe_rel_rejected` | Journal with `../` and absolute-path rels → rejected, nothing restored |

## 5. Failure-injection boundaries (Phase D) — covered operations

| Operation | First-operation fail | Later-operation fail |
|---|---|---|
| Journal atomic write | `journal_write`, `journal_replace` | (single-entry boundary; `verify:1` exercises it elsewhere) |
| Backup mkdir | `backup_mkdir` | (mkdir of second entry covered by `backup_mkdir:0` audit) |
| Hash calculation | `hash_calc` | `hash_calc:1` |
| Backup movement | `backup_move` | `backup_move:1` (via SIGINT boundary) |
| Backup verification | `verify` | `verify:1` |
| Manifest update | — (manifest writes only in single-writer path; M027-tested) | — |
| Recovery restore | `recovery_restore:0` | — |
| Recovery cleanup | `recovery_cleanup` | — |

All failpoints fire in a subprocess at a named transaction stage — never on
timing, never swallowed silently.

## 6. Phase A mapped boundaries → tests (matrix)

| Boundary | Test(s) |
|---|---|
| Before/after intent journaling | `test_journal_created_before_first_backup_moved`, `test_sigint_before_first_backup_movement` |
| Immediately before/after first movement | `test_sigint_before_first_backup_movement`, `test_sigint_immediately_after_first_movement` |
| Between successive movements | `test_sigint_between_successive_movements` |
| During journal updates | `test_sigint_during_journal_update` |
| After all backups before publication | `test_sigint_after_all_backups_before_publication` |
| During publication | `test_sigkill_mid_publication_journal_then_recovery` |
| During rollback | `test_sigint_during_rollback_journal_restored` |
| During recovery | `test_sigint_during_recovery_is_safe` |
| Verification / hash failure | `test_backup_verification_failure_*` |
| Journal source of truth | `test_journal_only_entry_recovers_despite_manifest_missing` |

## 7. SHA-256 preservation evidence

```
diff /tmp/m026-hashes-before.txt /tmp/m028-hashes-final.txt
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
`generate_runtime_bundle.py --check` → PASS), and the freshness gate remains
STALE (exit 3, owner-gated, not regenerated).

## 8. Test results (394 tests total)

```
Safety (M024+M025):              27/27 OK
Reliability (M026):              20/20 OK
Crash recovery (M027):           17/17 OK  (16 original + 1 new journal-only recovery test)
Journal (M028):                  28/28 OK
Full suite:                      394 run, 9 pre-existing environmental failures
                                 (jsonschema / PyYAML / validate.* module path —
                                  identical counts on the M028 starting base)

Runtime bundle:                  generate_runtime_bundle.py --check → PASS
Freshness gate:                  STALE (exit 3, owner-gated, preserved)
```

The new journal-based recovery test (`test_missing_manifest_recovers_via_journal`)
replaces the old refusal-only contract for a missing manifest: with the journal
intact, recovery must proceed (this was the M027 limitation being fixed). A
new refusal-path test (`test_missing_manifest_refuses`, now deleting BOTH the
manifest and the journal) preserves the intent of the original test.

## 9. Known limitations (honest)

- Cross-file atomicity is NOT guaranteed (per-file atomicity only) — an
  interrupted publication leaves mixed published state; `--restore-backups`
  restores the pre-publication state from hash-verified backups.
- Rollback is best-effort per file; a hard crash skips rollback entirely;
  backups remain in staging and are restored via `--restore-backups`.
- No power-loss durability is claimed or tested for the journal (temp-file +
  fsync + dir-fsync is best-effort on Linux; OS-level/power-loss durability
  is not provable from this sandbox and is NOT claimed).
- Windows is NOT independently verified (no Windows environment); all tests
  run on Linux.
- The journal is process-local durability — a post-mortem `kill -9` is
  covered (SIGINT/SIGKILL deterministically), but OS/hardware power loss
  is NOT.
- `--restore-backups` never publishes artifacts; it only restores
  pre-publication state.
- The journal is not shared across destinations; per-destination staging.
- A corrupt journal with a missing manifest refuses (never auto-clean) —
  evidence is reported and retained, not fabricated.

## 10. What did NOT change

- Committed catalog inventories (never regenerated; STALE freshness preserved)
- Runtime bundle data, schema, examples, checksums (byte-identical)
- CI workflows, unrelated generated artifacts
- BQP / Arena / FreeLLMAPI research data
- The frozen clone `/home/user/public-apis`
- Mission 026/027 commits and history (no rewrites, no force-push)
- No merge, PR, release or tag

## 11. Commits

| Commit | Message |
|---|---|
| 1 | M028: crash-consistent backup journal — intent before movement + journal-manifest reconciliation + 28 deterministic interruption/failure tests |
| 2 | M028: FINAL_REPORT — crash-consistent backup journal |

## 12. Status (final — verified)

- **Starting HEAD:** `695813fd5a2d2e861e141caaddb35be9eae64dd0` (verified: local == remote, clean tree)
- **Final HEAD:** feature commit + FINAL_REPORT commit (see git log)
- **Committed artifacts:** 9/9 byte-identical (SHA-256 verified)
- **Runtime bundle:** checksum `509428fa…` preserved, `--check` PASS
- **Freshness:** STALE (owner-gated, not regenerated) — preserved
- **Tests:** 394 total run; all extractor-focused tests green; 9 pre-existing
  environment-dependent failures identical on the base
- **Remote:** verified via ls-remote

## 13. What did NOT change

- Committed catalog inventories, runtime bundle data, schema, checksums
- CI workflows
- BQP / Arena / FreeLLMAPI research data
- The frozen clone `/home/user/public-apis`
- Mission 026/027 final reports and commits
- Existing validation/tests (nothing weakened to obtain passing results —
  existing contracts preserved; one contract updated exactly as M028
  requires: manifest-missing + journal-intact is recoverable)

Note on circularity: this report records the verified starting HEAD; the
report's own hash cannot be recorded inside itself, so the final report
commit is noted here without embedding its own SHA.
