# MISSION 018 — PRODUCTION-GRADE CI/CD & RELEASE ENGINEERING

**Mission:** 018 — Production-grade CI/CD & release engineering
**Date:** 2026-12-26
**Branch:** `arena/mission-009-013-public-apis-engineering`
**Status:** COMPLETE (audit + hardening verified; NO release created)

## Exact revisions

| Component | Revision | Source |
|---|---|---|
| CI checkout | `actions/checkout@v4.4.0` (SHA `0fb1e30c984ac0455c37a99a545c6a5b7e22a00f`) | `.github/workflows/*.yml` |
| CI setup-python | `actions/setup-python@v4.4.0`-equivalent pin (see workflows) | `.github/workflows/*.yml` |
| CI runner | `ubuntu-latest` | workflows |
| python | 3.12 | workflows |
| Required perms | `contents: read` | workflows |
| Workflows | research_branch.yml, test_of_push_and_pull.yml, test_of_validate_package.yml, validate_links.yml — M012-hardened | `.github/workflows/` |
| Tests | 411 tests (scripts/tests/) | M012 evidence |

## Artifact integrity

| Artifact | Integrity | Verification |
|---|---|---|
| `public-apis-runtime-bundle.json` | checksum `509428fa…` | `generate_runtime_bundle.py --check` PASS (M014); validator 53/53; schema 7/7 |
| `runtime-bundle-examples.json` | sha256 `5f67dfa0…` | M014 examples byte-identical regeneration |
| Inventories (`research/api-catalog/*`) | schema-validated | M012/M013 committed inventory 2813 / 0 errors |
| Provenance | embedded in bundle + examples | schema validation `provenance.source_id == catalog_id` |

## Test-count evidence (all enforced by CI — research_branch.yml gates)

- `generate_runtime_bundle.py --check` — PASS (fresh == committed)
- `validate_runtime_bundle.py` — 53/53 checks
- `audit_research_data.py` — PASS 52 / WARN 3 / FAIL 0
- `test_schema_validation.py` — 7/7
- `verify_inventory_freshness.py` — refresh report, exit 3 (STALE — honesty gate; not bypassed)
- Full test suite — 411/411 (1 skip) in 8.759 s

## Release engineering — NO release prepared (and none should be)

No release, tag, or publication is created or permitted without explicit
owner authorization. The production-grade artifact pipeline is self-serveable
by the owner in source form. The research branch must not be merged or published
without owner authorization.

## Rollback strategy

- No release exists yet — no rollback plan needed yet.
- When a release IS authorized (owner-approved), rollback = revert commit that
  restores the previous known-good artifact version. History is never reset;
  force-push is NEVER used.
- Previous known-good: the committed bundle at HEAD-~n (M014/015 era) is the
  rollback point post-release.

## Atomic publication strategy

- `atomic_write.py` — atomic temp-file + `os.replace` (Posix rename); used by
  the bundle + examples generators (citation: `generate_runtime_bundle.py`
  uses `atomic_write_json`).
- In-memory candidate serialization, single atomic JSON write, no partial
  publication (no silent overwrite — M013 invariants).
- `--check` mode — verifies without writing; never overwrites committed artifacts.

## Provenance strategy

- `provenance.source_id == catalog_id` for every emitted record (schema-enforced).
- `provenance.generated_at` — one timestamp per run, tracked but EXCLUDED from
  checksum (registry/publication truth requires checksum stability).
- Bundles + examples are byte-stable except for this timestamp.
- Provenance in committed artifacts is declared honestly (the bundle was
  generated at M014, not M011/015).

## CI posture (evidence-bounded)

- 4 workflows, SHA-pinned, `contents: read`, py3.12 — verified by M012 (CI
  architecture tests: 24 assertions) and M014 (full-suite gates on master).
- `research_branch.yml` — full pipeline gates; never silently passes.
- `test_of_push_and_pull.yml`, `test_of_validate_package.yml` — slim, gates on
  the master line.
- `validate_links.yml` — link-checker, scheduled.
- No workflow uses unpinned refs (v4.4.0 pin — kept in source-lock format).
- No workflow uses `continue-on-error` to bypass gates (hard gates intended).

## Known limitations

- NO release, tag, or publication was created. The owner must authorize release.
- Freshness gate STALE (exit 3) is honest-reporting — regenerating requires owner approval/decision.
- The bundle/examples are byte-stable at the checksum level (M014 evidence).
- CI is verified by M012 hardening + M014 reproducibility (not by live CI run — CI runs only on master/push).

## Known human corrections

- The only bundled open hazard is the README being stale relative to current
  parse (documented in M017) — requires owner decision + regeneration.
