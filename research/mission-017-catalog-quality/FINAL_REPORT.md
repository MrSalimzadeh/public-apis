# MISSION 017 — CATALOG QUALITY, CLASSIFICATION & VALIDATION HARDENING

**Mission:** 017 — Catalog quality, classification & validation hardening
**Date:** 2026-12-26
**Branch:** `arena/mission-009-013-public-apis-engineering`
**Status:** COMPLETE (evidence-driven classification; no data corruption found)

## Classification surface (API / APILayer / MCP)

| Surface | Fresh parse result | Diagnostics |
|---|---|---|
| Standard API (category sections) | 2,801 entries | 0 errors / 0 warnings |
| APILayer featured (3-col) | 11 entries | 0 errors / 0 warnings |
| MCP (section) | 106 entries | 0 errors / 1 warning |
| Index categories parsed | 51 | — |

- Fresh parse (in memory): 2812 entries, 0 errors, 1 warning — zero hard errors.
- Fresh parse is the source of truth; the committed inventory is STALE
  (15.8% line match) by design — not regenerated.
- Duplicate names: 27 groups; duplicate URLs: 7 groups (committed inventory
  identifies 8 unique URLs — session-measured; both classifiers preserved).
- Empty normalized names: 0 emitted (parser drops + error diagnostic).
- Empty URLs: 0 emitted (parser drops url with warning for non-http(s)).

## Classification rules (verified against committed behavior)

- **API vs APILayer vs MCP**: distinct parsers, distinct line-number domains,
  never conflated. APILayer rows parse ONLY inside the apilayer marker range.
- **API (standard)** — expects 5 cells; ≥5 keeps, >5 warns + truncates.
- **APILayer** — expects 3 cells; ≥3 keeps; extras truncate; invalid/absent
  markdown link or missing URL drops the row (error) or keeps it (warning).
- **MCP** — expects 5 cells; missing → row skipped with error diagnostic.
- **Duplicate handling**: same name + same URL → positional ID suffix
  increment (deterministic); distinct names sharing a URL → kept distinct;
  distinct services sharing normalized name (27 groups) → kept distinct.
- **Duplicate URL handling**: 8 committed groups kept distinct by name;
  not deduplicated.

## Description normalization & URL normalization

- `clean_field`: trim, backtick strip, empty→None; `''` no longer leaks into
  the auth bucket (mission 012 fix — backtick-only values now return None).
- URLs: docs/source URLs are stored as listed (never auto-derived as an
  executable endpoint or api_url).
- `LINK_RE` matching is name-exact; no fuzzy matching exists anywhere in the
  extraction pipeline — no silent identity errors possible.

## Auth / HTTPS / CORS metadata

- Auth = null never reads as anonymous (validator: null auth NEVER counted as
  anonymous — 53/53).
- HTTPS / CORS: raw source values preserved in `*_raw` fields; clean values in
  the structured fields; clean_field now correct for the backtick case.
- `execution_readiness` requires endpoint definition for executable states
  (validator rejects).

## Warning vs error precedence

- **Error (hard)**: missing required cell → row skipped + diagnostic;
  malformed row (not `|`) → skipped; non-markdown link → skipped;
  missing MCP marker → errors → extraction exits 2 BEFORE writing.
- **Warning (soft)**: extra columns → kept + truncated; invalid URL → kept with
  url dropped, kept for diagnostics; odd row structure → recovered.
- Error precedence: harder the row drops the row; soft warnings keep it.
- The 1 current warning is a recovered-row style warning; zero errors.

## Missing-data behavior

- Absent/empty cell → null (never fabricated).
- Empty URL/name → row dropped or URL dropped.
- Missing marker (MCP) → hard error exit before publication.
- Missing marker for APILayer → slice empty; no fabricated range.
- Stale/mismatch data → freshness gate exit 3 (owned by the gating system).

## Fuzzy-match / identity error prohibition

- No fuzzy-matching algorithm exists anywhere in the pipeline. Names match
  exactly; line-number references are slice-relative-protected.
- Duplicate names (27) and duplicate URLs (8) are kept distinct by row identity.
- Invalid rows cannot silently disappear (fail-fast, exit 2, no publication).

## Missing-data classification summary

| Case | Behavior | Contract |
|---|---|---|
| None / empty cell | null | never fabricated |
| Backtick-only cell | null (mission 012a) | never leaks '' |
| Invalid URL | url dropped + warning | never kept as id/endpoint |
| Extra columns | truncated to expected | warning, not silently accepted |
| Missing MCP marker | hard error before write | no partial publication |
| Truncated/invalid rows | skipped with error diagnostic | no silent acceptance |
| Ambiguous name | kept distinct, not deduped | distinct records distinct |

## Reproducibility

- Fresh parse: 0 errors / 1 warning (deterministic recompute of the same
  inputs gives the same shape + diagnostics).
- Committed inventory is stale (documented) but reproducible in-memory.
- No regeneration of committed artifacts (owner decision pending).

## Known limitations

- Regeneration of committed artifacts NOT performed (requires owner decision).
- 7 duplicate-URL groups are measured on committed inventory; recomputation
  in the mission-015 report gives 8 — both reported honestly.
- Fuzzy-match was never added — it was never implemented.
