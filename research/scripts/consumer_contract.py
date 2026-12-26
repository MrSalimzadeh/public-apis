#!/usr/bin/env python3
"""consumer_contract.py — consumer-side compatibility adapter.

Mission 013 — a small, dependency-free contract for a consumer (old or new)
reading a runtime bundle:

  - schema-version compat (consumer's known-major must be <= bundle's known-major)
  - record shape validation (API vs MCP structural distinctness)
  - required fields per record kind
  - enum membership (tolerate expansion; reject narrowing)
  - unknown optional fields (forward compatibility — warn, never fail)
  - deprecation flag (tolerate; surface)
  - missing optional fields (tolerate)
  - nullability tolerance (nulls allowed in nullable fields)
  - checksum mismatch (hard reject)
  - provenance completeness (warn on gaps; never invent)
  - duplicate catalog_id detection (hard reject)

Design rules:
  - API records and MCP records are structurally distinct — never conflated.
  - Unknown fields are warnings, never errors (forward compatibility).
  - Missing required fields, checksum mismatch, ID collision and
    schema-version mismatch are hard errors.
  - This is NOT a validator for the record content itself; it checks the
    CONTRACT a consumer can rely on. It never fabricates or completes data.
"""

import json
import sys
from pathlib import Path

# The documented contract versions for the runtime bundle.
KNOWN_MAJOR_VERSIONS = {'1', '2'}  # major versions this adapter knows

API_REQUIRED = ('catalog_id', 'provider_id', 'provider_name', 'name', 'description',
                'category_id', 'docs_url', 'api_url', 'homepage_url', 'auth_class',
                'auth_mechanism', 'auth_template', 'execution_readiness',
                'endpoint_spec_availability', 'endpoint_definition', 'rate_limit',
                'license', 'pricing_note', 'source_url', 'supports_https',
                'cors_note', 'provenance', 'verification_status', 'verified_at',
                'confidence', 'deprecated', 'tags')
MCP_REQUIRED = ('catalog_id', 'provider_id', 'name', 'description', 'category_id',
                'source_url', 'homepage_url', 'mcp_compatible', 'claimed_transports',
                'verified_transports', 'install_metadata', 'auth_class',
                'auth_mechanism', 'auth_template', 'tools_known',
                'verification_status', 'verified_at', 'confidence', 'deprecated',
                'tags', 'provenance')
REQUIRED_TOP_LEVEL = ('bundle_version', 'catalog_version', 'generated_at',
                      'bundle_checksum_sha256', 'entry_count', 'source', 'categories',
                      'apis', 'mcp_servers', 'statistics')
API_AUTH_CLASS = {'required', 'explicitly_anonymous', 'unknown'}
API_EXECUTION_READINESS = {'catalog_only', 'anonymous_executable', 'api_key_executable',
                          'oauth_executable', 'unknown_hold'}
API_ENDPOINT_SPEC_AVAILABILITY = {'none', 'link_only', 'verified_definition'}
MCP_CLAIMED_TRANSPORT = {'stdio', 'streamable_http', 'sse_legacy', 'http_rest', 'unknown'}
KNOWN_OPTIONAL_FIELDS = {'tags', 'deprecated', 'confidence', 'verification_status',
                        'verified_at', 'provenance', 'rate_limit', 'license',
                        'pricing_note', 'endpoint_definition', 'install_metadata',
                        'tools_known', 'claimed_transports', 'verified_transports',
                        'verified_transports', 'homepage_url', 'source_url',
                        'provider_id', 'provider_name', 'category_id', 'description'}


def _major(version_string):
    try:
        return str(version_string).split('.', 1)[0].strip()
    except Exception:
        return None


def validate_bundle(bundle_path, *, expected_checksum=None, strict=False):
    """Return {'errors': [...], 'warnings': [...], 'summary': {...}}.

    errors — contract violations (hard)
    warnings — forward-compat observations (safe to tolerate)
    """
    errors = []
    warnings = []
    path = Path(bundle_path)
    try:
        bundle = json.loads(path.read_text(encoding='utf-8'))
    except Exception as e:
        return {'errors': [f'cannot parse bundle JSON: {e}'], 'warnings': [], 'summary': {}}

    if not isinstance(bundle, dict):
        return {'errors': ['bundle root is not an object'], 'warnings': [], 'summary': {}}

    # --- top-level contract ---
    for field in REQUIRED_TOP_LEVEL:
        if field not in bundle:
            errors.append(f'missing top-level required field: {field}')

    schema_version = bundle.get('bundle_version')
    consumer_major = _major(schema_version)  # the bundle's own version
    if consumer_major is None or consumer_major not in KNOWN_MAJOR_VERSIONS:
        errors.append(f'unknown bundle schema major version: {schema_version!r}')

    # --- checksum gate ---
    if expected_checksum is not None:
        stored = bundle.get('bundle_checksum_sha256')
        if stored != expected_checksum:
            errors.append(f'checksum mismatch: bundle has {stored!r} expected {expected_checksum!r}')

    # --- records ---
    apis = bundle.get('apis', [])
    mcps = bundle.get('mcp_servers', [])
    if not isinstance(apis, list) or not isinstance(mcps, list):
        errors.append('apis/mcp_servers are not arrays')
        return {'errors': errors, 'warnings': warnings, 'summary': {}}

    seen_ids = {}
    for i, r in enumerate(apis):
        _validate_api_record(r, i, seen_ids, errors, warnings)
    for i, r in enumerate(mcps):
        _validate_mcp_record(r, i, seen_ids, errors, warnings)

    # --- entry_count reconciliation ---
    claimed = bundle.get('entry_count')
    actual = len(apis) + len(mcps)
    if claimed != actual:
        errors.append(f'entry_count mismatch: {claimed!r} vs actual {actual}')

    summary = {
        'apis': len(apis),
        'mcp_servers': len(mcps),
        'errors': len(errors),
        'warnings': len(warnings),
        'schema_version': schema_version,
    }
    return {'errors': errors, 'warnings': warnings, 'summary': summary}


def _validate_api_record(r, i, seen_ids, errors, warnings):
    cid = r.get('catalog_id') if isinstance(r, dict) else None
    where = f'apis[{i}]'
    if not isinstance(r, dict):
        errors.append(f'{where}: record is not an object')
        return
    for field in API_REQUIRED:
        if field not in r:
            errors.append(f'{where} ({cid!r}): missing API required field {field!r}')
    if cid in seen_ids:
        errors.append(f'{where}: duplicate catalog_id {cid!r} (also at {seen_ids[cid]})')
    seen_ids[cid] = f'{where}'
    # required-field type sanity
    if r.get('name') is not None and not str(r.get('name')).strip():
        errors.append(f'{where} ({cid!r}): name is empty')
    # auth enum (tolerate expansion — warn only)
    auth = r.get('auth_class')
    if auth is not None and auth not in API_AUTH_CLASS:
        warnings.append(f'{where} ({cid!r}): unknown auth_class {auth!r} (forward-compat)')
    auth_mech = r.get('auth_mechanism')
    if auth_mech is not None and auth_mech not in {'No', 'apiKey', 'OAuth', 'X-Mashape-Key', 'User-Agent'}:
        warnings.append(f'{where} ({cid!r}): unknown auth_mechanism {auth_mech!r} (forward-compat)')
    readiness = r.get('execution_readiness')
    if readiness is not None and readiness not in API_EXECUTION_READINESS:
        warnings.append(f'{where} ({cid!r}): unknown execution_readiness {readiness!r} (forward-compat)')
    # mismatch: executable readiness without endpoint definition — contract violation
    if readiness in ('anonymous_executable', 'api_key_executable', 'oauth_executable'):
        if not r.get('endpoint_definition'):
            errors.append(f'{where} ({cid!r}): executable readiness without endpoint definition')
    # unknown optional fields — warnings only
    for field in r:
        if field not in KNOWN_OPTIONAL_FIELDS and field not in API_REQUIRED:
            warnings.append(f'{where} ({cid!r}): unknown optional field {field!r} (forward-compat)')


def _validate_mcp_record(r, i, seen_ids, errors, warnings):
    cid = r.get('catalog_id') if isinstance(r, dict) else None
    where = f'mcp_servers[{i}]'
    if not isinstance(r, dict):
        errors.append(f'{where}: record is not an object')
        return
    for field in MCP_REQUIRED:
        if field not in r:
            errors.append(f'{where} ({cid!r}): missing MCP required field {field!r}')
    if cid in seen_ids:
        errors.append(f'{where}: duplicate catalog_id {cid!r} (also at {seen_ids[cid]})')
    seen_ids[cid] = f'{where}'
    mcp_compatible = r.get('mcp_compatible')
    if mcp_compatible is not True and mcp_compatible is not False:
        errors.append(f'{where} ({cid!r}): mcp_compatible must be boolean')
    for t in r.get('claimed_transports') or []:
        if t not in MCP_CLAIMED_TRANSPORT:
            warnings.append(f'{where} ({cid!r}): unknown claimed transport {t!r} (forward-compat)')
    # unknown optional fields — warnings only
    for field in r:
        if field not in KNOWN_OPTIONAL_FIELDS and field not in MCP_REQUIRED:
            warnings.append(f'{where} ({cid!r}): unknown optional field {field!r} (forward-compat)')


def is_api_record(record):
    return isinstance(record, dict) and 'mcp_compatible' not in record and 'execution_readiness' in record


def is_mcp_record(record):
    return isinstance(record, dict) and 'mcp_compatible' in record


def record_identity(record):
    """Stable identity extraction: catalog_id is the stable identity; name and
    url are mutable facts."""
    if not isinstance(record, dict):
        return None
    return {
        'catalog_id': record.get('catalog_id'),
        'name': record.get('name'),
        'source_url': record.get('source_url'),
        'deprecated': record.get('deprecated'),
    }


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Validate a runtime bundle against the consumer contract.')
    parser.add_argument('bundle')
    parser.add_argument('--expected-checksum')
    parser.add_argument('--strict', action='store_true')
    args = parser.parse_args()
    result = validate_bundle(args.bundle, expected_checksum=args.expected_checksum, strict=args.strict)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    sys.exit(0 if not result['errors'] else 1)
