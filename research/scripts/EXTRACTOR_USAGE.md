# Extractor Usage — safe, transactional, non-destructive execution

**Script:** `research/scripts/extract_catalog.py`
**Contract (Missions 024 + 025):** protected committed artifacts are never
overwritten silently; output publication is staged, validated and
atomically renamed per file; failures never leave partial file content.

## Quick reference

```bash
# Scratch destination (never touches committed artifacts):
python3 research/scripts/extract_catalog.py README.md --out-dir /tmp/catalog-extract

# No writes at all — reports the plan and the protection status:
python3 research/scripts/extract_catalog.py README.md --dry-run

# Against a fresh destination:
python3 research/scripts/extract_catalog.py README.md --out-dir /tmp/scratch

# Explicit regeneration of protected committed artifacts (owner sign-off):
python3 research/scripts/extract_catalog.py README.md --force
```

## Execution pipeline — exact ordering

```
1. Input validation      — missing or non-UTF-8 README → exit 2, nothing written
2. Extraction + hard check — parser errors → exit 2, nothing written
3. In-memory artifact build — JSON dicts + CSVs, all built before any write
4. Protected-destination check — if any protected file exists → exit 3
   (writes only; does NOT affect dry-run)
5. Dry-run                — reports the plan, the destination and the
   protection status; writes nothing (no mkdir, no temp files)
6. Staged publication     — every artifact is staged atomically to a
   uuid-named staging directory, validated, then renamed into place
   (per-file atomic replace)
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
- `--out-dir <dir>`: explicit destination root; the five protected
  artifacts + `parse-diagnostics.json` are written under
  `<dir>/{api-catalog,mcp-catalog}/`.
- `--dry-run`: computes the artifacts and prints the report. **Writes
  nothing** — no directory creation, no temp files, no staging. The
  destination is never created.
- Nothing is written unless extraction succeeds AND overwrite
  authorization is in place (or the destination is fresh).

## Dry-run report

Dry-run writes nothing and reports:
- The destination directory and every planned output path.
- The protection status: whether any protected files already exist (and an
  actual run would refuse without `--force`) or none exist (and the run
  would proceed).
- Entry counts and diagnostics (errors/warnings — never suppressed).
- Exit code 0 when the report completes (regardless of destination state).
  Exit code 2 if input/extraction is invalid (same as a plain run).

Dry-run is informative, not authorizing — a protected destination still
refuses on an actual run (exit 3).

## Protected destinations (never overwritten without `--force`)

If any of the following **already exists** in the destination directory,
the script refuses to write without `--force` (exit 3):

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
024/freshness gate exit 3). Do **not** regenerate committed artifacts as a side
effect of an unrelated run.

## Multi-file publication guarantees \u26a0\ufe0f — read carefully

### What is guaranteed

1. **Per-file atomicity** — every published file is written via temp file +
   rename (`os.replace`), so no file is ever observed truncated or partially
   written. This is portable across POSIX and Windows filesystems.
2. **Stage-then-validate-then-publish** — all six artifacts are staged in a
   uuid-named staging directory, **validated** (JSON parses, counts match,
   API CSV ↔ JSON ↔ verification-status agree), then renamed into place
   one by one. A validation failure aborts the publication with **nothing
   published**.
3. **Pre-existing file preservation** — before the first rename, any
   existing target is moved to `.staging-<uuid>/.backups/`. If publication
   fails after that, pre-existing files are restored from the backup. They
   are never destroyed by a failed run.
4. **Staged cleanup** — the staging directory (and any `.backups/` inside
   it) is removed on success and on failure. No `.staging-*` residue is
   left behind in normal operation.
5. **No writes outside the destination directory** — the script only ever
   creates and deletes files under `--out-dir` (staging lives inside it).

### What is NOT guaranteed

**Cross-file atomicity** is not achievable portably. The mission treats each
file as an individual atomic replace — there is no `RENAME` of a directory
that atomically swaps all six files at once. Specific consequences:

- **Crash mid-publish** (SIGINT/SIGTERM/power loss between per-file
  renames) leaves the destination with earlier files replaced and later
  files untouched. It is not a torn state of a single file (atomicity is
  per file), but it IS a partially-updated set. Staging is NOT guaranteed
  to be cleaned up by a hard-killed process.
- **Concurrent invocations** into the same destination are NOT serialized.
  There is no advisory lock. Two processes can target the same destination;
  both stage independently, and the per-file renames can race. Outcomes
  include a successful run and/or a failed run with restored pre-existing
  files. Neither process guarantees the other's writes are consistent.
- **Rollback is best-effort, not transactional.** Rollback restores
  pre-existing files only if the backup move succeeded. If the crash happens
  between the backup move and the first rename, the pre-existing file is
  preserved in the backups directory (not restored to place), and on the
  next invocation the destination appears in a slightly inconsistent state
  (pre-existing file absent, fewer published). The cleanest path on crash is
  to re-run the script.
- **No fsync on the directory entry** — durability of the rename is OS-
  dependent. Most filesystems provide this on process exit; do not assume
  durability across hard power loss.

**Do not claim the publication is atomic across all six artifacts.** The
honest statement: every file is individually atomic, staging is validated,
and rollback preserves pre-existing files on graceful failure. Crash
behavior and concurrency are best-effort.

### Concurrency / parallel runs

Concurrent invocations of the extractor against the same destination are
NOT serialized and NOT guaranteed to be consistent. Neither correctness nor
atomicity is claimed for the concurrent case. Do not run the extractor
concurrently into the same destination.

## Failure semantics

| Stage | Behavior | Output |
|---|---|---|
| Missing/unreadable README | exit 2, actionable message | nothing written |
| Non-UTF-8 README | exit 2, actionable message | nothing written |
| Hard parse errors (e.g. missing MCP section) | exit 2, diagnostics printed | nothing written |
| Protected destination exists (no `--force`) | exit 3, names protected files | nothing written |
| Dry-run with invalid input | exit 2, same as plain run | nothing written |
| Staging/validation failure | exit 2, staging removed | destination unchanged (pre-existing files preserved) |
| Publish failure (I/O error) | exit 2, pre-existing files preserved, staging removed | earlier files may be replaced; later files untouched |

Exit codes:

| Code | Meaning |
|---|---|
| 0 | success (or `--dry-run` completed) |
| 2 | input unusable, hard extraction failure, or publication failure; nothing is written or pre-existing files are preserved |
| 3 | overwrite protection refusal (writes only, `--force` to override) |

## Exact behaviour on consecutive runs

1. Normal run against a fresh destination → writes all six files (exit 0).
2. Normal run against an existing destination with protected files → exit 3 (no writes).
3. Dry-run against any destination → exit 0, nothing written.
4. `--force` run over an existing destination → overwrites protected files (exit 0); pre-existing files are preserved in a backup during publication and restored if publication fails.
5. Failed publication → exit 2; earlier files may already be replaced, later files untouched; pre-existing files are restored on rollback. No partial file content ever exists.
6. `--force` run with a destination containing protected files → allowed.

## Migration considerations

- Existing callers that import the module (`verify_inventory_freshness.py`,
  `audit_identity_migration.py`) are unaffected — only `main()` +
  publication internals were hardened.
- The CI workflow (`research_branch.yml`, catalog-extraction gate) invokes
  the script in a fresh scratch directory; this continues to work with no
  flags.
- Legitimate in-repo regeneration continues to work but now requires an
  explicit `--force` (owner authorization) or a fresh `--out-dir`.
- The exit codes (0/2/3) are unchanged from Mission 024 — no caller-visible
  breakage beyond the new dry-run-against-protected-destination behavior
  (dry-run now works and reports the plan, instead of refusing).
