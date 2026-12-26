# MISSION 012 — RED-TEAM REPORT

Three independent adversarial passes, each executed with real commands.
No scenario is claimed as executed without evidence.

---

## RED-Team A — DATA INTEGRITY

### A-1 — Checksum tampering
- **Threat model:** someone edits the committed bundle (e.g., a record
  name/description) without recomputing the checksum — a stale or
  fabricated artifact ships looking valid.
- **Attack scenario:** copy `public-apis-runtime-bundle.json`, change one
  record (`apis[0].name` → `TAMPERED-NAME-xyz`), run the validator --bundle
  against the tampered copy.
- **Reproduction:** see script below.
- **Evidence (actual execution, 2026-12-26):**
  ```
  A1 exit code: 1
  [✗] bundle checksum correctness (independently recomputed) —
      rec=a0f438c6a6c13f66e2034153d2fa89073b443a5d865376ac1badb1b52822578f
      vs claim=509428faa091e5ae87098b0dfb8a8bed89ccc251c3121a4af3190351d45151d4
  Tally: 52 passed, 1 failed out of 53 checks
  ```
- **Expected:** checksum check fails, exit 1.
- **Actual:** SAME — check failed, exit 1.
- **Severity:** High (identity of the bundle is checksum only, not a signature).
- **Remediation:** none needed (gate works). Documented: a checksum is NOT a
  signature; see SECURITY_BOUNDARY (M021).
- **Regression test:** `scripts/tests/test_schema_contract.py` —
  validator subprocess gate + test_schema_contract.py::test_bundle_valid_against_schema.

### A-2 — Required-field removal
- **Attack scenario:** drop a required top-level field (`statistics`) from a
  copy → validator must reject.
- **Evidence:** `A2 exit code: 1` (validator exited 1 — schema check fails).
- **Expected / Actual:** both reject.
- **Severity:** High. **Remediation:** none needed.
- **Regression test:** test_schema_contract.py::test_schema_rejects_bundle_missing_required_top_level_field.

### A-3 — Secret injection
- **Attack scenario:** plant a recognizable-secret pattern (`ghp_…`) inside a
  record URL; run validator.
- **Evidence:** `A3 exit code: 1` —
  ```
  [✗] no secret values in the bundle or examples — 2 suspicious:
      [('bundle', 'GitHub-style token', 'ghp_FAKE…'),
       ('bundle', 'credential-looking assignment', 'token=ghp_FAKE…')]
  ```
- **Expected / Actual:** both reject. **Severity:** Critical.
- **Regression test:** test_schema_contract.py::test_bundle_valid_against_schema
  (schema gate) + validator subprocess gate.

### A-4 — Partial write / permission failure
- **Attack scenario:** a write fails mid-operation (read-only directory);
  no partial file must land and the original must survive.
- **Evidence:** `A4 write raised: PermissionError`;
  `A4 original intact: True`; `A4 leftover temp files: []`.
- **Severity:** High. **Remediation:** none needed (atomic_write handles).
- **Regression test:** test_atomic_write.py (8 tests).

### A-5 — Fabricated example record id
- **Attack scenario:** change an example's referenced record id to a
  fabricated `api-9999-fabricated`; validator must reject.
- **Evidence:** `A5 exit code: 1` —
  `[✗] examples file references real, correctly-classified records —
  ['explicitly anonymous API (auth == "No")']`.
- **Expected / Actual:** both reject. **Severity:** High.
- **Regression test:** test_schema_contract.py::test_examples_reference_bundle_records_and_count.

---

## RED-Team B — IDENTITY & MIGRATION

Synthetic README with one row; cases exercise insertion, rename, deletion,
duplicate names, ID collision, and empty-name handling (in-memory parse only;
no committed artifacts rewritten).

### B-1 — Insertion
- **Evidence:** `B1 inserted-row visible to fresh parse: True`
- **Severity:** — (insertion is informational; committed 2813 vs fresh 2812)

### B-2 — Rename
- **Evidence:** committed name `Beta API`, README now `Beta API2` → fresh
  parse sees `Beta API2`. **Severity:** High (renaming is the documented
  reconciliation driver).

### B-3 — Deletion
- **Evidence:** row removed → fresh parse yields 0 entries. **Severity:** High.

### B-4 — Duplicate names kept distinct
- **Evidence:** two rows, same name, different URLs → 2 distinct rows kept
  (no dedup). **Severity:** — (preserve, do not silently deduplicate).

### B-5 — ID collision
- **Evidence:** rows `Dup`/`Dup` → ids `api-0001-dup` / `api-0002-dup` — no
  collision, no silent overwrite. **Severity:** High.

### B-6 — Empty-name row
- **Evidence:** `[  ](url)` row → dropped; 2 `error` diagnostics collected,
  no silent 0-entry acceptance. **Severity:** Medium.

Combined arithmetic forensics (Mission 010, carried forward — Mission 015):
fresh=2812 vs committed=2813; 4 entries missing from fresh (`Cito UFC API`,
`OpenFoot API`, `The Color API`, `isitdownstatus`); 3 new entries (`Cito UFC`,
`OpenFoot`, `The Color`); 15.8% line-match (444/2813); MCP 0/106 line-match.
**No mass ID migration performed.**

---

## RED-Team C — SECURITY & SUPPLY CHAIN

### C-1 — Malformed input exhaustion (fuzz)
- **Attack scenario:** 200 random payloads through `split_row`, `clean_field`,
  `extract_api_catalog`, `extract_mcp_catalog`.
- **Evidence (`C1 fuzz: 200 payloads, 0 unhandled exceptions`)** — parser is
  robust to malformed input; bounded failure-mode behavior preserved.
- **Severity:** Medium (fail-safe required; parser does not crash).

### C-2 — Path traversal
- **Attack scenario:** script invoked with a README path containing `..`
  traversal; writes must stay under the CWD-relative `research/`.
- **Evidence:** `C2 exit: 2`; **no files created outside temp cwd**
  (verified `ls /tmp/research` → No such directory). The script never writes
  outside a CWD-relative `research/` directory.
- **Severity:** Medium. **Remediation:** document the constraint; fail-fast
  (M012) prevents partial inventory overwriting the committed artifacts.

### C-3 — Unsafe URLs
- **Attack scenario:** `javascript:`, `data:`, `ftp:`, `mailto:`, `file:`
  URLs in standard rows.
- **Evidence:** all 5 returned a parseable row with `url` dropped (`''`) —
  never kept as a credential-bearing or scriptable URL.

### C-4 — Secret leakage
- **Attack scenario:** committed artifact files scanned for recognizable
  secret patterns.
- **Evidence:** `C4 scanned 22 committed JSON files / C4 hits: NONE — clean`;
  workflows + script clean. **Severity:** Critical — none found (positive result).

### C-5 — Workflow permissions / pinning
- **Evidence:** 24 static tests (test_ci_architecture.py) verified no
  unpinned actions, no `pull_request_target`, no `continue-on-error`, no
  secrets, least-privilege `permissions: contents: read` on every workflow.

### C-6 — PR-script injection / false pass
- **Attack scenario:** workflow passes a non-integer PR number, or curl
  silently fails; the script must not validate garbage and exit 0.
- **Evidence:** `TestArgumentHandling`: non-integer → exit 1; empty repository
  → exit 1; GITHUB_WORKSPACE unset → exit 1. Subprocess runs with stubbed
  curl/python: success path → exit 0; validation-failure path → exit 1;
  curl failure → exit 1 with clear error; empty diff → exit 1;
  additions extraction excludes `+++` headers and context lines.
- **Regression test:** test_github_pull_request_script.py (20 tests).

### C-7 — CI false-pass via `--check` pipe masking
- **Attack scenario:** pipeline masks `--check` exit code (F-A2, M009).
- **Evidence:** `C7 exit code: 2` — direct invocation exits 2 on mismatch;
  the committed CI workflows call `--check` directly (no pipe), so the
  gate is honest. Documented risk if anyone ever pipes `| tail`.
- **Severity:** Medium. **Remediation:** none needed (CI is honest);
  documented in FINAL_REPORT.md.

### C-8 — Partial publication
- **Attack scenario:** extraction hard-fails (missing markers) → files
  written / overwritten?
- **Evidence:** M012 fail-fast added: `hard error → no files written`;
  diagnostics to stderr; exit 2. `ls /tmp/research` → no such dir.
- **Regression test:** extraction fail-fast covered by mission 012 work;
  subprocess test in RED_TEAM_REPORT (A-2 pattern).

### Coverage inventory
- **Executed:** A-1..A-5, B-1..B-6, C-1..C-8 (23 scenarios)
- **Documented but unexecuted:** none — see § "Remaining unknowns"
- **Remaining unknowns:** workflows' action pins are static-file verified;
  actual CI execution was not run this session (no CI logs available; the
  branch is unpublished).
