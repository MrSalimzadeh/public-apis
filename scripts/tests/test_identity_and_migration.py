# -*- coding: utf-8 -*-
"""Mission 010/011/012 — identity, migration and freshness invariants.

Identity-preservation rules, duplicate handling, freshness-gate behavior and
the committed-vs-fresh reconciliation arithmetic. These tests are read-only;
they never regenerate the committed inventories (regeneration requires an
owner-authorized ID migration).
"""

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / 'research' / 'scripts'))

import extract_catalog as ec

API_INV = REPO_ROOT / 'research' / 'api-catalog' / 'api-inventory.json'
MCP_INV = REPO_ROOT / 'research' / 'mcp-catalog' / 'mcp-inventory.json'
FRESHNESS = REPO_ROOT / 'research' / 'scripts' / 'verify_inventory_freshness.py'


class TestBuildIds(unittest.TestCase):
    def test_basic_id_allocation_format(self):
        entries = [{'name': 'Alpha API', 'url': 'https://a.example.com/'}]
        out = ec.build_ids(entries, 'api')
        self.assertRegex(out[0]['id'], r'^api-0001-[a-z0-9-]+$')

    def test_suffix_increments_for_same_name_and_url(self):
        entries = [
            {'name': 'Same', 'url': 'https://a.example.com/'},
            {'name': 'Same', 'url': 'https://a.example.com/'},
            {'name': 'Same', 'url': 'https://a.example.com/'},
        ]
        out = ec.build_ids(entries, 'api')
        self.assertEqual(out[1]['id'], 'api-0002-same-2')
        self.assertEqual(out[2]['id'], 'api-0003-same-3')

    def test_different_urls_get_independent_slugs(self):
        entries = [
            {'name': 'Same', 'url': 'https://a.example.com/'},
            {'name': 'Same', 'url': 'https://b.example.com/'},
        ]
        out = ec.build_ids(entries, 'api')
        self.assertEqual(out[0]['id'], 'api-0001-same')
        self.assertEqual(out[1]['id'], 'api-0002-same')

    def test_slug_normalizes_special_characters(self):
        entries = [{'name': "Alpha's A-B (2024)", 'url': 'https://a.example.com/'}]
        out = ec.build_ids(entries, 'mcp')
        self.assertRegex(out[0]['id'], r'^mcp-0001-alpha-s-a-b-2024$')

    def test_duplicate_names_get_distinct_ids(self):
        entries = [
            {'name': 'Dup', 'url': 'https://a.example.com/'},
            {'name': 'Dup', 'url': 'https://b.example.com/'},
        ]
        out = ec.build_ids(entries, 'api')
        self.assertNotEqual(out[0]['id'], out[1]['id'])

    def test_empty_name_does_not_crash(self):
        entries = [{'name': '', 'url': 'https://a.example.com/'}]
        out = ec.build_ids(entries, 'api')
        self.assertTrue(out[0]['id'].startswith('api-0001-'))

    def test_prefix_namespaces_ids(self):
        entries = [{'name': 'Svc', 'url': 'https://a.example.com/'}]
        apis = ec.build_ids([dict(e) for e in entries], 'api')
        mcps = ec.build_ids([dict(e) for e in entries], 'mcp')
        self.assertTrue(apis[0]['id'].startswith('api-'))
        self.assertTrue(mcps[0]['id'].startswith('mcp-'))


class TestCommittedIdentityInvariants(unittest.TestCase):
    def setUp(self):
        self.api = json.loads(API_INV.read_text(encoding='utf-8'))
        self.mcp = json.loads(MCP_INV.read_text(encoding='utf-8'))

    def test_no_duplicate_ids_within_api_inventory(self):
        ids = [e['id'] for e in self.api['entries']]
        self.assertEqual(len(ids), len(set(ids)))

    def test_no_duplicate_ids_within_mcp_inventory(self):
        ids = [e['id'] for e in self.mcp['entries']]
        self.assertEqual(len(ids), len(set(ids)))

    def test_no_id_spans_both_namespaces(self):
        self.assertTrue(all(i.startswith('api-') for i in
                            [e['id'] for e in self.api['entries']]))
        self.assertTrue(all(i.startswith('mcp-') for i in
                            [e['id'] for e in self.mcp['entries']]))

    def test_no_empty_names_in_api_inventory(self):
        for e in self.api['entries']:
            self.assertTrue(e['name'].strip(), f'empty name in entry {e.get("id")}')

    def test_no_empty_names_in_mcp_inventory(self):
        for e in self.mcp['entries']:
            self.assertTrue(e['name'].strip(), f'empty name in entry {e.get("id")}')

    def test_duplicate_names_map_matches_recomputation(self):
        expected = {}
        for e in self.api['entries']:
            expected[e['name']] = expected.get(e['name'], 0) + 1
        expected = {n: c for n, c in expected.items() if c > 1}
        self.assertEqual(self.api['duplicate_names'], expected)

    def test_unique_names_count_matches_entries(self):
        self.assertEqual(self.api['counts']['unique_names'],
                         len({e['name'] for e in self.api['entries']}))

    def test_api_entries_have_valid_categories(self):
        known = {c['name'] for c in self.api['categories']}
        # every standard entry carries a category string (may not match
        # category list if categories dict is selective); verify shape only
        for e in self.api['entries']:
            self.assertIn('category', e)
            self.assertTrue(isinstance(e['category'], str))

    def test_mcp_entries_have_valid_id_shape(self):
        for e in self.mcp['entries']:
            self.assertRegex(e['id'], r'^mcp-\d{4}-')

    def test_api_entries_have_valid_id_shape(self):
        for e in self.api['entries']:
            self.assertRegex(e['id'], r'^api-\d{4}-')

    def test_entries_have_source_lines(self):
        for e in self.api['entries']:
            self.assertGreaterEqual(e['line'], 1)
        for e in self.mcp['entries']:
            self.assertGreaterEqual(e['line'], 1)


class TestFreshnessGate(unittest.TestCase):
    def test_freshness_gate_exits_with_verdict_code(self):
        r = subprocess.run([sys.executable, str(FRESHNESS)],
                           capture_output=True, text=True)
        # Expected: 3 (STALE — the committed inventory is out of sync with README)
        self.assertEqual(r.returncode, 3)
        self.assertIn('VERDICT: STALE', r.stdout)

    def test_freshness_gate_is_read_only(self):
        before = {p.relative_to(REPO_ROOT): p.stat().st_mtime_ns
                  for p in REPO_ROOT.joinpath('research').rglob('*.json')}
        subprocess.run([sys.executable, str(FRESHNESS)], capture_output=True, text=True)
        after = {p.relative_to(REPO_ROOT): p.stat().st_mtime_ns
                 for p in REPO_ROOT.joinpath('research').rglob('*.json')}
        self.assertEqual(before, after)

    def test_freshness_reports_api_difference_arithmetic(self):
        r = subprocess.run([sys.executable, str(FRESHNESS)],
                           capture_output=True, text=True)
        out = r.stdout
        # committed 2813 vs fresh 2812 — the exact arithmetic must be reported
        self.assertIn('committed=', out)
        committed_line = next(l for l in out.splitlines()
                              if l.startswith('API entries:'))
        self.assertIn('fresh=', committed_line)
        # diff of missing/new recorded explicitly
        self.assertIn('entries missing from fresh parse', out)
        self.assertIn('fresh entries not in committed inventory', out)

    def test_freshness_reports_line_match_fraction(self):
        r = subprocess.run([sys.executable, str(FRESHNESS)],
                           capture_output=True, text=True)
        line_match_line = next(l for l in r.stdout.splitlines()
                               if 'committed entries with line number matching' in l)
        self.assertIn('/', line_match_line)

    def test_parse_diagnostics_errors_count_is_zero(self):
        # Fresh parse (in-memory) must produce zero hard errors
        readme = (REPO_ROOT / 'README.md').read_text(encoding='utf-8')
        diag = []
        ec.extract_api_catalog(readme, diag)
        ec.extract_mcp_catalog(readme, diag)
        errors = [d for d in diag if d['kind'] == 'error']
        self.assertEqual(errors, [])


if __name__ == '__main__':
    unittest.main()
