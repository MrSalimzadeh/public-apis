# MISSION 013 — IDENTITY STRATEGY COMPARISON

**Policy:** the committed positional IDs (`api-0001-slug`, `mcp-0001-slug`) are
preserved. No migration is authorized without owner approval. This document is
the strategy comparison + migration proposal, NOT a migration execution.

## Strategies compared

| Strategy | How it assigns identity |
|---|---|
| S1. Positional IDs (current) | `api-NNNN-slug` where NNNN = document order position at generation time |
| S2. URL-derived IDs | slugified docs URL (`api-<hash/slug-of-url>`) |
| S3. Normalized-name IDs | slug of normalized name, `api-slug-n` |
| S4. Content hashes | SHA-256 of name+url+category (`api-<sha8>`) |
| S5. Opaque registry IDs | centrally assigned opaque id (`api-0001`) decoupled from attributes |
| S6. Permanent identity mapping | a recorded `identity_map` file pinning old id → new id across runs |
| S7. Hybrid (positional + stable slug) | `api-<slug>` (name-stable) with a documented run-order supplement for duplicates |

## Scoring (1 = poor, 5 = excellent) — qualitative, documented basis

| Criterion | S1 Positional | S2 URL-derived | S3 Name-derived | S4 Content-hash | S5 Opaque registry | S6 Mapping | S7 Hybrid |
|---|---|---|---|---|---|---|---|
| Robust to reordering | 1 | 4 | 4 | 5 | 5 | 5 | 4 |
| Robust to insertion | 2 | 4 | 4 | 5 | 5 | 5 | 4 |
| Robust to deletion | 2 | 4 | 4 | 5 | 5 | 5 | 4 |
| Robust to rename | 2 | 4 | 1 | 1 | 5 | 5 | 1 |
| Robust to URL change | 3 | 2 | 4 | 2 | 5 | 5 | 4 |
| Duplicate handling | 3 | 2 | 1 | 1 | 5 | 5 | 2 |
| Collision risk (low=good) | 3 | 3 | 1 (many dup names) | 4 | 5 | 5 | 3 |
| Backward compatibility | 5 | 2 | 2 | 2 | 4 | 4 | 3 |
| Maintenance burden (low=good) | 5 | 3 | 3 | 3 | 2 | 2 | 4 |
| Deterministic regeneration | 2 (order-dependent) | 5 | 4 | 5 | 5 | 4 | 4 |

Basis: deterministic regeneration requires regeneration from the source README
without reading any ID file; mapping strategies require an external ID-keeping
file which introduces its own provenance/integrity obligation.

## Proven observations from this program (measured, not estimated)

- **Current positional IDs are order-dependent**: `api-0001-ipstack` means
  "first APILayer entry" — insertion/deletion above it changes every id.
  Measured: 444/2813 committed entries match fresh line references (15.8%).
- **Normalized-name collisions**: 27 duplicate-name groups exist in the
  committed inventory (measured from api-inventory.json) — S3 collapses on
  these (the same service appearing in two categories would mint identical
  IDs → collision).
- **Duplicate URLs**: 14 duplicate-URL groups exist (measured Mission 008/010).
- **Reordering risk**: ~15.8% stale line references mean any re-parse will
  renumber most positional IDs — positional regeneration is the wrong move.

## Recommendation (NOT a migration — proposal only, owner decision required)

**S6 — Permanent identity mapping (with S7 positional fallback for new
records).**

Rationale:
- S6 preserves every existing ID through reordering/insertion/deletion via an
  explicit, human-auditable mapping file (`identity-map.json`).
- New records get S7-style positional + slug ids (the existing behavior — no
  breaking change to future entries).
- S6 requires the owner to approve (i) an owner-approved mapping file,
  (ii) a documented ID-migration plan, (iii) rollback via a new revert commit.
- Backward compatibility: old consumers' positional ids remain valid through
  the explicit mapping; old consumers reading the catalog see their ids are
  unchanged in their mapping.

**Explicitly rejected:**
- S4 (content hashes): renaming/URL-changing drops the record identity entirely —
  the worst possible outcome for a public catalog with consumer relationships.
- S2 (URL-derived): any URL change (rebrand, move, vanity URL) destroys
  identity; also hashes/slugs have a small collision rate across registry
  diversity (both visible in the measured duplicate-URL groups).
- S3 (normalized-name): 27 duplicate-name groups make collisions likely —
  the mapping would have to carry heavy disambiguation anyway.
- S1 (positional): already live and measurable-broken (15.8% match).

**Migration proposal (deferred to owner):**
1. Generate `identity-map.json` from the committed inventory: id ↔ name+url+line.
2. Land the mapping file as a new artifact in the same publication path as
   the runtime bundle (atomic, schema-versioned).
3. Change extract_catalog.py/`build_ids` to read the mapping for new runs
   (ids preserved for known records; only new records get positional ids).
4. Verifier: fresh parse vs committed inventory must report 0 renamed
   positional references and only the 3 intentional renames + 1 deletion
   from the measured drift.
5. Rollback: a revert commit of the mapping file (no history rewrites).

Until owner approval: **positional IDs remain in place, migration deferred.**
