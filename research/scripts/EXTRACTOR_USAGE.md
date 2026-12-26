# Extractor Usage — safe, transactional, concurrent, recoverable execution

**Script:** `research/scripts/extract_catalog.py`
**Contract (Missions 024 + 025 + 026):** protected committed artifacts
are never overwritten silently; output publication is staged, validated
and atomically renamed per file; same-destination publications are
serialized by a cross-process lock; stale staging is detected and handled
safely; failures never leave partial file content.

## Quick reference

```bash
# Scratch destination (never touches committed artifacts):
python3 research/scripts/extract_catalog.py README.md --out-dir /tmp/catalog-extract

# No writes at all — reports the plan and the protection status:
python3 research/scripts/extract_catalog.py README.md --dry-run

# Explicit regeneration of protected committed artifacts (owner sign-off):
python3 research/scripts/extract_catalog.py README.md --force

# Safe recovery of verified-abandoned staging directories (never deletes
# active staging, staging with backups, or ambiguous staging):
python3 research/scripts/extract_catalog.py README.md --out-dir /tmp/scratch --recover-stale-staging
```

## Execution pipeline — exact ordering

```
1. Input validation          — missing or non-UTF-8 README → exit 2
2. Extraction + hard check   — parser errors → exit 2, nothing written
3. In-memory artifact build   — JSON dicts + strings built before any write
4. Protected-destination check — existing protected file → exit 3
   (writes only; dry-run is NOT blocked by this gate)
5. Dry-run                   — reports plan, destination, protection status,
                              stale-staging list; writes NOTHING (no mkdir,
                              no temp files, no lock)
6. Stale-staging report      — informational note; never fails
7. Publication lock          — same-destination advisory lock (exit 4 on
                              contention).  Dry-run never acquires this lock.
8. Selective recovery        — --recover-stale-staging: clean verified-
                              abandoned staging with no backups; exit 5 if
                              anything requires manual recovery
9. Staged publication        — stage → validate → backup → publish → clean
```

## Input path

- The first positional argument is `<path-to-README.md>` — required, explicit,
  no default repo assumption. Missing or unreadable input → clean error
  (exit 2), nothing written.
- Non-UTF-8 bytes → exit 2, actionable message, nothing written.
- Input validation failures fail in dry-run mode too (dry-run is never a
  bypass around invalid input).

## Output destination

- Default: `./research/` (relative to the working directory).
- `--out-dir <dir>`: explicit destination root; the five protected artifacts
  + `parse-diagnostics.json` are written under `<dir>/{api-catalog,mcp-catalog}/`.
- `--dry-run`: computes artifacts and prints the report. **Writes nothing** —
  no directory creation, no temp files, no staging.
- The publication lock file `.extractor-publish.lock` is created inside the
  destination root; it is an informational marker (owner pid + timestamp),
  never a staging or backup artifact, and is never deleted by the script.

## Dry-run report

Dry-run writes nothing and reports:
- The destination directory and every planned output path.
- The protection status: whether any protected files already exist (and an
  actual run would refuse without `--force`) or none exist.
- Entry counts, diagnostics (errors/warnings — never suppressed).
- Any staging directories found (informational; nothing deleted).

Exit 0 when the report completes; exit 2 if input or extraction is invalid.
Dry-run is informative, not authorizing — a protected destination still
refuses on an actual run (exit 3).

## Protected destinations (never overwritten without `--force`)

| Protected file | Relative path |
|---|---|
| API inventory | `api-catalog/api-inventory.json` |
| API inventory CSV | `api-catalog/api-inventory.csv` |
| MCP inventory | `mcp-catalog/mcp-inventory.json` |
| MCP inventory CSV | `mcp-catalog/mcp-inventory.csv` |
| Verification status | `api-catalog/verification-status.json` |

The untracked `parse-diagnostics.json` is a generated scratch artifact and
may be overwritten normally.

**Committed artifacts are authoritative.** The committed inventory is
deliberately out of sync with the current README (STALE, per Mission
018/020 — freshness gate exit 3). Do **not** regenerate committed artifacts as a
side effect of an unrelated run.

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
  Processes started with mismatched `--out-dir` values are NOT mutually
  serialized (the lock is per-destination).
- Windows locking is implemented but not independently verified in this
  repository's Linux test environment. Treat Windows locking as
  best-effort.
- Locking does NOT protect against writers that bypass the script.

## Multi-file publication guarantees \u26a0\ufe0f — read carefully

### What is guaranteed

1. **Per-file atomicity** — every file is written via temp file + rename
   (`os.replace`); no file is ever observed truncated or partial.
2. **Stage → validate → publish** — all six artifacts are staged in a
   uuid-named staging directory, validated (JSON parses, counts/CSVs agree),
   then renamed into place one by one. Validation failure aborts with
   nothing published.
3. **Pre-existing file preservation** — existing targets are moved to
   `.staging-<uuid>/.backups/` before the first rename. A graceful failure
   after that point restores pre-existing files from the backup. They are
   never destroyed by a failed run.
4. **Staged cleanup** — the staging directory is removed on success and on
   failure (best-effort). A cleanup failure is reported loudly and the leftover
   is left in place (never silently orphaned).
5. **No writes outside the destination directory** — the script only ever
   creates and deletes files under `--out-dir`.

### What is NOT guaranteed

- **Cross-file atomicity** — per-file atomicity only. A hard kill mid-publish
  can leave earlier files replaced and later files untouched. Staging may
  also be left behind.
- **Rollback is best-effort** — graceful failures restore pre-existing
  files. A hard crash (SIGINT/SIGKILL/power loss) skips the rollback path
  entirely; pre-existing files may remain in the staging backup directory.
  Running the script again over the current state is the reliable path.
- **No fsync on the directory entry** — durability across power loss is
  OS-dependent.

Never claim atomic publication across all six artifacts.

## Stale staging detection and recovery

The publication staging directory is named `.staging-<8 hex chars>` and
contains a `.manifest.json` (`pid`, `created_at`, `stage`, `files`).

Detection is read-only, automatic on every non-dry-run invocation, and
never deletes anything on its own. It classifies each `.staging-*`:

| Classification | Condition | Auto-cleanup possible? |
|---|---|---|
| **active** | Manifest names a live pid | Never |
| **abandoned** | Pid is dead (POSIX) OR older than grace period (Windows fallback), no backups | Yes — with `--recover-stale-staging` |
| **abandoned** | Pid is dead, backups present | **No** — manual recovery required |
| **ambiguous** | No/unreadable manifest, invalid timestamp, or too recent to prove abandoned (when pid check is unavailable) | Never |

### Recovery (opt-in)

```bash
python3 research/scripts/extract_catalog.py README.md --out-dir /tmp/scratch --recover-stale-staging
```

Behavior:
- Verified-abandoned staging dirs **with no backups** are removed (exit 0).
- Active staging, staging with backups, or ambiguous staging are **never
  deleted** — they are reported with the reason and exit 5 is returned
  (nothing is published when manual recovery is required).
- Repeating the command is idempotent — a clean destination reports nothing
  to clean and proceeds normally.
- `--dry-run` + `--recover-stale-staging`: reports classifications and exits 0; nothing is deleted.

### Manual recovery instructions

| Situation | What to do |
|---|---|
| Active staging found | Wait for the holder to finish. Do NOT delete it. |
| Staging with backups | **Do NOT delete the backup directory.** Inspect `.staging-<uuid>/.backups/` — the original pre-existing files live there. Restore them manually by copying each file back to its relative target. The published files (if any) are safe — re-running the extractor replaces them. |
| Ambiguous staging (no manifest) | Inspect the directory manually. If it contains only staged artifacts (recomputable) and you are confident no valuable data lives there, remove it manually. |
| Staging leftover reported on next run | Same instructions as above; the next run reports the same staging. |

## Failure semantics

| Stage | Behavior | Output |
|---|---|---|
| Missing/unreadable README | exit 2, actionable message | nothing written |
| Non-UTF-8 README | exit 2, actionable message | nothing written |
| Hard parse errors | exit 2, diagnostics printed | nothing written |
| Protected destination exists (no `--force`) | exit 3 | nothing written |
| Lock contention | exit 4, lock file named | nothing written |
| Stale staging requires manual recovery (with `--recover-stale-staging`) | exit 5 | nothing published |
| Staged validation failure | exit 2 | destination unchanged (pre-existing files preserved) |
| Publication failure (I/O error) | exit 2, pre-existing files preserved | earlier files may be replaced; later untouched |
| Cleanup failure after success | publication succeeded, exit 0; staging leftover reported | artifacts in place; staging leftover reported |
| Interruption (SIGINT/SIGKILL) | whatever partial state exists may remain | staging leftover possible; no file is truncated |

## Exit codes

| Code | Meaning |
|---|---|
| 0 | success (or `--dry-run` completed; or cleanup failure after a successful publication — reported on stderr) |
| 2 | input/extraction/validation/publication failure; nothing written or pre-existing files preserved |
| 3 | overwrite protection refusal (writes only; `--force` to override) |
| 4 | publication lock unavailable (same-destination contention) |
| 5 | stale staging requires manual recovery (with `--recover-stale-staging`) |

## Deterministic failure injection (test-only)

`EXTRACT_CATALOG_FAILPOINT` is a test-only environment variable. When set
(comma-separated list of stage names), the extractor raises deterministically
at the named stage — used by the test suite to cover every publication stage
without timing. Never set it in production.

Supported stage names (test-only):
`staging_mkdir`, `stage_write`, `staged_validation`, `backup`,
`publish_first`, `publish_later`, `rollback`, `cleanup`.

## Migration considerations

- Existing callers that import the module (`verify_inventory_freshness.py`,
  `audit_identity_migration.py`) are unaffected — only `main()` +
  publication internals were hardened.
- The CI workflow (`research_branch.yml`, catalog-extraction gate) invokes
  the script in a fresh scratch directory; it continues to work with no
  flags. The lock file is created inside the scratch destination and is
  harmless there.
- New flags `--recover-stale-staging` and the new exit codes (4, 5) are
  additive and backward-compatible: existing callers that check for `0`/`2`/`3`
  continue to work. Callers that relied on "default run never leaves
  staging" should re-check: active staging reported on a non-clean destination
  is now surfaced.
