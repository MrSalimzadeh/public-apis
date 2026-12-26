# MISSION 013 — VERSIONED DATA CONTRACT

**Policy:** the catalog remains independently useful without BQP. Every field
documented below is structural, never live-verified.

## 1. Catalog schema version

- `schema_version: "1.0"` — api-inventory.json / mcp-inventory.json / verification-status.json
- `bundle_version: "2.0.0"` / `catalog_version: "1.0.0"` — runtime-bundle.json
  (the bundle is the versioned distribution artifact; inventories are the staged
  source of truth). `bundle_version` is consumer-visible; `catalog_version`
  reflects the content-versioning of the records.
- Version compatibility policy: consumer's known-major ≤ bundle's known-major is
  accepted; anything else must hard-reject. Major/minor is semver-ish
  (`MAJOR.MINOR.PATCH`).

## 2. API record schema (structural; never live-verified)

Required fields:

| Field | Type | Nullable | Notes |
|---|---|---|---|
| catalog_id | string | no | unique within `apis[]`; format `api-NNNN-slug` |
| provider_id | string|null | yes | no provider metadata exists today — null |
| provider_name | string|null | yes | null |
| name | string | no | non-empty |
| description | string|null | yes | never fabricated; may be empty |
| category_id | string|null | yes | `cat-slug` |
| docs_url | string|null | yes | URL as listed; may be null |
| api_url | string|null | yes | NEVER auto-derived from docs_url (execution ≠ documentation) |
| homepage_url | string|null | yes | null unless source-listed |
| auth_class | string enum | no | `required` / `explicitly_anonymous` / `unknown` |
| auth_mechanism | string|null | yes | `No` / `apiKey` / `OAuth` / `X-Mashape-Key` / `User-Agent` |
| auth_template | string|null | yes | NEVER fabricated; always null today |
| execution_readiness | string enum | no | catalog_only / anonymous_executable / api_key_executable / oauth_executable / unknown_hold |
| endpoint_spec_availability | string enum | no | none / link_only / verified_definition |
| endpoint_definition | object|null | yes | null — no endpoint definitions exist today (no fabricated specs) |
| rate_limit | string|null | yes | null |
| license | string|null | yes | null |
| pricing_note | string|null | yes | null |
| source_url | string | no | upstream URL as recorded |
| supports_https | bool|null | yes | null when unverified |
| cors_note | string|null | yes | null |
| provenance | object | no | source_id must equal catalog_id |
| verification_status | string | no | `source-listed-unverified` today |
| verified_at | datetime|null | yes | always null today — no record is live-verified |
| confidence | string|null | yes | `high` today |
| deprecated | bool|null | yes | null today |
| tags | string[] | no | [] today |

Nullable policy: null means "not documented / not verified", NEVER fabricated.
Integer/boolean/compact fields: no additional types allowed.

## 3. MCP record schema — structurally distinct, NEVER conflated with API

Fields: catalog_id / provider_id / name / description / category_id /
source_url / homepage_url / mcp_compatible / claimed_transports /
verified_transports / install_metadata / auth_class / auth_mechanism /
auth_template / tools_known / verification_status / verified_at / confidence /
deprecated / tags / provenance.

MCP invariants:
- `mcp_compatible: true` is a source-listed claim (the MCP section header),
  not a functional claim.
- `claimed_transports` is a documented-transport LIST (stdio /
  streamable_http / sse_legacy / http_rest / unknown). No transport is
  verified; `verified_transports` is always [].
- `tools_known` is always [] — no MCP tools are invented.
- `claimed_transports ≈ 'stdio'` only as a source claim; never promoted to
  `verified_transports`.
- MCP records must NOT appear in API records and vice versa; separate arrays;
  separate schemas; never "normalize" MCP as REST.

## 4. Runtime bundle contract

Top-level required: bundle_version / catalog_version / generated_at /
bundle_checksum_sha256 / entry_count / source / categories / apis /
mcp_servers / statistics.

- `bundle_checksum_sha256`: SHA-256 over canonical JSON of the bundle
  EXCLUDING `generated_at`, `source.ref`, and `bundle_checksum_sha256`.
  A checksum is not a signature, not proof of authenticity, not proof of
  currency.
- `source.commit`: the data-snapshot commit sha (git-resolved, full history).
- `source.ref`: mutable branch name at generation time — excluded from
  canonical payload (mutable), stored for diagnostics only.
- `source.snapshot_date`: inventory `generated_at[:10]`.
- `source.artifacts`: SHA-256 of the two committed inventories the bundle
  was built from.
- `entry_count`: len(apis)+len(mcp_servers) — reconciled against statistics.

## 5. Provenance contract

- `provenance.source_id` == `catalog_id` — never a substitute.
- `provenance.source_line` is the original README line (not a slice-relative index).
- `provenance.source_section` / `section_kind` — the source section name and
  its kind (standard / apilayer / mcp).
- `provenance.raw` — the raw cells at extraction time (never fabricated).

## 6. Identity contract

- `catalog_id` is the stable identity for the consumer.
- Positional ID ids are NOT stable across reordering; see
  IDENTITY_STRATEGY.md (recommendation: S6 mapping + S7 fallback; no
  migration executed).
- Duplicate names are kept distinct; duplicate urls are not deduplicated;
  empty names are never emitted.

## 7. Validation contract

- Schema: Draft 2020-12, real jsonschema; required-field enforcement;
  additional constraints documented in schema.
- Checks (53/53): schema validity, ID uniqueness, category references,
  statistics parity, URL validity, enum consistency, null-never-anonymous,
  no executable readiness without verified endpoints, no fabricated field
  data, no secrets, examples resolve — see validate_runtime_bundle.py.
- A consumer must reject on: schema-version mismatch, checksum mismatch
  (when expected_checksum is provided), required-field absence, duplicate
  catalog_id, API/MCP shape violation.

## 8. Compatibility policy

- Forward-compat: unknown optional fields/enum values → tolerated warning.
- Backward-compat: same-major consumers reject only on required-field
  absence or checksum/schema mismatch.
- Enum expansion tolerated; enum removal (record drops) is the only hard
  change.
- Schema major bump (e.g., 3.x) requires explicit deprecation windows; the
  consumer's KNOWN_MAJOR_VERSIONS must cover the emitted major.

## 9. Deprecation policy

- `deprecated: true` marks a record for removal; the consumer MUST display
  it as deprecated; record remains valid and readable.
- Deprecation requires owner approval in the release pipeline (no silent
  removal).
- NOT deprecated: records will not be silently dropped; records remain
  readable.

## 10. Unknown-field policy

- Unknown top-level fields and record fields: WARN, never reject.
- Unknown enum values: tolerated as warnings (forward-compat).
- Unknown top-level REQUIRES schema to be re-verified (strict mode).

## 11. Nullability policy

- NULL means "not verified / not documented" — NEVER fabricate a value.
- Unique enum values (auth_class, execution_readiness) — never null.
- Provenance object — never null.
- Optional fields (name/description/etc.) — null only when documented null,
  empty-string only when source-landed empty.

## 12. Error taxonomy

- `schema-mismatch` — consumer-side validation error (hard).
- `checksum-mismatch` — hard (when expected_checksum is provided).
- `missing-required-field` — hard.
- `duplicate-catalog-id` — hard.
- `enum-expanded` — forward-compat warning.
- `unknown-field` — forward-compat warning.
- `inconsistent-provenance` — hard (provenance.source_id must equal catalog_id).
- `inconsistent-statistics` — hard (entry_count/statistics mismatch).
- `executable-readiness-without-endpoint` — hard.
- `partial-extraction` — hard at generation time (fail-fast, no partial publication).
- `stale-artifact` — hard at CI-time freshness gate (exit 3).

## 13. API/MCP separation

- `apis[]` and `mcp_servers[]` are distinct arrays with distinct
  schemas; never normalize MCP to REST; never claim MCP has an
  executable surface (no endpoint definitions).

## 14. Version policy for this contract

- Catalog 1.0 (source inventories, schema-version 1.0).
- Bundle 2.0.0.
- Compatibility with prior consumers: bundle 2.0.0 consumer adapters must
  tolerate bundle 1.0.0 major-1 bundles (KNOWN_MAJOR_VERSIONS = {1, 2}).
