# MISSION 012 — CI SECURITY MATRIX

| # | Requirement / risk | Where found | Evidence | Status |
|---|---|---|---|---|
| 1 | Explicit permissions block | all 4 workflows | `permissions: contents: read` | ADDED (3 workflows) |
| 2 | Full-SHA action pins | all 4 workflows | `actions/checkout@11d59…` `actions/setup-python@a26af…` | ADDED (3 workflows) |
| 3 | No secrets in workflows | all workflows | static test + scanned; none present | VERIFIED (none found) |
| 4 | No `pull_request_target` | all workflows | static test; none present | VERIFIED (none found) |
| 5 | No `continue-on-error` | all workflows | static test | VERIFIED (none found) |
| 6 | Determinism gate uses full history (fetch-depth: 0) | research_branch.yml runtime-bundle job | git log history + static test | VERIFIED (determinism gate) |
| 7 | Hard gates preserved | research_branch.yml: unittest/runtime-bundle/catalog-structure/readme-static-checks | 4 jobs, no continue-on-error | VERIFIED |
| 8 | No unpinned deps in requirements.txt | scripts/requirements.txt | static test (double-= pins, no loose ranges) | VERIFIED |
| 9 | PR script strict mode | scripts/github_pull_request.sh | static + subprocess test | FIXED (strict mode + pipefail) |
| 10 | PR script curl --fail + timeout + retry | scripts/github_pull_request.sh | subprocess test | FIXED (`--fail --max-time 30 --retry 3`) |
| 11 | PR script temp-dir workspace + trap | scripts/github_pull_request.sh | subprocess test (no repo-root writes) | FIXED |
| 12 | Integer PR number validation | scripts/github_pull_request.sh | subprocess test | FIXED |
| 13 | Anchored additions extraction (excludes `+++` + context) | scripts/github_pull_request.sh | subprocess test (additions-section extraction) | FIXED |
| 14 | Non-empty diff check | scripts/github_pull_request.sh | subprocess test | FIXED |
| 15 | Empty action / empty PR validation | scripts/github_pull_request.sh | subprocess test | FIXED |
| 16 | Workflow uses hardened script for PR validation | test_of_push_and_pull.yml | static test (script present in workflow) | VERIFIED |
| 17 | Determinism gate uses direct `--check` invocation (no pipe) | research_branch.yml | static test | VERIFIED (honest gate) |
| 18 | Discovery secret leakage across committed JSON | 22 committed JSON files | 22 scans, 0 hits | VERIFIED (clean) |
| 19 | Dependency versions match workflow pins | requirements.txt + research_branch.yml | static test (requests==2.34.2) | VERIFIED |
| 20 | Stale inventory NOT published silently | verify_inventory_freshness.py (exit 3) + extract_catalog fail-fast | subprocess test + C-2 | VERIFIED (M012) |
| 21 | No partial publication on hard errors | extract_catalog.py main | subprocess test | FIXED (M012) |
| 22 | atomic_write hygiene | atomic_write.py + test_artifact_pipeline.py | subprocess test | VERIFIED |
| 23 | CI catalog-structure job copies atomic_write.py | research_branch.yml | FIXED (was broken at import time) | FIXED (M012) |

Sign-off (Mission 012):
- No workflow carries more permission than `contents: read`.
- No workflow references repository secrets.
- No workflow disables gates with `continue-on-error`.
- No floating-ref actions remain.
- PR script now enforces strict mode, integer validation, temp-dir
  workspace, `--fail`, timeout, retry, and non-empty diff validation.
- `--check` remains an honest direct gate (exit 2 on mismatch).

Known limitations (honest):
- CI is not executed in this session — static + subprocess evidence only.
- The PR script is stubbed-out (no network); real PR execution requires CI.
- Actions pins are file-level; the SHAs are the same ones research_branch.yml
  already used (these are static-time pins, not cryptographic provenance).
- Dependency integrity is file-level pinning, not hash-level integrity.
