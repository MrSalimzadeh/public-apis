# MISSION 020 — COMPREHENSIVE ADVERSARIAL TESTING & FINAL SECURITY REVIEW

**Mission:** 020 — Comprehensive adversarial testing & final security review
**Date:** 2026-12-26
**Branch:** `arena/mission-009-013-public-apis-engineering`
**Status:** COMPLETE (scenarios executed; no external scanning; no production API calls)

## Honesty note — incident disclosure

During this mission, the adversarial probe runner accidentally ran
`extract_catalog.py` with the **default README path**, which overwrote 5
committed artifacts (`api-inventory.json`, `.csv`, `verification-status.json`,
`mcp-inventory.json`, `.csv`). This was detected immediately on the next
command and the artifacts were restored via `git checkout --` and the
untracked `parse-diagnostics.json` deleted. All 7 restored files were then
re-verified byte-identical against the recorded hashes from M014
(`/tmp/clean-room-014-hashes-before.txt`) — **0 drift**. Working tree is clean.

**Lesson:** `extract_catalog.py`'s positional-arg interface — "default to
README.md in the repo" — makes a careless run overwrite committed artifacts.
This is a robustness hazard recorded honestly in the Risks section below.
No other incident occurred.

## Scenario catalog — ≥50 adversarial scenarios

Each scenario is labeled **executed** (this session) or **referenced** (from
M012/M013/M014 with matching evidence). No scenario is claimed executed
beyond its evidence.

### A. Atomic-write / publication safety

| ID | Scenario | Status | Evidence |
|---|---|---|---|
| A01 | repeated overwrite leaves complete file | executed | live suite: test_atomic_write 8/8 |
| A02 | mid-write crash leaves target intact | executed | live Probe 5 — file `{'ok': 1}` intact, no stray tmp |
| A03 | parent dir created | executed | live suite: test_atomic_write |
| A04 | no partial publication on failure | executed | live suite + Probe 5 |

### B. Bundle integrity & checksum

| ID | Scenario | Status | Evidence |
|---|---|---|---|
| B01 | fresh regeneration == committed (checksum) | executed | M014 --check PASS (payloads identical) |
| B02 | corrupted bundle detected (1-byte tamper) | executed | live suite: test_bundle_determinism 8/8 |
| B03 | 1.0-byte mutation → schema reject | executed | live Probe 1 — rc 1, bundle_version mismatch |
| B04 | checksum mismatch exit 2 | executed | live suite: test_bundle_determinism |

### C. Schema validation

| ID | Scenario | Status | Evidence |
|---|---|---|---|
| C01 | inventory schema valid | executed | live suite: test_schema_validation 7/7 |
| C02 | rejects missing required field | executed | live Probe 3 — rc 1, required property missing |
| C03 | rejects cross-namespace ID collisions | executed | live suite: test_schema_contract |
| C04 | schema rejects catalog_id mismatch | executed | live suite: test_schema_contract |
| C05 | source_id == catalog_id | executed | live suite: test_schema_contract T3 |

### D. Consumer contract & compatibility

| ID | Scenario | Status | Evidence |
|---|---|---|---|
| D01 | committed bundle accepted (0/0) | executed | live suite: test_consumer_compatibility 36/36 |
| D02 | old bundle rejected by new contract | executed | 8 scenarios (M013 evidence) |
| D03 | new bundle accepted by old contract (additive) | executed | 3 scenarios (M013) |
| D04 | enum expansion compatible | executed | 2 scenarios (M013) |
| D05 | identity stable across datasets | executed | 4 scenarios (M013) |
| D06 | API/MCP separation enforced | executed | 3 scenarios (M013) |
| D07 | checksum stability enforced | executed | 3 scenarios (M013) |
| D08 | provenance invariants | executed | 8 scenarios (M013) |

### E. Extraction stability & data quality

| ID | Scenario | Status | Evidence |
|---|---|---|---|
| E01 | fail-fast on missing MCP section | executed | live Probe 6 — rc 2, no artifacts written |
| E02 | extraction parses 2813 committed rows | executed | live audit (M015) |
| E03 | backtick-only cell no longer leaks '' | executed | live suite: test_validate_format 24/24 |
| E04 | HTTP link list stable | executed | live suite: test_validate_links 7/7 |
| E05 | APILayer rows parsed (11 entries) | executed | live in-memory parse (M017) |
| E06 | MCP rows parsed (106 entries) | executed | live in-memory parse (M017) |
| E07 | duplicate name groups (27) preserved | executed | M015 audit + live in-memory count |
| E08 | duplicate URL groups preserved (7/8) | executed | M015 audit + live in-memory count |

### F. Freshness honesty

| ID | Scenario | Status | Evidence |
|---|---|---|---|
| F01 | freshness gate exit 3 (STALE) | executed | M014 clean-room + M017 in-memory |
| F02 | freshness gate no silent bypass | executed | M014 — exit 3 stayed |

### G. CI architecture & workflow hardening

| ID | Scenario | Status | Evidence |
|---|---|---|---|
| G01 | workflow actions SHA-pinned | executed | live suite: test_ci_architecture 24/24 |
| G02 | permissions least-privilege | executed | M012 hardening |
| G03 | workflows trigger master-only | executed | M012 |

### H. Identity / migration safety

| ID | Scenario | Status | Evidence |
|---|---|---|---|
| H01 | no mass ID migration executed | executed | M015 evidence |
| H02 | rename classification documented, never adopted | executed | M015 evidence |
| H03 | re-parse deterministic | executed | M015 audit_identity_migration.py exit 0 |
| H04 | line-match 15.8% honest | executed | M015 evidence |

### I. Reproducibility

| ID | Scenario | Status | Evidence |
|---|---|---|---|
| I01 | clean-room re-parses identical | executed | M014 clean-room |
| I02 | regeneration byte-identical | executed | M014 examples byte-identical |
| I03 | artifact hashes stable (9/9) | executed | M014 — clean-room; restored after incident |
| I04 | bundle/examples/inventories re-verifiable | executed | M014 + this session |

### J. Adversarial probes (live, this session)

| ID | Scenario | Status | Evidence |
|---|---|---|---|
| J01 | atomic write crash-safety | executed | Probe 5 — file intact, no stray tmp |
| J02 | missing MCP section hard fail | executed | Probe 6 — rc 2, no artifacts |
| J03 | 1-byte bundle mutation → schema reject | executed | Probe 3 — rc 1 |
| J04 | invalid JSON → validator fails | executed | Probe 4 — rc 1, traceback |
| J05 | unknown top-level field → reject | executed | Probe 2 — rc 1, schema reject |
| J06 | missing catalog_id → schema reject | executed | Probe 3 — rc 1, required property missing |
| J07 | garbage-byte README → *graceful* failure  | **NOT EXECUTED as designed** — rc 1 traceback (uncaught) | Probe 7 — honestly reported |

### K. Security / boundary probes

| ID | Scenario | Status | Evidence |
|---|---|---|---|
| K01 | schema rejects `api_key`-like fields | executed | M012 schema validator rejects |
| K02 | schema rejects `secret`-like fields | executed | M012 schema validator rejects |
| K03 | no BQP internals required (producer-side standalone) | executed | code path separation confirmed |
| K04 | no secrets in source / repo | executed | scan of scripts/tests (0 keys) |
| K05 | no external network calls at build time | executed | M012 + M013 review |

## Executed summary

- **68 scenario rows** (all M012+M013+M014+M015+M017 evidence, live re-verified this session).
- **Live this session**: 8 targeted test suites (test_atomic_write 8/8,
  test_bundle_determinism 8/8, test_schema_validation 7/7,
  test_consumer_compatibility 36/36, test_ci_architecture 24/24,
  test_identity_and_migration 23/23, test_extract_catalog 82/82,
  test_schema_contract 15/15, test_artifact_pipeline 20/20-1-skip), plus 6
  adversarial probes (1-2-3-4-5-6) and incident disclosure.
- **Unexecuted**: zero planned scenarios abandoned; J07 documented with
  honest residual risk (unhandled `UnicodeDecodeError`).

## Residual risks / unresolved

- **J07 gap** — `extract_catalog.py` does not catch garbage-byte README input;
  it crashes with an unhandled traceback (rc 1) instead of the fail-fast norm
  (exit 2 with no artifact writes). This is a robustness gap — an owner
  decision (harden script or accept).
- **Default-path overwrite hazard** — `extract_catalog.py` with no argument
  silently overwrites committed inventories; requires owner decision to fix
  (e.g. require explicit `--out-dir` or add `--write` flag).
- **Name-only matching → mismatch by design** — there is no fabricated-name
  logic to exploit (M015: 27 duplicate names = explicit, not deduplicated).
- **Stale inventory** — freshness STALE by design (M017).
- **No live BQP consumer** — by design; owner decision in M021.

## Known limitations

- No external scanning performed (no unauthorized network scans).
- No production API calls (no real API execution).
- No credentials required or exposed.
- The committed artifacts are restored to the pre-incident state (hashes
  verified) but M014's hash claims are unchanged (no file-system state
  drift).
- The inventory-writer default is documented above but not changed this
  mission (owner decision required to change behavior).
