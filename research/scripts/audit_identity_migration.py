#!/usr/bin/env python3
"""audit_identity_migration.py — read-only identity/migration audit.

Mission 015. Reconciles the committed inventory against a fresh parse of the
README source and produces a structured audit report:

  - unchanged records (same name + url + same ID)
  - remapped records (same name + url, positional ID shifted)
  - renamed records (same name, URL changed)
  - deleted records (committed but not in fresh parse)
  - new records (fresh parse, not committed)
  - ambiguous (name matches but URL conflicts; name matches but multiple
    candidates match URL — the ambiguous-matching cases)
  - duplicate-name / duplicate-URL groups
  - line-number match accounting

Usage: python research/scripts/audit_identity_migration.py [--json]
      (exit 0; results are diagnostics, not a verdict)
"""

import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

import extract_catalog as ec


def main():
    readme_path = REPO_ROOT / 'README.md'
    readme = readme_path.read_text(encoding='utf-8')

    diag = []
    fresh_data = ec.extract_api_catalog(readme, diag)
    fresh_entries = ec.build_ids(fresh_data['all'], 'api')

    committed = json.loads((REPO_ROOT / 'research' / 'api-catalog' / 'api-inventory.json').read_text())
    committed_entries = committed['entries']

    fresh_by_url = {}
    for e in fresh_entries:
        fresh_by_url.setdefault(e['url'], []).append(e)
    fresh_names = {e['name'] for e in fresh_entries}
    committed_names = {e['name'] for e in committed_entries}

    unchanged = 0
    remapped = []
    renamed_url = []
    deleted = []
    ambiguous = []

    for e in committed_entries:
        candidates = fresh_by_url.get(e['url'], [])
        by_name = [c for c in candidates if c['name'] == e['name']]
        if by_name:
            match = by_name[0]
            if match['id'] == e['id']:
                unchanged += 1
            else:
                remapped.append({'name': e['name'], 'url': e['url'],
                                'committed_id': e['id'], 'fresh_id': match['id']})
        else:
            # try name-only matching for URL-change / rename detection
            by_name_only = [c for c in fresh_entries if c['name'] == e['name']]
            if by_name_only:
                renamed_url.append({'name': e['name'],
                                    'committed_url': e['url'],
                                    'fresh_urls': [c['url'] for c in by_name_only]})
            else:
                deleted.append({'name': e['name'], 'url': e['url'],
                                'committed_id': e['id']})
        # ambiguous: name matches but multiple distinct URLs appear for that name
        if len({c['url'] for c in fresh_by_url.get(e['url'], [])}) > 1:
            ambiguous.append(e['name'])

    # "New" = fresh-parse entries whose name does not exist in the committed
    # inventory at all. (Positional IDs shift across the whole remapped set —
    # that is NOT new records.)
    new_ids = [e for e in fresh_entries if e['name'] not in committed_names]

    # Human-classification: a "rename" pair = a deleted record whose name is
    # a prefix/substring-match of a fresh record (e.g. "The Color API" ->
    # "The Color"). This is a REPORTING classification, not a mechanical
    # proof — the two are distinct identities unless the owner confirms the
    # intent. Mechanical partitions (unchanged/remapped/deleted/new) above
    # are NOT — those are exact.
    deleted_names = {d['name'] for d in deleted}
    renamed_pairs = []
    for d in deleted:
        for e in new_ids:
            dn = d['name'].lower()
            en = e['name'].lower()
            # rename if one name is a prefix of the other with the remainder
            # being an API/label word (e.g. "API", empty)
            if dn.endswith(' api') and en == dn[:-4] or en.endswith(' api') and dn == en[:-4]:
                renamed_pairs.append({'committed_name': d['name'], 'fresh_name': e['name'],
                                      'committed_url': d['url'], 'fresh_url': e['url'],
                                      'committed_id': d.get('committed_id')})
            elif dn.replace(' api', '').strip() == en.replace(' api', '').strip():
                renamed_pairs.append({'committed_name': d['name'], 'fresh_name': e['name'],
                                      'committed_url': d['url'], 'fresh_url': e['url'],
                                      'committed_id': d.get('committed_id')})

    line_match = 0
    for e in committed_entries:
        row_line = readme.splitlines()[e['line'] - 1] if 0 < e['line'] <= len(readme.splitlines()) else ''
        m = re.search(r'\[(.+?)\]\(', row_line)
        if m and m.group(1).strip() == e['name']:
            line_match += 1

    dup_name_groups = {}
    for e in committed_entries:
        dup_name_groups.setdefault(e['name'], 0)
        dup_name_groups[e['name']] += 1
    dup_names = {n: c for n, c in dup_name_groups.items() if c > 1}

    dup_url_groups = {}
    for e in committed_entries:
        dup_url_groups.setdefault(e['url'], 0)
        dup_url_groups[e['url']] += 1
    dup_urls = {u: c for u, c in dup_url_groups.items() if c > 1}

    report = {
        'committed_entries': len(committed_entries),
        'fresh_entries': len(fresh_entries),
        'unchanged_ids': unchanged,
        'remapped_ids': remapped,
        'renamed_url_records': renamed_url,
        'renamed_pairs_human_classification': renamed_pairs,
        'deleted_records': deleted,
        'new_records': new_ids,
        'ambiguous_name_multi_urls': sorted(set(ambiguous)),
        'duplicate_name_groups': dup_names,
        'duplicate_url_groups': dup_urls,
        'line_match': line_match,
        'line_match_fraction': line_match / len(committed_entries) if committed_entries else 0.0,
        'fresh_parse_errors': sum(1 for d in diag if d['kind'] == 'error'),
        'fresh_parse_warnings': sum(1 for d in diag if d['kind'] == 'warning'),
    }

    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
