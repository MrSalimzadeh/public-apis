# Extractor Usage — safe, non-destructive execution

**Script:** `research/scripts/extract_catalog.py`
**Contract (Mission 024):** protected committed artifacts are never
overwritten silently.

## Safe invocation (recommended)

```bash
# Compute + validate in scratch — writes nothing in the repo:
python3 research/scripts/extract_catalog.py README.md --out-dir /tmp/catalog-extract

# or without writing at all:
python3 research/scripts/extract_catalog.py README.md --dry-run

# or against a scratch directory (also works with the committed repo default):
cd /tmp/audit-scratch && python3 /path/to/extract_catalog.py README.md
```

## Input path

- The first positional argument is `<path-to-README.md>` — required, explicit,
  no default repo assumption. Missing or unreadable input → clean error
  (exit 2), nothing written.

## Output destination

- Default: `./research/` (relative to the working directory).
- `--out-dir <dir>`: explicit destination root; the five committed
  artifacts + `parse-diagnostics.json` are written under
  `<dir>/{api-catalog,mcp-catalog}/`.
- `--dry-run`: computes all artifacts and prints the report; writes nothing.
- Nothing is written unless the extraction succeeds AND overwrite
  authorization is in place.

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
deliberately out of sync with the current README (STALE, per Mission 018/020
— freshness gate exit 3). Do **not** regenerate committed artifacts as a side
effect of an unrelated run.

## Explicit overwrite authorization

```bash
# Authorized regeneration of protected committed artifacts (owner sign-off):
python3 research/scripts/extract_catalog.py README.md --force
```

This is the explicit, intentional replacement path. The committed artifacts
are never rewritten without it.

## Failure semantics

| Stage | Behavior | With artifacts in place? |
|---|---|---|
| Missing/unreadable README | exit 2, actionable message | nothing written |
| Non-UTF-8 README | exit 2, actionable message | nothing written |
| Hard parse errors (e.g. missing MCP section) | exit 2, diagnostics printed | nothing written |
| Protected destination exists | exit 3, names the protected files | nothing written |
| Write-phase failure | exit 2, names what was already written; nothing deleted | existing files per atomically (no partial file content) |

Atomicity: every file is written via temp-file + rename — a crash mid-write
never leaves a partially-written file.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | success (or `--dry-run` completed) |
| 2 | input unusable or hard extraction failure; no artifacts written |
| 3 | overwrite protection refusal; no artifacts written |

## Migration considerations

- Existing callers that import the module (`verify_inventory_freshness.py`,
  `audit_identity_migration.py`) are unaffected — only `main()` was hardened.
- The CI workflow (`research_branch.yml`, catalog-extraction gate) invokes
  the script in a fresh scratch directory; this continues to work with no
  flags.
- Legitimate in-repo regeneration continues to work but now requires an
  explicit `--force` (owner authorization) or a fresh `--out-dir` (e.g. a
  scratch directory).
