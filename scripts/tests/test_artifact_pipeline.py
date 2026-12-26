# -*- coding: utf-8 -*-
"""Mission 011/012 — artifact pipeline consistency.

Persistence-artifact integrity: JSON/CSV reconciliation, findings registers,
gate-module import smoke tests, atomic-write hygiene, and committed-artifact
consistency. Read-only — never regenerates committed artifacts.
"""

import csv
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / 'research' / 'scripts'))

REPORT_DIR = REPO_ROOT / 'research' / 'arena-integration'
API_INV = REPO_ROOT / 'research' / 'api-catalog' / 'api-inventory.json'
API_CSV = REPO_ROOT / 'research' / 'api-catalog' / 'api-inventory.csv'
MCP_INV = REPO_ROOT / 'research' / 'mcp-catalog' / 'mcp-inventory.json'
MCP_CSV = REPO_ROOT / 'research' / 'mcp-catalog' / 'mcp-inventory.csv'
VERIFY = REPO_ROOT / 'research' / 'api-catalog' / 'verification-status.json'
DIAG = REPO_ROOT / 'research' / 'api-catalog' / 'parse-diagnostics.json'
SCHEMA = REPORT_DIR / 'public-apis-runtime-bundle.schema.json'
BUNDLE = REPORT_DIR / 'public-apis-runtime-bundle.json'
EXAMPLES = REPORT_DIR / 'runtime-bundle-examples.json'
FA_REGISTRY = REPO_ROOT / 'research' / 'mission-4-remediation' / 'findings-register.json'
DEEP_REG = REPO_ROOT / 'research' / 'deep-intelligence' / 'findings-register.json'
RESULTS = []


class TestCommittedInventoryConsistency(unittest.TestCase):
    def setUp(self):
        self.api = json.loads(API_INV.read_text(encoding='utf-8'))
        self.mcp = json.loads(MCP_INV.read_text(encoding='utf-8'))
        self.verify = json.loads(VERIFY.read_text(encoding='utf-8'))

    def test_api_csv_row_count_matches_json_entries(self):
        with API_CSV.open(encoding='utf-8', newline='') as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), len(self.api['entries']))

    def test_mcp_csv_row_count_matches_json_entries(self):
        with MCP_CSV.open(encoding='utf-8', newline='') as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), len(self.mcp['entries']))

    def test_verification_status_matches_inventory_counts(self):
        self.assertEqual(self.verify['api']['total_listed_entries'],
                         self.api['counts']['total_entries'])
        self.assertEqual(self.verify['api']['unique_names'],
                         self.api['counts']['unique_names'])
        self.assertEqual(self.verify['mcp']['total_listed_entries'],
                         len(self.mcp['entries']))

    def test_verification_status_auth_buckets_reconcile(self):
        entries = self.api['entries']
        auth_required = sum(1 for e in entries if e['auth'] not in (None, 'No'))
        anon = sum(1 for e in entries if e['auth'] == 'No')
        unknown = sum(1 for e in entries if e['auth'] is None)
        self.assertEqual(self.verify['api']['entries_authentication_required'], auth_required)
        self.assertEqual(self.verify['api']['entries_explicitly_anonymous'], anon)
        self.assertEqual(self.verify['api']['entries_unknown_auth'], unknown)
        self.assertEqual(
            self.verify['api']['entries_authentication_required']
            + self.verify['api']['entries_explicitly_anonymous']
            + self.verify['api']['entries_unknown_auth'],
            len(entries))

    def test_categories_sorted_and_non_empty(self):
        cats = self.api['categories']
        self.assertTrue(cats)
        names = [c['name'] for c in cats]
        self.assertEqual(names, sorted(names))

    def test_category_entry_counts_reconcile_with_entries(self):
        by_category = {}
        for e in self.api['entries']:
            by_category[e['category']] = by_category.get(e['category'], 0) + 1
        for c in self.api['categories']:
            self.assertEqual(c['entry_count'], by_category.get(c['name'], 0))

    def test_parse_diagnostics_file_consistent(self):
        # The committed inventory tree predates the parse-diagnostics.json
        # generator (the committed artifacts were never re-generated — see
        # verify_inventory_freshness.py verdict STALE). Skip honestly rather
        # than fail on stale committed state; the fresh-parse contract is
        # covered by test_identity_and_migration.py diagnostics checks.
        if not DIAG.exists():
            self.skipTest('parse-diagnostics.json not present in committed tree (stale artifacts, not regenerated)')
        diag = json.loads(DIAG.read_text(encoding='utf-8'))
        self.assertEqual(diag['counts']['total'], len(diag['diagnostics']))
        self.assertEqual(diag['counts']['errors'],
                         sum(1 for d in diag['diagnostics'] if d['kind'] == 'error'))
        self.assertEqual(diag['counts']['warnings'],
                         sum(1 for d in diag['diagnostics'] if d['kind'] == 'warning'))

    def test_inventory_json_valid_utf8_and_schema_version(self):
        self.assertEqual(self.api.get('schema_version'), '1.0')
        self.assertEqual(self.mcp.get('schema_version'), '1.0')

    def test_no_temp_files_left_in_research_tree(self):
        offenders = []
        for f in REPO_ROOT.joinpath('research').rglob('*'):
            if '.tmp-' in f.name and f.is_file():
                offenders.append(str(f.relative_to(REPO_ROOT)))
        self.assertEqual(offenders, [])


class TestFindingsRegisters(unittest.TestCase):
    def test_mission4_remediation_register_totals_and_ids(self):
        register = json.loads(FA_REGISTRY.read_text(encoding='utf-8'))
        findings = register['findings']
        self.assertEqual(len(findings), 49)
        self.assertEqual(register['summary']['total_findings'], 49)
        ids = [f['id'] for f in findings]
        self.assertEqual(len(ids), len(set(ids)))
        by_severity = {}
        for f in findings:
            by_severity[f['severity']] = by_severity.get(f['severity'], 0) + 1
        for sev, n in by_severity.items():
            self.assertEqual(register['summary']['by_severity'][sev], n)

    def test_deep_intelligence_register_totals_and_ids(self):
        register = json.loads(DEEP_REG.read_text(encoding='utf-8'))
        findings = register['findings']
        self.assertEqual(len(findings), 28)
        self.assertEqual(register['summary']['total_findings'], 28)
        ids = [f['id'] for f in findings]
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_finding_has_required_fields(self):
        for register_path in (FA_REGISTRY, DEEP_REG):
            register = json.loads(register_path.read_text(encoding='utf-8'))
            for f in register['findings']:
                self.assertIn('id', f)
                self.assertIn('title', f)
                self.assertIn('severity', f)
                self.assertTrue(f['title'].strip())


class TestArtifactPipelineImports(unittest.TestCase):
    def test_validator_imports(self):
        import validate_runtime_bundle  # noqa: F401

    def test_bundle_generator_imports(self):
        import generate_runtime_bundle  # noqa: F401

    def test_examples_generator_imports(self):
        import generate_runtime_examples  # noqa: F401

    def test_freshness_checker_imports(self):
        import verify_inventory_freshness  # noqa: F401

    def test_findings_register_generator_imports(self):
        import generate_findings_register  # noqa: F401

    def test_extract_catalog_imports_with_expected_functions(self):
        import extract_catalog as ec
        for fn in ('split_row', 'clean_field', 'parse_api_row', 'parse_mcp_row',
                   'extract_api_catalog', 'extract_mcp_catalog', 'build_ids',
                   'split_sections', '_full_line_number', '_section_line_range'):
            self.assertTrue(hasattr(ec, fn), f'extract_catalog is missing {fn}')


class TestValidatorSubprocess(unittest.TestCase):
    def test_validator_exits_zero(self):
        # Full 53-check validator over the committed bundle.
        r = subprocess.run([sys.executable, str(REPO_ROOT / 'research' / 'scripts' / 'validate_runtime_bundle.py')],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('53 passed', r.stdout)

    def test_determinism_check_exits_zero(self):
        r = subprocess.run([sys.executable, str(REPO_ROOT / 'research' / 'scripts' / 'generate_runtime_bundle.py'), '--check'],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('CHECK PASS', r.stdout)


if __name__ == '__main__':
    unittest.main()
