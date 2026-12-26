# Extractor Usage — safe, transactional, concurrent, recoverable execution

**Script:** `research/scripts/extract_catalog.py`
**Contract (Missions 024 + 025 + 026 + 027):** protected committed artifacts
are never overwritten silently; output publication is staged, validated and
atomically renamed per file; same-destination publications are serialized by an
advisory lock; every backup is hash-verified before it is used; backups are
NEVER deleted while restoration is incomplete or uncertain; stale staging is
detected and recoverable through explicit, safe, repeatable procedures.

## Quick reference

```bash
# Scratch destination (never touches committed artifacts):
python3 research/scripts/extract_catalog.py README.md --out-dir /tmp/catalog-extract

# No writes at all — reports the plan and the protection status:
python3 research/scripts/extract_catalog.py README.md --dry-run

# Explicit regeneration of protected committed artifacts (owner sign-off):
python3 research/scripts/extract_catalog.py README.md --force

# Auto-clean verified-abandoned staging (no backups):
python3 research/scripts/extract_catalog.py README.md --out-dir /tmp/scratch --recover-stale-staging

# Standalone recovery of backed-up originals (explicit, stand-alone):
python3 research/scripts/extract_catalog.py --out-dir /tmp/scratch --restore-backups
```

## Execution pipeline — exact ordering

```
1. Input validation          — missing or non-UTF-8 README → exit 2
2. Extraction + hard check   — parser errors → exit 2, nothing written
3. In-memory artifact build  — JSON dicts + strings built before any write
4. Protected-destination check — existing protected file → exit 3
   (writes only; dry-run is NOT blocked by this gate)
5. Dry-run                   — reports plan, destination, protection status,
                              stale-staging list; writes NOTHING (no mkdir,
                              no temp files, no lock)
6. Stale-staging report      — informational note; never fails
7. Publication lock          — same-destination advisory lock (exit 4 on contention).
                              Dry-run never acquires this lock.
   (--restore-backups performs the recovery flow instead of publishing.)
8. Selective recovery        — --recover-stale-staging: clean verified-abandoned
                              staging with no backups; exit 5 if manual recovery needed
9. Staged publication        — stage → validate → backup → publish → verify → commit
```

## Input path

- The first positional argument is `<path-to-README.md>` — required for normal
  publication (explicitly rejected if missing).  Not required for
  `--restore-backups`, which never reads the README (recovery is driven by the
  staging manifest).
- Non-UTF-8 bytes → exit 2, actionable message, nothing written.
- Input validation failures fail in dry-run mode too.

## Output destination

- Default: `./research/` (relative to the working directory).
- `--out-dir <dir>`: explicit destination root; the six artifacts are written
  under `<dir>/{api-catalog,mcp-catalog}/`.
- `--dry-run`: computes artifacts and prints the report. **Writes nothing** —
  no directory creation, no temp files, no staging.
- The lock file `.extractor-publish.lock` is created inside the destination root;
  it is an informational marker (owner pid + timestamp), never a staging or
  backup artifact, and is never deleted by the script.

## Transaction states

Every publication writes a manifest to the staging directory
(`.staging-<8 hex>/.manifest.json`) with an explicit transaction state.  The
state is updated ATOMICALLY at each phase boundary — the published file is the
source of truth, the manifest is the record of the transaction.

**Crash-consistent journal (Mission 028).**  Before any original file is
moved into `.backups/`, the backup is recorded in an independent
**backup journal** (`.staging-<8 hex>/.journal.json`).  The journal is written
with the same atomic temp-file + fsync + rename discipline as the manifest and
is fsynced before any movement begins.  This is the record that survives a
crash between the original being moved and the manifest being updated — the
manifest only records backups that were verified (and is only written after
the backup phase completes).  The journal is read-only evidence, never trusted
blindly: at recovery time it is **reconciled with the filesystem state** —
shared entries prefer the manifest's hash; journal-only entries must match the
hash recorded before the move.

Journal entries record: `rel`, `sha256`, `size`, `state` (`prepared` /
`verified` / `mismatch` / `restored`), `transaction_id`, `created_at`,
`updated_at`.  `prepared` means the intent was durably recorded BEFORE the
original was moved; `verified` means the backup was moved and re-hashed
successfully; `mismatch` means the backup does NOT match the recorded hash
(never restored); `restored` means the backup was already placed back in
place and verified.

```
STAGING ──▶ STAGED ──▶ VALIDATED ──▶ BACKED_UP ──▶ PUBLISHING ──▶ COMMITTED
                                        │
                                        ├── (publication fails) ──▶ ROLLING_BACK
                                        │                          │
                                        │                          ├── verified ──▶ RECOVERED
                                        │                          │                    │
                                        │                          │                    └── cleanup → done
                                        │                          └── incomplete? ──▶ RECOVERY_REQUIRED
                                        │                                                   │
                                        │                                                   └── NEVER auto-cleaned
                                        │
                               (interruption) → manifest retained with stage + verified evidence
```

| State | Meaning | Recovery action |
|---|---|---|
| `STAGING` / `STAGED` / `VALIDATED` | Files written (incompletely) and validated | Do NOT touch if pid alive. Backups (if any) restore the destination. |
| `BACKED_UP` | Pre-existing targets moved into `.backups/` | Backups are preserved originals. Restore via `--restore-backups`. |
| `PUBLISHING` | Replacing targets one by one | Mixed destination (some published, some backed up). Restore via `--restore-backups`. |
| `COMMITTED` | All targets replaced | Publication succeeded. Verify published hashes, then clean staging. DO NOT restore backups. |
| `ROLLING_BACK` | Restoring from backups | Interrupted recovery — restore remaining backups via `--restore-backups`. |
| `RECOVERED` | Rollback verified — all restored files hash-verified | Staging retained only because cleanup failed. Verify targets, then clean. |
| `RECOVERY_REQUIRED` | Rollback incomplete — one or more backups unresolved | **NEVER auto-clean.** Manual recovery + `--restore-backups`. |

The manifest records: `version`, `pid`, `created_at`, `stage`, `files`,
`backed_up` (rel → `{hash, size}` — the ORIGINAL SHA-256 at backup time),
`published`, `restored`, `unresolved`, `published_hashes` (commit time),
`rollback` (`none | success | partial | failed`), `error`, `cleanup_error`.

The manifest is the authoritative record of **verified** backups (written
after the backup phase completes).  The journal is the durable record of
**intent** (written before any movement).  A crash between the move and the
journal verification leaves the journal in `prepared` state while the backup
is already moved — recovery reconciles intent, backup and destination state by
hash.

## Backup retention guarantees

- Pre-existing targets are moved into `<staging>/.backups/<rel>` BEFORE any
  target is replaced.  Each original is recorded with its SHA-256 hash in
  the **backup journal** (before the move) and in the **manifest** (after
  verification succeeds).
- Every backup is **hash-verified before being moved back** (atomic per-file
  `os.replace`).  A backup that fails verification is never used.
- The staging directory is **never deleted** while any backup is unresolved
  or uncertain.  An interrupted, crashed or failed publication leaves
  `<staging>/.backups/` + journal + manifest available.
- Successful publication and verified rollback are the ONLY states in which
  the staging directory is deleted (and cleanup failure is reported, never
  silent).
- Cleanup failure never hides the original publication error — the original
  error is reported first, then rollback results, then cleanup status.
- A successful rollback is re-verified (hash match) before deletion.
- An unverified backup (journal `prepared` / mismatch) is never treated as
  verified; it is either restored only when its hash matches the recorded
  journal hash, or reported as unresolved — never deleted.

## Multi-file publication guarantees — read carefully

### What is guaranteed

1. **Per-file atomicity** — every file is written via temp file + rename
   (`os.replace`); no file is ever observed truncated or partial.
2. **Stage → validate → publish** — all six artifacts are staged in a
   uuid-named staging directory, validated (JSON parses, counts/CSVs agree),
   then renamed into place one by one. Validation failure aborts with
   nothing published.
3. **Pre-existing file preservation** — existing targets are moved into
   `<staging>/.backups/` before the first rename.  A graceful failure after
   that point restores pre-existing files from the backup (hash-verified).
   They are never destroyed by a failed run.
4. **Staged cleanup** — the staging directory is removed only after a
   committed publication is verified (or a fully verified rollback), and
   cleanup failures are reported loudly (never silently orphaned).
5. **No writes outside the destination directory** — the script only ever
   creates and deletes files under `--out-dir`.

### What is NOT guaranteed

- **Cross-file atomicity** — per-file atomicity only. A hard kill mid-publish
  can leave earlier files replaced and later files untouched. Staging may
  also be left behind (with backups).
- **Rollback is best-effort per file** — restoration is hash-verified, but
  a hard crash (SIGINT/SIGKILL/power loss) skips the rollback path entirely;
  pre-existing files remain in the staging backup directory.  Recovery via
  the documented procedure restores the pre-publication state.
- **No fsync on the directory entry** — durability across power loss is
  OS-dependent.
- **Recovery restores the pre-publication state** — `--restore-backups`
  restores originals from backups; it does NOT fabricate artifacts.

Never claim atomic publication across all six artifacts.

## Concurrency — cross-process publication lock

Same destination ⇒ single publication at a time:

| Requirement | Implementation |
|---|---|
| Same-destination parallel runs | Serialized — only one can publish |
| Lock acquisition | `fcntl.flock(LOCK_EX \| LOCK_NB)` (POSIX) / `msvcrt.locking(LK_NBLCK)` (Windows) |
| Lock acquisition failure | exit 4, actionable message naming the lock file |
| Lock release | On normal completion AND on any exception (context manager) |
| Crash behavior | OS releases the held lock when the holder exits, even if killed — no stale lock file blocks future runs |
| Lock file identity | `.extractor-publish.lock`, informational; never deleted; never mistaken for staging or backup |
| Different destinations | Fully independent — no mutual blocking |

**Limitations:**
- The lock is **advisory** — it cannot stop a process that ignores it.
- Locking does NOT protect against writers that bypass the script.
- Windows locking is implemented but not independently verified here (all
  tests run on Linux). Treat Windows locking as best-effort.

## Stale staging detection and recovery

The publication staging directory is named `.staging-<8 hex chars>` and
contains a `.manifest.json` and (Mission 028) a `.journal.json`. Detection is
read-only, automatic on every non-dry-run invocation, and never deletes
anything on its own.

| Classification | Condition | Auto-cleanable? |
|---|---|---|
| `active` | Manifest or journal names a live pid | Never |
| `recovery_required` | Backups preserved (manifest v2, or journal entries, or backups on disk) | Never |
| `committed_cleanup_pending` | Publication COMMITTED; staging retained only because cleanup failed/was interrupted | Verify + clean via `--restore-backups` |
| `verified_recovered_cleanup_pending` | Rollback verified; staging retained only because cleanup failed/was interrupted | Verify + clean via `--restore-backups` |
| `abandoned` | Pid dead (POSIX) or older than grace period, NO backups (or journal-unreadable) | Yes — `--recover-stale-staging` |
| `ambiguous` | No/unreadable manifest or journal, or age cannot be proven safe | Never |

### Recovery procedures

#### `--recover-stale-staging` (opt-in, cleans abandoned no-backup staging)

```bash
python3 research/scripts/extract_catalog.py README.md --out-dir /tmp/scratch --recover-stale-staging
```

Clean verified-abandoned staging dirs with NO backups.  Active, backup-holding,
mid-transaction and ambiguous staging are NEVER deleted — they are reported
with the reason and exit 5 is returned.

#### `--restore-backups` (standalone, explicit recovery of preserved backups)

```bash
python3 research/scripts/extract_catalog.py --out-dir /tmp/scratch --restore-backups
```

For every staging directory this command:
- Reconciles the **backup journal** (intent + verification state) with the
  **manifest** (authoritative verified-backup record) and the filesystem
  state.  Entries are accepted from either source; shared entries prefer the
  manifest's hash.  A missing manifest with an intact journal is still
  recoverable; an unreadable journal AND an unreadable manifest refuse (exit 5).
- Never deletes backups or staging that could not be verified.  A journal
  entry whose recorded hash does not match the backup on disk is reported as
  unresolved — never restored.
- Restores every recorded original (atomic `os.replace`).
- Verifies each restored target against the recorded hash.
- Cleans the staging directory ONLY after everything restored+verified.
- For `COMMITTED` staging with cleanup failure: verifies the published files
  against the recorded commit-time hashes, then cleans (never restores backups).
- For `RECOVERED` staging with cleanup failure: verifies the restored targets,
  then cleans.
- For active staging (live pid in manifest or journal): refuses — never touches
  a live process's staging directory.
- For ambiguous/corrupt/missing state: reports the exact reason, retains the
  staging directory, exit 5.

The command never publishes anything, never deletes unverifiable evidence,
and never hides errors.  Repeating it is idempotent.

### Manual recovery instructions

| Situation | What to do |
|---|---|
| Active staging | Wait for the holder. Do NOT delete it. |
| `RECOVERY_REQUIRED` staging | Run `--restore-backups`.  Inspect `.backups/` if it reports unresolved files. NEVER delete. |
| `COMMITTED` staging | Verify the published artifacts in the destination. Clean the staging directory manually or via `--restore-backups`. |
| Ambiguous staging (no manifest and no readable journal) | Inspect manually. If it contains only staged artifacts (recomputable) and re-verify it is safe, remove by hand. |
| `STAGING` staging | Pioneer of an interruption in the earliest stage — no backups, nothing published. Clean via `--recover-stale-staging`. |

## Failure semantics

| Stage | Behavior | Output |
|---|---|---|
| Missing/unreadable README | exit 2, actionable message | nothing written |
| Non-UTF-8 README | exit 2, actionable message | nothing written |
| Hard parse errors | exit 2, diagnostics printed | nothing written |
| Protected destination exists (no `--force`) | exit 3 | nothing written |
| Lock contention | exit 4, lock file named | nothing written |
| Stale staging requires manual recovery (with `--recover-stale-staging`) | exit 5 | nothing published |
| Staged validation failure | exit 2 | destination unchanged |
| Publication failure (I/O error) | exit 2; rollback restores pre-existing files (hash-verified); unresolved backups retained | earlier files may be replaced; later untouched |
| Rollback failure (partial/failed) | exit 2; ROLLBACK FAILED + manual instructions; staging retained with backups | destination mixed; evidence preserved |
| Cleanup failure after success | publication succeeded, exit 0; staging retained; NOT reported as fully clean | artifacts in place; staging retained |
| Interruption (SIGINT/SIGKILL) | whatever state exists may remain | per-file atomicity holds; staging retained with backups |

## Exit codes

| Code | Meaning |
|---|---|
| 0 | success (or `--dry-run` completed; or `--restore-backups` completed; or cleanup failure after a successful publication — reported on stderr) |
| 2 | input/extraction/validation/publication failure; nothing written or pre-existing files preserved |
| 3 | overwrite protection refusal (writes only; `--force` to override) |
| 4 | publication lock unavailable (same-destination contention) |
| 5 | manual recovery required — `--recover-stale-staging` found unverifiable staging, or `--restore-backups` could not verify every backup |

## Deterministic failure injection (test-only)

`EXTRACT_CATALOG_FAILPOINT` and `EXTRACT_CATALOG_SIGINT` are test-only
environment variables. **NEVER set them in production.**

- `EXTRACT_CATALOG_FAILPOINT`: `staging_mkdir`, `stage_write`,
  `staged_validation`, `backup`, `publish_first`, `publish_later`,
  `rollback`, `rollback:<k>` (index-qualified — fails only the k-th rollback
  attempt), `cleanup`.
- `EXTRACT_CATALOG_SIGINT`: `<stage>:<signal>[:<index>]` with stage in
  `created`/`staged`/`validated`/`backed_up`/`publishing`/`publish_first`/
  `publish_later`/`committed`/`cleanup`/`rollback_after`, signal in
  `SIGINT`/`SIGTERM`/`SIGKILL`. The signal is delivered to the current
  process at the named stage — deterministic, no timing.

## Migration considerations

- Existing callers that import the module (`verify_inventory_freshness.py`,
  `audit_identity_migration.py`) are unaffected — only `main()` +
  publication internals were hardened.
- The CI workflow (`research_branch.yml`, catalog-extraction gate) invokes
  the script in a fresh scratch directory; it continues to work with no
  flags. The lock file is created inside the scratch destination and is
  harmless there.
- New flags (`--restore-backups`) and new exit codes (4, 5) are additive:
  existing callers that check for `0`/`2`/`3` continue to work. Callers
  relying on "default run never leaves staging" should re-check: active
  staging reported on a non-clean destination is now surfaced.
- A rollback that completes SUCCESSFULLY no longer deletes the staging
  directory — leftover staging with backups is classified `recovery_required`
  and is only cleaned after full verification (`--restore-backups`).
