# MISSION 021 — BQP FUTURE INTEGRATION CONTRACT (producer-side)

**Scope:** producer-side handoff contract. NO BQP-side integration, no
deployment, no live transport, no credentials, no provider config — this is
DISCOVERY-ONLY. Agent 3 owns the BQP-side consumer.

## Consumer-visible contract

This section is the producer-side boundary the future BQP consumer reads.
It is versioned, provenance-bearing, and never fabricated as live-verified.

### Versions

- `bundle_version: "2.0.0"` — consumer-facing major contract version.
- `catalog_version: "1.0.0"` — content versioning of cataloged records.
- `schema_version: "1.0"` — inventory-stage schema.
- The consumer must accept bundles with known-major ≤ its own known-major.
  Unknown majors hard-reject.

### Bundle surfaces the consumer may read

| Surface | Consumer path | Notes |
|---|---|---|
| `apis[]` | primary inventory (2813 committed) | records never conflated with MCP |
| `mcp_servers[]` | primary MCP inventory (106 committed) | structurally distinct |
| `categories[]` | category metadata (51) | id-keyed |
| `provenance.source_id == catalog_id` | mandatory | schema-enforced |
| `bundle_checksum_sha256` | integrity/provenance (not signature) | consumer MUST verify |
| `generated_at` | run timestamp | checksum-excluded |
| `source.ref` | mutable branch name | checksum-excluded |

### Counts the consumer may count on

| Count | Value | Source |
|---|---|---|
| `apis` | 2813 | committed bundle |
| `mcp_servers` | 106 | committed bundle |
| `categories` | 51 | committed bundle |
| duplicate name groups | 27 | M013/M015 |
| duplicate URL groups | 8 | M015 |

### Execution-readiness states

- `catalog_only`, `anonymous_executable`, `api_key_executable`,
  `oauth_executable`, `unknown_hold` — never treated as live-verified.
- Execution-ready states (executable_*) REQUIRE `endpoint_definition` —
  enforced by validator (hard reject otherwise).

### Identity model

- `catalog_id`: `api-NNNN-<slug>` / `mcp-NNNN-<slug>` — never cross namespaces.
- Positional IDs (1-based) are produced deterministically from source order.
- Existing IDs are NEVER silently renamed. The migration strategy is
  documented in `research/mission-013-data-contract/IDENTITY_STRATEGY.md`.

### Provenance

- Every record carries `provenance.source_id == catalog_id` and
  `provenance.source_line` / `provenance.source_section`.
- No executable-endpoint claims in provenance; no fabricated URLs.
- No live-verified status beyond `source-listed-unverified`.

### Forbidden claims — never asserted by this repo

- never: "every API is callable"
- never: "every record verified live"
- never: "checked against production"
- never: "checksum = authenticity/freshness"
- never: "test = production-validated"

### Compatibility

- Forward-compatible additive fields: tolerance warning (M013).
- Backward-compatible removals: hard reject (M013).
- `--check` mode verifies checksum; never writes.

### Owner decisions required

- BQP consumer posture: what does the product owner expect Agent 3 to do?
- Bundle publication approval (owner sign-off required).
- Consumption frequency: on-demand vs CI-gated vs on-push.
