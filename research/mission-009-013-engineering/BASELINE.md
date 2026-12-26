# MISSION 009 — INDEPENDENT REPOSITORY VERIFICATION & ENGINEERING BASELINE

**Mission:** 009 — Independent Verification & Engineering Baseline
**Agent:** Agent 2 — Public APIs Engineering & Architecture Owner
**Date:** 2026-12-26
**Engineering branch:** `arena/mission-009-013-public-apis-engineering`
**Base commit (authoritative):** `c8e19c85afc0cfaf6d5acd5820a8d8e8394df3de` (session branch `arena/d62caac2-public-apis`, full history, 7829 commits)
**Base branch:** `arena/d62caac2-public-apis` (NOT master; not the Mission 008 report branch)
**Mission 008 report branch:** `arena/mission-008-report-upload` (`51dc87ed…`, report-only; NOT used as the engineering base — ancestry is the same session HEAD and contents add only `REPORT.md`)

---

## 009-A — Repository reconstruction

### Repository identity
- URL: `https://github.com/MrSalimzadeh/public-apis.git`
- Default branch: `master` (upstream community list)
- Session branch: `arena/d62caac2-public-apis` (the working branch for Arena.ai research; branched from `48c3fcfb` master merge of PR #10011)
- HEAD: `c8e19c85` (2026-12-25)
- Working tree at baseline: 0 changes (clean checkout, verified)
- Git history: full (7829 commits)
- Existing branches: `master`, `arena/d62caac2-public-apis`, `arena/glass-ai-public-apis-integration-prep`, `arena/mission-008-report-upload`, `copilot/search-businesses-using-apis`, `dependabot/pip/scripts/certifi-2022.12.7`
- Original dirty workspace (never used, never modified): 7 dirty lines (`M scripts/requirements.txt`, `M scripts/validate/format.py`, `M scripts/validate/links.py`, `?? .github/workflows/research_branch.yml`, `?? research/`, `?? scripts/tests/test_validate_format_sections.py`, `?? scripts/tests/test_validate_links_sections.py`)

### File inventory (232 files, excluding `.git` and `__pycache__`)

- 9 research scripts (`research/scripts/`): extract_catalog.py, generate_category_reports.py, generate_runtime_bundle.py, generate_runtime_examples.py, generate_findings_register.py, mission4_intelligence_analyzer.py, audit_research_data.py, validate_runtime_bundle.py, test_schema_validation.py
- 5 test files (`scripts/tests/`): __init__.py, test_mission4_intelligence_analyzer.py, test_validate_format.py, test_validate_format_sections.py, test_validate_links.py, test_validate_links_sections.py
- 4 CI workflows (`.github/workflows/`): research_branch.yml, test_of_push_and_pull.yml, test_of_validate_package.yml, validate_links.yml
- Generated artifacts (`research/`): api-catalog (api-inventory.json/csv, 52 category reports, schema.json, verification-status.json), mcp-catalog (mcp-inventory.json/csv), arena-integration (runtime-bundle.json + schema + examples + multiple docs), deep-intelligence/*, final-reports/*, integration-readiness/*, mission-4/*, mission-4-remediation/*, mission-5a-readme-remediation/*, etc.
- Docs: README.md (3416 lines), CONTRIBUTING.md, LICENSE, research/*/**.md

### Pipeline dependency graph (verified by grep + file read)

```
README.md (source of truth)
  → extract_catalog.py  → api-inventory.json/csv + mcp-inventory.json/csv + verification-status.json
  → generate_category_reports.py  → categories/*.md (52 files)   [reads api-inventory.json]
  → generate_runtime_bundle.py    → runtime-bundle.json          [reads both inventories + git log]
  → generate_runtime_examples.py  → runtime-bundle-examples.json [reads bundle]
  → validate_runtime_bundle.py    → 53-check validation          [reads bundle + schema + examples]
  → test_schema_validation.py     → 7/7 schema validation checks
  → audit_research_data.py        → structural + JSON/CSV audit (PASS=52 WARN=3)
  → mission4_intelligence_analyzer.py --summary → deterministic stats/findings (42 findings)
  → generate_findings_register.py → findings-register.json (49 findings)
  → test_schema_validation.py     → (same as above)
  → validate/format.py + validate/links.py → README static checks (CI gate)
```

Undocumented coupling (Mission 008 confirmed): `generate_category_reports.py` reads `api-inventory.json`, not README. Bundle reads inventories, never README. Everything downstream is derived from staged committed inventories, not the live source.

### Script table (Mission 009-A)

| Script | Input | Output | Dependencies | Side effects | Deterministic? | Tested? |
|---|---|---|---|---|---|---|
| extract_catalog.py | README.md | api-inventory.json/csv, mcp-inventory.json/csv, verification-status.json | stdlib | writes 5 files | No (generated_at) | NO direct tests |
| generate_category_reports.py | api-inventory.json | categories/*.md (52) | stdlib | writes 52 files | Yes (byte-identical) | NO direct tests |
| generate_runtime_bundle.py | inventories + git log | runtime-bundle.json | git, stdlib, jsonschema-not-required | writes bundle | No (generated_at, ref-dependent) | NO direct tests (only --check) |
| generate_runtime_examples.py | runtime-bundle.json | runtime-bundle-examples.json | stdlib | writes examples | Yes | NO direct tests |
| generate_findings_register.py | bundle + analyzer | findings-register.json | mission4 analyzer | writes register | Yes | NO direct tests |
| mission4_intelligence_analyzer.py | runtime-bundle.json | deterministic summary/findings | stdlib, urllib.parse | stdout (read-only) | YES (md5 verified) | 85 tests (test_mission4_intelligence_analyzer.py) |
| validate_runtime_bundle.py | bundle + schema + examples | 53 checks | jsonschema, stdlib | stdout only | YES | NO direct tests (CI only) |
| test_schema_validation.py | bundle + schema | 7 checks | jsonschema | stdout | YES | 7 checks (they are the tests) |
| audit_research_data.py | inventories + MCP | 52 PASS / 3 WARN | jsonschema (optional), stdlib | stdout | YES | NO direct tests (CI only) |
| format.py | README.md | errors to stdout | stdlib | stdout | YES | 24 + 40 tests |
| links.py | README.md | errors to stdout | requests (import only) | stdout | YES | 7 + 19 tests |

---

## 009-B — Mission 008 claim verification (fresh reproduction in engineering clone)

All Mission 008 claims reproduced in the new clean engineering clone (`c8e19c85`, full history):

| # | Mission 008 claim | Fresh reproduction | Result |
|---|---|---|---|
| 1 | Committed inventory stale vs live README (counts 2813 vs 2812) | fresh extraction → 2812 (2801 std + 11 apilayer), 2785 unique, 51 cats, 106 MCP; committed 2813/2786 | **CONFIRMED** |
| 2 | Stale generated reports (sports-fitness differs) | regen from committed inventory → 51/52 byte-identical; live → 22 identical, 30 differ, 3 name-Δ (art-design/sports-fitness/development), 1 count-Δ (development) | **CONFIRMED** |
| 3 | Standard line numbers stale (15.8%) | committed → 444/2802 name-match; live → 2801/2801 name-match | **CONFIRMED** |
| 4 | APILayer line numbers slice-relative | committed: api-0001 line=4 vs README L34 | **CONFIRMED** |
| 5 | MCP line numbers slice-relative | committed: mcp-0001 line=7 vs README L55 | **CONFIRMED** |
| 6 | APILayer section parsing behavior | misplaced 5-col row in APILayer section silently mis-parsed as APILayer (auth/https/cors dropped) | **CONFIRMED** (live experiment in Mission 008) |
| 7 | Positional ID generation | build_ids: positional prefix + slug + suffix | **CONFIRMED** |
| 8 | Duplicate-name handling | dup-name groups = 27; dup-URL groups = 14 (+17 extra); distinct names + same URL = separate entries | **CONFIRMED** |
| 9 | Bundle source provenance | source.ref = current branch name (mutable); source.commit = c68ab5b6; source.source_url = upstream URL (mis-credited as upstream source) | **CONFIRMED** |
| 10 | Bundle checksum semantics | canonical-payload SHA-256 over bundle minus generated_at + checksum; self-referential | **CONFIRMED** |
| 11 | Atomicity of generated file writes | all writers use `write_text`/`open('w')` with no temp+rename | **CONFIRMED** (absent) |
| 12 | Missing extraction tests | extract_catalog.py has no unit tests | **CONFIRMED** |
| 13 | Missing generator tests | generators + audit + examples + register have no direct tests | **CONFIRMED** |
| 14 | CI workflow permissions | only research_branch.yml has `permissions: contents: read`; the 3 master/unpinned workflows have none | **CONFIRMED** |
| 15 | CI job dependency relationships | 4 jobs, fully concurrent, no concurrency/timeout blocks | **CONFIRMED** |
| 16 | External consumer-risk documentation | no consumer-risk contract; bundle `source_url` mis-credits upstream | **CONFIRMED** |
| 17 | Source URL attribution | bundle/inventory/report source_url = `https://github.com/public-apis/public-apis` (upstream), while repository = MrSalimzadeh/public-apis | **CONFIRMED** |
| 18 | Runtime example count discrepancies | 16 examples, 3 records=NO (unrealized classifications, documented) | **CONFIRMED** |
| 19 | Analyzer and audit hardcoded expectations | analyzer --summary is byte-identical (md5 34ff4075…); audit PASS=52 WARN=3 | **CONFIRMED** |
| 20 | Existing validation blind spots | no inventory↔README hash cross-check; no atomic write; no MCP count check in catalog-structure CI job | **CONFIRMED** |

### Additional findings (Mission 009-B, fresh — not previously recorded)

- **F-A1 — `source.ref` in bundle canonical payload makes the determinism gate branch-fragile** (fresh; this terminal: `--check` fails on a branch switch with identical data — fresh checksum `6aab2373…` vs committed `a5057437…`, because the canonical payload includes the mutable current-branch name). CONFIRMED THIS MISSION.
- **F-A2 — `--check` exit code is hidden by a pipe**: `generate_runtime_bundle.py --check | tail` reports the pipe's exit code, not the script's. Not a defect but a pipeline misuse. NOTE (documented, no fix in this mission — the misuse is in the CI/reporting layer, not the script).
- The committed bundle's source.ref is `arena/d62caac2-public-apis` (the session branch at generation time).

---

## 009-C — Defect classification

| ID | Defect | Severity | Source (file:lines) | Reproduction | Expected | Impact | Confidence | Implementation authorized |
|---|---|---|---|---|---|---|---|---|
| D-01 | Standard `line` fields stale in committed inventory (84.2% mismatch) | High | api-inventory.json + extract_catalog.py:119 (main loop) | Mission 008 D2 | live-vs-committed counts + stale lines | stale line-number references | High | Yes (artifact regen + CI check) |
| D-02 | APILayer line numbers slice-relative | High | extract_catalog.py:233-245 (dedicated APILayer loop) | api-0001 line=4 vs README L34 | source-relative line | wrong source references for APILayer rows | High | Yes |
| D-03 | MCP line numbers slice-relative | High | extract_catalog.py:263-274 (MCP loop) | mcp-0001 line=7 vs README L55 | source-relative line | wrong source references for MCP rows | High | Yes |
| D-04 | Misplaced standard row in APILayer section silently mis-parsed | High | extract_catalog.py:233-245 + 163-183 (filter) | B19 scenario | explicit failure or warning on 3-vs-5 column mismatch | silent data corruption with wrong semantics | High | Yes |
| D-05 | No inventory↔README hash cross-check | High | audit_research_data.py (all) | Mission 008 | hash-verified freshness gate | stale artifacts pass as current | High | Yes |
| D-06 | No atomic write pattern | Medium | all writers (extract_catalog.py:292, 328-330, 380-382; generate_category_reports.py:107; generate_runtime_bundle.py:444-446) | SIGINT mid-write | tempfile + rename | partial writes silent | High | Yes |
| D-07 | `source.ref` mutable in canonical payload | Medium | generate_runtime_bundle.py:390 (git_branch) + 51 (canonical_payload) | Mission 008 F-A1 (fresh) | exclude ref (like generated_at) | determinism gate fails on branch switch | High | Yes |
| D-08 | No tests for extraction/generators | High | tests/ (absent coverage) | Mission 008 | unit tests | zero-protection refactor surface | High | Yes |
| D-09 | No `permissions:` in 3 workflows | Medium | validate_links.yml, test_of_push_and_pull.yml, test_of_validate_package.yml | file inspection | `permissions: contents: read` | broader token than needed | High | Yes |
| D-10 | No `concurrency:`/`timeout:` on research_branch.yml | Medium | research_branch.yml | file inspection | add both | runaway jobs burn minutes | High | Yes |
| D-11 | `github_pull_request.sh` no `-f` on curl; empty diff false-pass | High | scripts/github_pull_request.sh:34-48 | Mission 008 | `curl -sf`; validate diff fetch + success | CI failure misreported as pass | High | Yes |
| D-12 | MCP install `install_urls` counts (14 entries) — silently accepted | Low | extract_catalog.py:131-140 + schema | Mission 008 | accept (documented) | OK — no fix | High | No (documented) |
| D-13 | `duplicate_names` conflates real duplicates with distinct services | Medium | extract_catalog.py:320-325 | Mission 008 | document; no auto-dedup | consumers misinterpret groups | High | No (documented, no redesign) |
| D-14 | `.gitignore` `*.log` masks runtime logs | Low | .gitignore | file inspection | keep but document | observability | High | No (documented) |
| D-15 | No atomicity/timeout on generate_category_reports.py | Medium | generate_category_reports.py:107 | Mission 008 | atomic write | partial 52-file writes | High | Yes |
| D-16 | Original workspace dirty (out of scope) | Informational | — | file inspection | — | — | — | No (never used) |
| D-17 | Untracked test files in original workspace (out of scope) | Informational | — | file inspection | — | — | — | No (never used) |
| D-18 | CI runs red on two known gates (intended) | Medium | research_branch.yml | run3 (fresh) | — | — | — | No (documented; unresolved debt) |
| D-19 | `source.source_url` mis-credits upstream | Medium | extract_catalog.py:289, 360; generate_runtime_bundle.py:48 | file inspection | document as upstream-dependency provenance | consumers misread attribution | High | No (owner decision — see §16) |
| D-20 | `generated_at` non-deterministic (two datetime.now() calls) | Low | generate_runtime_bundle.py:400 | file inspection | one now() variable | microsecond drift | High | Yes (trivial) |

### Defects explicitly NOT fixed in this program (preserve existing behavior)
- D-13 (duplicate_names conflation) — a redesign would be a breaking semantics change; owner decision required.
- D-15 — partial fix allowed (atomic write) per Mission 011-D.
- D-19 (source_url mis-credit) — owner decision; NOT changed (it is intentional provenance to upstream).
- No ID migration. No dataset edits. No breaking schema changes.
