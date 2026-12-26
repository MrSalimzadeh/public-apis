# -*- coding: utf-8 -*-
"""Mission 013 — consumer compatibility scenarios (30+).

The committed New Bundle (2.x) is exercised against the committed checksum.
Synthetic bundles cover every stated scenario: old→new, new→old,
unknown/missing optional fields, required-field removal, enum expansion
and removal, nullability, deprecation, record removal, identity changes,
API/MCP separation, schema-version mismatch, checksum mismatch, incomplete
provenance, and invalid data.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / 'research' / 'scripts'))

import consumer_contract as cc

BUNDLE = REPO_ROOT / 'research' / 'arena-integration' / 'public-apis-runtime-bundle.json'
STORE_CHECKSUM = '509428faa091e5ae87098b0dfb8a8bed89ccc251c3121a4af3190351d45151d4'


def _api_record(catalog_id='api-0001-test', name='Test API', **overrides):
    rec = {
        'catalog_id': catalog_id,
        'provider_id': None,
        'provider_name': None,
        'name': name,
        'description': 'desc',
        'category_id': 'cat-test',
        'docs_url': 'https://example.com/docs',
        'api_url': None,
        'homepage_url': None,
        'auth_class': 'unknown',
        'auth_mechanism': None,
        'auth_template': None,
        'execution_readiness': 'unknown_hold',
        'endpoint_spec_availability': 'link_only',
        'endpoint_definition': None,
        'rate_limit': None,
        'license': None,
        'pricing_note': None,
        'source_url': 'https://github.com/public-apis/public-apis',
        'supports_https': None,
        'cors_note': None,
        'provenance': {'source_id': catalog_id, 'source_line': 1,
                      'source_url': 'https://github.com/public-apis/public-apis',
                      'source_section': 'Test', 'section_kind': 'standard',
                      'raw': {}},
        'verification_status': 'source-listed-unverified',
        'verified_at': None,
        'confidence': 'high',
        'deprecated': None,
        'tags': [],
    }
    rec.update(overrides)
    return rec


def _mcp_record(catalog_id='mcp-0001-test', name='Test MCP', **overrides):
    rec = {
        'catalog_id': catalog_id,
        'provider_id': None,
        'name': name,
        'description': 'desc',
        'category_id': None,
        'source_url': 'https://github.com/public-apis/public-apis',
        'homepage_url': None,
        'mcp_compatible': True,
        'claimed_transports': ['stdio'],
        'verified_transports': [],
        'install_metadata': {'install_urls': [], 'install_hint': None, 'trust_level': 'untrusted-source-metadata'},
        'auth_class': 'unknown',
        'auth_mechanism': None,
        'auth_template': None,
        'tools_known': [],
        'verification_status': 'source-listed-unverified',
        'verified_at': None,
        'confidence': 'high',
        'deprecated': None,
        'tags': [],
        'provenance': {'source_id': catalog_id, 'source_line': 1,
                      'source_url': 'https://github.com/public-apis/public-apis',
                      'source_section': 'MCP Servers', 'section_kind': 'mcp',
                      'raw': {}},
    }
    rec.update(overrides)
    return rec


def _bundle(apis=None, mcps=None, **overrides):
    apis = list(apis if apis is not None else [_api_record()])
    mcps = list(mcps if mcps is not None else [_mcp_record()])
    bundle = {
        'bundle_version': '2.0.0',
        'catalog_version': '1.0.0',
        'generated_at': '2026-12-26T00:00:00.000000Z',
        'bundle_checksum_sha256': STORE_CHECKSUM,
        'entry_count': len(apis) + len(mcps),
        'source': {'repository': 'MrSalimzadeh/public-apis', 'ref': 'test',
                   'commit': '0' * 40, 'source_url': 'https://github.com/public-apis/public-apis',
                   'snapshot_date': '2026-12-25', 'source_schema_version': '1.0',
                   'artifacts': {'api_inventory_sha256': '0' * 64, 'mcp_inventory_sha256': '0' * 64}},
        'categories': [],
        'apis': apis,
        'mcp_servers': mcps,
        'statistics': {'totals': {'records': len(apis) + len(mcps), 'categories': 0, 'api': len(apis), 'mcp': len(mcps)}},
    }
    bundle.update(overrides)
    return bundle


def _write_bundle(tmp, bundle):
    path = Path(tmp) / 'bundle.json'
    path.write_text(json.dumps(bundle, indent=2, ensure_ascii=False) + '\n')
    return path


class TestCommittedBundle(unittest.TestCase):
    """Old consumer reading the new committed catalog."""

    def test_committed_bundle_validates_with_zero_errors_and_zero_warnings(self):
        result = cc.validate_bundle(BUNDLE, expected_checksum=STORE_CHECKSUM)
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['warnings'], [])

    def test_committed_bundle_summary_counts(self):
        result = cc.validate_bundle(BUNDLE, expected_checksum=STORE_CHECKSUM)
        self.assertEqual(result['summary']['apis'], 2813)
        self.assertEqual(result['summary']['mcp_servers'], 106)


class TestOldNewConsumer(unittest.TestCase):
    def test_old_consumer_tolerates_new_optional_field_in_api_record(self):
        api = _api_record(tags=['a'], brand_new_field='x')
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(apis=[api])))
            self.assertEqual(result['errors'], [])
            self.assertTrue(any('brand_new_field' in w for w in result['warnings']))

    def test_old_consumer_tolerates_new_optional_field_in_mcp_record(self):
        mcp = _mcp_record(novel_field='y')
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(mcps=[mcp])))
            self.assertEqual(result['errors'], [])
            self.assertTrue(any('novel_field' in w for w in result['warnings']))

    def test_old_consumer_tolerates_deprecation_flag(self):
        api = _api_record(deprecated=True)
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(apis=[api])))
            self.assertEqual(result['errors'], [])

    def test_old_consumer_tolerates_unknown_auth_enum_value(self):
        api = _api_record(auth_class='oauth2')
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(apis=[api])))
            self.assertEqual(result['errors'], [])
            self.assertTrue(any('unknown auth_class' in w for w in result['warnings']))

    def test_old_consumer_tolerates_unknown_auth_mechanism_enum_value(self):
        api = _api_record(auth_mechanism='Bearer Token')
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(apis=[api])))
            self.assertEqual(result['errors'], [])
            self.assertTrue(any('unknown auth_mechanism' in w for w in result['warnings']))

    def test_old_consumer_tolerates_new_claimed_transport(self):
        mcp = _mcp_record(claimed_transports=['stdio', 'grpc'])
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(mcps=[mcp])))
            self.assertEqual(result['errors'], [])

    def test_old_consumer_tolerates_nullable_fields_null(self):
        api = _api_record(rate_limit=None, license=None, pricing_note=None,
                          endpoint_definition=None, homepage_url=None)
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(apis=[api])))
            self.assertEqual(result['errors'], [])

    def test_old_consumer_tolerates_missing_optional_fields(self):
        api = _api_record(tags=[])
        del api['deprecated']
        del api['confidence']
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(apis=[api])))
            # 'deprecated'/'confidence' are in API_REQUIRED — so this must be
            # a hard error (the committed bundle carries them).
            self.assertTrue(any('deprecated' in e for e in result['errors']))


class TestNewOldConsumer(unittest.TestCase):
    def test_new_consumer_accepts_older_known_schema_major(self):
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(bundle_version='1.0.0')))
            self.assertNotIn('unknown bundle schema major version', ' '.join(result['errors']))

    def test_new_consumer_rejects_unknown_schema_major(self):
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(bundle_version='7.0.0')))
            self.assertTrue(any('unknown bundle schema major version' in e for e in result['errors']))

    def test_new_consumer_rejects_missing_schema_version(self):
        bundle = _bundle()
        del bundle['bundle_version']
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, bundle))
            self.assertTrue(any('bundle_version' in e for e in result['errors']))


class TestEnumExpansionAndRemoval(unittest.TestCase):
    def test_enum_expansion_is_forward_compatible_warning_not_error(self):
        api = _api_record(execution_readiness='oauth2_executable')
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(apis=[api])))
            self.assertEqual(result['errors'], [])
            self.assertTrue(any('execution_readiness' in w for w in result['warnings']))

    def test_enum_narrowing_stale_value_is_forward_compat_warning(self):
        api = _api_record(execution_readiness='cat_only')
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(apis=[api])))
            self.assertTrue(any('execution_readiness' in w for w in result['warnings']))


class TestRequiredFieldRemoval(unittest.TestCase):
    def test_missing_required_api_field_is_hard_error(self):
        api = _api_record()
        del api['name']
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(apis=[api])))
            self.assertTrue(any('missing API required field' in e and 'name' in e for e in result['errors']))

    def test_missing_required_mcp_field_is_hard_error(self):
        mcp = _mcp_record()
        del mcp['mcp_compatible']
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(mcps=[mcp])))
            self.assertTrue(any('missing MCP required field' in e and 'mcp_compatible' in e
                                for e in result['errors']))

    def test_missing_required_top_level_field_is_hard_error(self):
        bundle = _bundle()
        del bundle['entry_count']
        bundle['statistics'].pop('totals')
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, bundle))
            self.assertTrue(any('entry_count' in e for e in result['errors']))


class TestIdentityAndDeprecation(unittest.TestCase):
    def test_same_name_and_url_with_different_ids_is_not_duplicate(self):
        a = _api_record(catalog_id='api-0001-a', name='Svc', docs_url='https://a.example.com/')
        b = _api_record(catalog_id='api-0002-b', name='Svc', docs_url='https://a.example.com/')
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(apis=[a, b])))
            self.assertFalse(any('duplicate' in e for e in result['errors']),
                             result['errors'])

    def test_catalog_id_collision_is_hard_error(self):
        a = _api_record(catalog_id='api-0001-a')
        b = _api_record(catalog_id='api-0001-a')
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(apis=[a, b])))
            self.assertTrue(any('duplicate catalog_id' in e for e in result['errors']))

    def test_record_removal_tolerated_by_consumer_summary(self):
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(apis=[])))
            self.assertEqual(result['summary']['apis'], 0)
            self.assertEqual(result['errors'], [])

    def test_deprecation_flag_surfaces(self):
        api = _api_record(deprecated=True)
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(apis=[api])))
            self.assertEqual(result['errors'], [])
            self.assertTrue(result['summary']['apis'] == 1)


class TestSeparationAndCounts(unittest.TestCase):
    def test_api_and_mcp_records_are_structurally_distinct(self):
        api = _api_record()
        mcp = _mcp_record()
        self.assertTrue(cc.is_api_record(api))
        self.assertFalse(cc.is_mcp_record(api))
        self.assertTrue(cc.is_mcp_record(mcp))
        self.assertFalse(cc.is_api_record(mcp))

    def test_api_mcp_namespace_collision_is_hard_error(self):
        api = _api_record(catalog_id='shared-id')
        mcp = _mcp_record(catalog_id='shared-id')
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(apis=[api], mcps=[mcp])))
            self.assertTrue(any('duplicate catalog_id' in e for e in result['errors']))

    def test_entry_count_mismatch_is_hard_error(self):
        bundle = _bundle()
        bundle['entry_count'] = 99
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, bundle))
            self.assertTrue(any('entry_count mismatch' in e for e in result['errors']))


class TestChecksumMismatch(unittest.TestCase):
    def test_checksum_mismatch_is_hard_error(self):
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle()), expected_checksum='wrong-checksum')
            self.assertTrue(any('checksum mismatch' in e for e in result['errors']))

    def test_missing_checksum_is_hard_error(self):
        bundle = _bundle()
        del bundle['bundle_checksum_sha256']
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, bundle))
            self.assertTrue(any('bundle_checksum_sha256' in e for e in result['errors']))

    def test_matching_checksum_passes(self):
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle()),
                                        expected_checksum=STORE_CHECKSUM)
            self.assertEqual(result['errors'], [])


class TestProvenanceAndInvalidData(unittest.TestCase):
    def test_missing_provenance_is_hard_error(self):
        api = _api_record()
        del api['provenance']
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(apis=[api])))
            self.assertTrue(any('provenance' in e for e in result['errors']))

    def test_incomplete_provenance_is_tolerated(self):
        api = _api_record(provenance={'source_id': 'api-0001-test'})
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(apis=[api])))
            self.assertEqual(result['errors'], [])

    def test_mcp_missing_provenance_is_hard_error(self):
        mcp = _mcp_record()
        del mcp['provenance']
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(mcps=[mcp])))
            self.assertTrue(any('provenance' in e for e in result['errors']))

    def test_unparseable_bundle_is_hard_error(self):
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / 'broken.json'
            path.write_text('{ not valid json')
            result = cc.validate_bundle(path)
            self.assertTrue(any('cannot parse' in e for e in result['errors']))

    def test_bundle_root_not_an_object_is_hard_error(self):
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / 'arr.json'
            path.write_text('[1,2,3]')
            result = cc.validate_bundle(path)
            self.assertTrue(any('not an object' in e for e in result['errors']))

    def test_record_not_an_object_is_hard_error(self):
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(apis=['not-a-record'], mcps=[{'name': 'M'}])))
            self.assertTrue(any('not an object' in e for e in result['errors']))

    def test_executable_readiness_requires_endpoint_definition(self):
        api = _api_record(execution_readiness='anonymous_executable', endpoint_definition=None)
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(apis=[api])))
            self.assertTrue(any('without endpoint definition' in e for e in result['errors']))

    def test_mcp_record_with_non_boolean_mcp_compatible_is_hard_error(self):
        mcp = _mcp_record(mcp_compatible='yes')
        with tempfile.TemporaryDirectory() as t:
            result = cc.validate_bundle(_write_bundle(t, _bundle(mcps=[mcp])))
            self.assertTrue(any('must be boolean' in e for e in result['errors']))


if __name__ == '__main__':
    unittest.main()
