# MISSION 013 — VERSIONED DATA CONTRACT & CONSUMER COMPATIBILITY

**Mission:** 013 — Data contract & consumer compatibility
**Agent:** Agent 2 — Public APIs Engineering
**Date:** 2026-12-26
**Branch:** `arena/mission-009-013-public-apis-engineering`
**Status:** COMPLETE (engineering package produced; no ID migration executed)

## Deliverables

- `DATA_CONTRACT.md` — 14-section contract (schema version, API record, MCP
  record, runtime bundle, provenance, identity, validation, compat policy,
  deprecation policy, unknown-field policy, nullability policy, error
  taxonomy, API/MCP separation, version policy).
- `IDENTITY_STRATEGY.md` — ≥7 identity strategies compared against 10
  criteria with qualitative scoring + proven measured observations;
  recommendation S6 (permanent mapping + S7 fallback); migration proposal
  (NOT executed).
- `COMPATIBILITY_MATRIX.md` — 36 rows, every scenario **executed** on a real
  adapter (`consumer_contract.validate_bundle`).
- `FINAL_REPORT.md` (this file).

## Consumer contract (implemented, in research/scripts/consumer_contract.py)

Read-only adapter with strict/loose modes. Validates:

- Schema version (known-major): unknown majors hard-reject.
- Checksum gate (when expected_checksum provided).
- Required fields (top-level, per record kind).
- Required-type sanity (mcp_compatible boolean).
- Enum tolerance: unknown values warn, never fail (forward-compat).
- ID collision / namespace collision: hard error.
- Entry-count reconciliation: hard error.
- Executable-readiness without endpoint definition: hard error.
- API/MCP structural distinctness helper.
- Provenance is required (source_id must equal catalog_id) — incomplete
  provenance tolerated as warning when present.

**Executed validation result (committed bundle, 2026-12-26):**

```
$ research/scripts/consumer_contract.py research/arena-integration/public-apis-runtime-bundle.json --expected-checksum 509428fa...

{
  "errors": [],
  "warnings": [],
  "summary": {"apis": 2813, "mcp_servers": 106, "errors": 0, "warnings": 0, "schema_version": "2.0.0"}
}
```

## Compatibility scenarios executed

36/36 pass (see COMPATIBILITY_MATRIX.md). Distribution:

- Old consumer → new catalog: 8 scenarios
- New consumer → old catalog: 3 scenarios
- Required-field removal: 3 scenarios
- Enum expansion / removal: 2 scenarios
- API/MCP separation: 2 scenarios
- Identity changes + duplicates: 4 scenarios
- Checksum/schema mismatch: 3 scenarios
- Provenance + invalid data: 7 scenarios
- Executable-readiness + non-boolean: 2 scenarios

## Identity recommendation (no migration executed)

→ S6 permanent identity mapping + S7 positional fallback (S7 for new
records). Positional IDs remain in place. Full detail in IDENTITY_STRATEGY.md.

## Safety properties (re-verified)

- **No mass ID migration performed** — positional IDs preserved.
- **No committed artifacts rewritten** — no regeneration.
- **No invented metadata** — contract explicitly forbids fabricating
  endpoint definitions, auth templates, provider metadata, tools_known.
- **No MCP/REST conflation** — MCP records structurally distinct; MCP is not
  REST.
- **No live verification claims** — every record carries `source-listed-unverified`;
  verified_at always null.
- **Consumer-risk gate stays UNKNOWN** — no owner acceptance is claimed;
  see MISSION 016.

## Known limitations

- Adapter mutation coverage: untested (covered by 36 scenario tests).
- Consumer-side full CI integration: not done (M021).
- ID mapping file S6: proposed, not landed (owner decision required).
- Compatibility claims are contract-level; no external consumer was probed.

## Branch state

- 1 new commit: `bb5af1c6` → HEAD `...` (see final GIT publication)
- Full suite: 411 tests green (375 + 36 compat)
