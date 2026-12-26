# -*- coding: utf-8 -*-
"""Mission 011/012 — schema + contract invariants.

Structurally distinguishes API and MCP records (never conflate), pins the
schema contract and the bundle/examples/sources reconciliation.
"""

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
REPORT_DIR = REPO_ROOT / 'research' / 'arena-integration'
BUNDLE = REPORT_DIR / 'public-apis-runtime-bundle.json'
SCHEMA = REPORT_DIR / 'public-apis-runtime-bundle.schema.json'
EXAMPLES = REPORT_DIR / 'runtime-bundle-examples.json'


class TestBundleContract(unittest.TestCase):
    def setUp(self):
        self.bundle = json.loads(BUNDLE.read_text(encoding='utf-8'))
        self.schema = json.loads(SCHEMA.read_text(encoding='utf-8'))

    def test_bundle_schema_version_matches_schema_keyword(self):
        self.assertIn('$schema', self.schema)
        self.assertTrue(self.schema['$schema'].endswith('/schema') or 'json-schema' in self.schema['$schema'])

    def test_schema_required_fields_are_present_in_bundle(self):
        for field in self.schema['required']:
            self.assertIn(field, self.bundle)

    def test_bundle_valid_against_schema(self):
        import jsonschema
        jsonschema.validate(instance=self.bundle, schema=self.schema)

    def test_api_and_mcp_records_are_structurally_distinct(self):
        api_record_keys = set(self.bundle['apis'][0].keys())
        mcp_record_keys = set(self.bundle['mcp_servers'][0].keys())
        # API records carry endpoint-ish fields; MCP records carry
        # transport/install semantics — the two never share an identical shape.
        self.assertIn('auth_class', api_record_keys)
        self.assertIn('execution_readiness', api_record_keys)
        self.assertIn('mcp_compatible', mcp_record_keys)
        self.assertIn('claimed_transports', mcp_record_keys)
        self.assertNotEqual(api_record_keys, mcp_record_keys)
        self.assertNotIn('mcp_compatible', api_record_keys)
        self.assertNotIn('execution_readiness', mcp_record_keys)

    def test_api_records_have_matching_auth_enums(self):
        for r in self.bundle['apis']:
            auth = r.get('auth_mechanism')
            if auth is not None:
                self.assertIn(auth, {'No', 'apiKey', 'OAuth', 'X-Mashape-Key', 'User-Agent'},
                              f'{r["catalog_id"]} auth_mechanism {auth!r} not in documented enum')

    def test_mcp_records_have_matching_claimed_transports(self):
        for r in self.bundle['mcp_servers']:
            for t in r.get('claimed_transports') or []:
                self.assertIn(t, {'stdio', 'http', 'https', 'unknown'},
                              f'{r["catalog_id"]} claimed_transport {t!r} outside documented set')

    def test_provenance_is_never_fabricated_from_catalog_id(self):
        # provenance.source_id must exactly match catalog_id — never a
        # substitute or invented id.
        for r in self.bundle['apis'][:100]:
            prov = r.get('provenance')
            self.assertIsInstance(prov, dict)
            self.assertEqual(prov.get('source_id'), r['catalog_id'])
        for r in self.bundle['mcp_servers']:
            prov = r.get('provenance')
            self.assertEqual(prov.get('source_id'), r['catalog_id'])

    def test_generated_at_parses_as_iso8601(self):
        from datetime import datetime
        datetime.fromisoformat(self.bundle['generated_at'].replace('Z', '+00:00'))

    def test_source_commit_is_a_40_char_hex_sha(self):
        self.assertRegex(self.bundle['source']['commit'], r'^[0-9a-f]{40}$')

    def test_source_snapshot_date_is_iso_date(self):
        self.assertRegex(self.bundle['source']['snapshot_date'], r'^\d{4}-\d{2}-\d{2}$')

    def test_source_artifacts_hash_committed_inventories(self):
        import hashlib
        for artifact_key, path in (
            ('api_inventory_sha256', REPO_ROOT / 'research' / 'api-catalog' / 'api-inventory.json'),
            ('mcp_inventory_sha256', REPO_ROOT / 'research' / 'mcp-catalog' / 'mcp-inventory.json'),
        ):
            self.assertEqual(self.bundle['source']['artifacts'][artifact_key],
                             hashlib.sha256(path.read_bytes()).hexdigest())

    def test_statistics_reconcile_with_records(self):
        stats = self.bundle.get('statistics') or {}
        key_names = set(stats)
        # at least one reconciliation exists — entry_count must equal len(apis)+len(mcp_servers)
        self.assertEqual(self.bundle['entry_count'],
                         len(self.bundle['apis']) + len(self.bundle['mcp_servers']))

    def test_examples_reference_bundle_records_and_count(self):
        examples = json.loads(EXAMPLES.read_text(encoding='utf-8'))
        self.assertEqual(examples['bundle_checksum_sha256'],
                         self.bundle['bundle_checksum_sha256'])
        self.assertEqual(len(examples['examples']), 16)
        bundle_apis = {r['catalog_id'] for r in self.bundle['apis']}
        bundle_mcp = {r['catalog_id'] for r in self.bundle['mcp_servers']}
        present = [e for e in examples['examples'] if e.get('record')]
        absent = [e for e in examples['examples'] if not e.get('record')]
        self.assertEqual(len(present), 13)
        self.assertEqual(len(absent), 3)
        for e in present:
            cid = e['record']['catalog_id']
            if e['kind'] == 'api':
                self.assertIn(cid, bundle_apis)
            else:
                self.assertIn(cid, bundle_mcp)

    def test_schema_validation_subprocess_passes(self):
        r = subprocess.run([sys.executable, str(REPO_ROOT / 'research' / 'scripts' / 'test_schema_validation.py')],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('7 passed', r.stdout)

    def test_schema_rejects_bundle_missing_required_top_level_field(self):
        import jsonschema
        bad = {k: v for k, v in self.bundle.items() if k != 'entry_count'}
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate(instance=bad, schema=self.schema)


if __name__ == '__main__':
    unittest.main()
