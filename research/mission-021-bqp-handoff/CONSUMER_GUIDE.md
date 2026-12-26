# MISSION 021 — CONSUMER GUIDE (producer-side)

**For:** the future BQP consumer (Agent 3). This is NOT a BQP-side
implementation — it is the producer-side boundary documentation.

## What the consumer gets

- A versioned runtime bundle (`research/arena-integration/public-apis-runtime-bundle.json`)
  with 2813 API records, 106 MCP records, 51 categories.
- An examples file (`runtime-bundle-examples.json`) — byte-stable with the bundle.
- A verification summary (`bundle-summary-counts.json` — bundle_summary is
  read in the consumer).
- Schema (`research/arena-integration/public-apis-runtime-bundle.schema.json`).

## What the consumer must NOT assume

- That every record is live-verified, tested, or executable.
- That `api_url` or `endpoint_definition` is populated (currently null —
  by design; the catalog is a link index, not a routing layer).
- That the bundle is byte-stable across regeneration (checksums exclude
  `generated_at` and the mutable `source.ref`).
- That a SHA-256 checksum is a signature or authenticity proof.
- That stale semiconductor records (15.8% line-match) are correct —
  they are honestly flagged as STALE.

## No live execution

- The producer-side repository performs no live HTTP execution of any
  listed API. Execution of cataloged APIs is out of scope here.
- Even CI does not perform live API calls (M012 evidence).

## Recommended consumer pattern

- Verify the bundle by `generate_runtime_bundle.py --check` (reproducibility)
  or by direct checksum comparison.
- Validate with `validate_runtime_bundle.py` (53 checks).
- Read `apis[]` for standard API records, `mcp_servers[]` for MCP records.
- Do NOT conflate them — they have different shapes, both of which are
  enforced by the validator and tests.
- Do NOT assume stability beyond the 2.0.0 major — unknown majors hard-reject.

## Open owner questions for the future consumer

- BQP-side consumers may need to subscribe to a future regeneration cycle —
  owner decision pending.
- Bundle publication is NOT authorized here — owner sign-off required.
