# MISSION 021 — BQP COMPATIBILITY MATRIX (producer-side)

For the future BQP consumer. Every row is executable evidence
(M013/M017).

## Consumer contracts — old ↔ new

| Scenario | Old consumer reads | New consumer reads | Decision |
|---|---|---|---|
| Committed bundle (2.0.0) | accepted | accepted | pass |
| Old field removal | tolerated | tolerated | warning |
| New required field added | hard-reject | warning | hard-reject |
| enum expansion | tolerated | tolerated | warning |
| catalog_id collision | hard-reject | hard-reject | hard-reject |
| duplicate catalog_id | hard-reject | hard-reject | hard-reject |
| API/MCP namespace collision | hard-reject | hard-reject | hard-reject |
| executable_state without endpoint_definition | hard-reject | hard-reject | hard-reject |
| entry_count mismatch | hard-reject | hard-reject | hard-reject |
| checksum mismatch | hard-reject | hard-reject | hard-reject |

## Migration safety (no migration executed)

| Scenario | Decision | Evidence |
|---|---|---|
| Existing IDs (2813) preserved | yes — no ID migration | M015 evidence |
| Same name + URL, ID shifted | remapped (positional) | M015 |
| Same name + URL, ID kept | unchanged | M015 |
| Deleted record | 4 recorded for owner review | M015 |
| 3 rename pairs (human-classified) | 3 documented for owner | M015 |
| New record | 3 new documented | M015 |
| Line-match 15.8% | honestly recorded; freshness STALE | M015/M017 |

## Freshness honesty

| Scenario | Decision |
|---|---|
| STALE bundle (current) | accepted; flagged honestly |
| Freshness gate exit 3 | not bypassed |
| No regeneration without owner decision | enforced |

## Provenance fidelity

| Scenario | Decision |
|---|---|
| source_id == catalog_id | schema-enforced |
| generated_at tracked | recorded; checksum-excluded |
| source.ref mutable | excluded from checksum |
| checksum stability | 509428fa… (M014) |

## Owner decision gates

- Bundle regeneration (owner required).
- Release/publish (owner required).
- BQP-side consumer integration (Agent 3 + owner required).
