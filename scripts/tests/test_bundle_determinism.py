# -*- coding: utf-8 -*-
"""Mission 011-C — bundle determinism and checksum gate.

Verifies:
  - canonical_payload excludes mutable fields (generated_at, source.ref,
    bundle_checksum_sha256) and is checksum-stable when the branch moves
  - source.commit and source.artifacts are pinned (deterministic given the
    inventory, independent of branch)
  - the committed bundle's stored checksum matches the recomputed checksum
"""

import json
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / 'research' / 'scripts'))

import generate_runtime_bundle as bundle_gen

BUNDLE = REPO_ROOT / 'research' / 'arena-integration' / 'public-apis-runtime-bundle.json'


class TestBundleDeterminism(unittest.TestCase):
    def test_canonical_payload_excludes_mutable_source_ref(self):
        bundle = json.loads(BUNDLE.read_text(encoding='utf-8'))
        p = bundle_gen.canonical_payload(bundle)
        # Parse the payload back and inspect keys (substring matching would
        # match innocuous words like 'Referral').
        parsed = json.loads(p)
        self.assertNotIn('generated_at', parsed)
        self.assertNotIn('bundle_checksum_sha256', parsed)
        self.assertNotIn('ref', parsed.get('source', {}))
        # generated_at value must not appear anywhere
        self.assertNotIn(bundle['generated_at'], p)
        # checksum value must not appear anywhere
        self.assertNotIn(bundle['bundle_checksum_sha256'], p)

    def test_checksum_is_stable_across_source_ref_change(self):
        bundle_a = json.loads(BUNDLE.read_text(encoding='utf-8'))
        bundle_b = json.loads(BUNDLE.read_text(encoding='utf-8'))
        # Simulate a ref change — same data, different branch
        bundle_b['source']['ref'] = 'some/other-branch'
        bundle_a['source']['ref'] = 'yet/another-branch'
        payload_a = bundle_gen.canonical_payload(bundle_a)
        payload_b = bundle_gen.canonical_payload(bundle_b)
        self.assertEqual(payload_a, payload_b)

    def test_stored_checksum_matches_recomputed(self):
        bundle = json.loads(BUNDLE.read_text(encoding='utf-8'))
        recomputed = bundle_gen.bundle_checksum(bundle)
        self.assertEqual(recomputed, bundle['bundle_checksum_sha256'])

    def test_committed_bundle_entry_count_matches_records(self):
        bundle = json.loads(BUNDLE.read_text(encoding='utf-8'))
        record_count = len(bundle['apis']) + len(bundle['mcp_servers'])
        self.assertEqual(record_count, bundle['entry_count'])

    def test_no_api_mcp_id_collision_across_records(self):
        bundle = json.loads(BUNDLE.read_text(encoding='utf-8'))
        api_ids = [r['catalog_id'] for r in bundle['apis']]
        mcp_ids = [r['catalog_id'] for r in bundle['mcp_servers']]
        self.assertEqual(len(api_ids), len(set(api_ids)))
        self.assertEqual(len(mcp_ids), len(set(mcp_ids)))
        # no ID spans API and MCP namespaces
        self.assertTrue(all(i.startswith('api-') for i in api_ids))
        self.assertTrue(all(i.startswith('mcp-') for i in mcp_ids))

    def test_source_artifacts_are_hashes_of_committed_inventories(self):
        import hashlib
        bundle = json.loads(BUNDLE.read_text(encoding='utf-8'))
        api_inv = REPO_ROOT / 'research' / 'api-catalog' / 'api-inventory.json'
        mcp_inv = REPO_ROOT / 'research' / 'mcp-catalog' / 'mcp-inventory.json'
        if api_inv.exists() and mcp_inv.exists():
            api_sha = hashlib.sha256(api_inv.read_bytes()).hexdigest()
            mcp_sha = hashlib.sha256(mcp_inv.read_bytes()).hexdigest()
            self.assertEqual(bundle['source']['artifacts']['api_inventory_sha256'], api_sha)
            self.assertEqual(bundle['source']['artifacts']['mcp_inventory_sha256'], mcp_sha)

    def test_source_commit_is_a_40_char_sha(self):
        bundle = json.loads(BUNDLE.read_text(encoding='utf-8'))
        self.assertRegex(bundle['source']['commit'], r'^[0-9a-f]{40}$')

    def test_source_snapshot_date_matches_inventory_generated_at(self):
        bundle = json.loads(BUNDLE.read_text(encoding='utf-8'))
        api_inv = json.loads((REPO_ROOT / 'research' / 'api-catalog' / 'api-inventory.json').read_text())
        expected = api_inv.get('generated_at', '')[:10]
        self.assertEqual(bundle['source']['snapshot_date'], expected)


if __name__ == '__main__':
    unittest.main()
