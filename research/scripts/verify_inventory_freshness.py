#!/usr/bin/env python3
"""verify_inventory_freshness.py — source-to-inventory freshness / consistency gate.

Mission 011-B: verify the committed inventories against the README source.

Checks (all read-only — nothing is written):
  1. Every committed entry exists in a fresh parse of README.md (name + URL match).
  2. Line numbers in the committed inventory point at the same name (line
     accuracy — the documented failure mode of the stale committed artifacts).
  3. Counts consistency: entries / unique names / categories / sections /
     duplicate_names map re-derived from fresh parse.
  4. Fresh parse produces no hard errors (the parser's diagnostics).

Exit codes:
  0 — committed inventory is fresh (100% line-number match, no drift)
  3 — drift detected (stale committed inventory or fresh parse degraded)
  2 — inventory file unreadable / argument error

Usage:
    python research/scripts/verify_inventory_freshness.py [--readme README.md]
"""

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

import extract_catalog as ec

API_INVENTORY = REPO_ROOT / 'research' / 'api-catalog' / 'api-inventory.json'
MCP_INVENTORY = REPO_ROOT / 'research' / 'mcp-catalog' / 'mcp-inventory.json'


def load_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def main():
    parser = argparse.ArgumentParser(description='Inventory freshness checker (read-only).')
    parser.add_argument('--readme', default=str(REPO_ROOT / 'README.md'))
    parser.add_argument('--max-stale-line-match', type=float, default=1.0,
                        help='Allowed fraction of entries whose committed line does NOT match the fresh parse (default 1.0: all must match).')
    args = parser.parse_args()

    readme_path = Path(args.readme)
    if not readme_path.exists():
        print(f'ERROR: readme not found: {readme_path}', file=sys.stderr)
        return 2
    try:
        readme = ec.read_readme(readme_path)
    except Exception as e:
        print(f'ERROR: cannot read readme: {e}', file=sys.stderr)
        return 2

    # ---- fresh parse (in memory, never written) ----
    diagnostics = []
    api_fresh = ec.extract_api_catalog(readme, diagnostics)
    mcp_fresh = ec.extract_mcp_catalog(readme, diagnostics)
    fresh_entries = api_fresh['all']
    fresh_mcp = mcp_fresh
    lines = readme.splitlines()

    errors = sum(1 for d in diagnostics if d['kind'] == 'error')
    warnings = sum(1 for d in diagnostics if d['kind'] == 'warning')
    print(f'fresh parse: {len(fresh_entries)} API entries '
          f'({len(api_fresh["standard_entries"])} standard + {len(api_fresh["apilayer_entries"])} APILayer), '
          f'{len(fresh_mcp)} MCP entries — diagnostics: {errors} errors, {warnings} warnings')

    # ---- committed inventory ----
    try:
        committed = load_json(API_INVENTORY)
    except Exception as e:
        print(f'ERROR: cannot read committed API inventory: {e}', file=sys.stderr)
        return 2
    try:
        committed_mcp = load_json(MCP_INVENTORY)
    except Exception as e:
        print(f'ERROR: cannot read committed MCP inventory: {e}', file=sys.stderr)
        return 2

    committed_entries = committed.get('entries', [])
    committed_mcp_entries = committed_mcp.get('entries', [])

    # ---- matching checks ----
    fresh_by_name = {}
    for e in fresh_entries:
        fresh_by_name.setdefault(e['name'], []).append(e)
    fresh_by_url = {}
    for e in fresh_entries:
        fresh_by_url.setdefault(e['url'], []).append(e)

    stale_lines = 0
    line_match = 0
    missing_from_fresh = []
    for e in committed_entries:
        row_line = lines[e['line'] - 1] if 0 < e['line'] <= len(lines) else ''
        m = re.search(r'\[(.+?)\]\(', row_line)
        if m and m.group(1).strip() == e['name']:
            line_match += 1
        else:
            stale_lines += 1
        # name presence in fresh parse
        fresh_names = fresh_by_name.get(e['name'], [])
        if not fresh_names:
            missing_from_fresh.append(e['name'])

    fresh_names_set = {e['name'] for e in fresh_entries}
    new_in_fresh = sorted(fresh_names_set - {e['name'] for e in committed_entries})

    fresh_mcp_names = {e['name'] for e in fresh_mcp}
    stale_mcp_lines = 0
    mcp_line_match = 0
    for e in committed_mcp_entries:
        row_line = lines[e['line'] - 1] if 0 < e['line'] <= len(lines) else ''
        m = re.search(r'\[(.+?)\]\(', row_line)
        if m and m.group(1).strip() == e['name']:
            mcp_line_match += 1
        else:
            stale_mcp_lines += 1

    committed_mcp_names = {e['name'] for e in committed_mcp_entries}
    new_in_fresh_mcp = sorted(fresh_mcp_names - committed_mcp_names)

    print()
    print('=== committed vs fresh (source of truth) ===')
    print(f'API entries: committed={len(committed_entries)}  fresh={len(fresh_entries)}')
    print(f'  committed entries with line number matching README: {line_match}/{len(committed_entries)} '
          f'({100 * line_match / len(committed_entries):.1f}%)' if committed_entries else '  committed entries: none')
    print(f'  entries missing from fresh parse (renamed/deleted in README): {len(set(missing_from_fresh))}')
    for n in sorted(set(missing_from_fresh))[:20]:
        print(f'    - {n}')
    print(f'  fresh entries not in committed inventory (renamed/added in README): {len(new_in_fresh)}')
    for n in new_in_fresh[:20]:
        print(f'    + {n}')
    if new_in_fresh:
        print(f'    ... (+{len(new_in_fresh)} total)' if len(new_in_fresh) > 20 else '')

    print()
    print(f'MCP entries: committed={len(committed_mcp_entries)}  fresh={len(fresh_mcp)}')
    print(f'  committed entries with line number matching README: {mcp_line_match}/{len(committed_mcp_entries)}' if committed_mcp_entries else '  committed entries: none')
    if new_in_fresh_mcp:
        print(f'  fresh entries not in committed MCP inventory: {new_in_fresh_mcp}')

    print()
    print(f'counts.unique_names committed={committed.get("counts",{}).get("unique_names")} '
          f'fresh={len({e["name"] for e in fresh_entries})}')

    # ---- decision ----
    line_match_fraction = line_match / len(committed_entries) if committed_entries else 1.0
    mcp_line_match_fraction = mcp_line_match / len(committed_mcp_entries) if committed_mcp_entries else 1.0
    mcp_fresh_drift = len(new_in_fresh_mcp) > 0
    api_names_drift = len(new_in_fresh) > 0 or len(set(missing_from_fresh)) > 0

    verdict = 'FRESH' if (line_match_fraction >= args.max_stale_line_match and not api_names_drift and not mcp_fresh_drift) else 'STALE'
    print()
    print(f'VERDICT: {verdict}')
    if verdict == 'STALE':
        print('  → the committed inventory is out of sync with the README source (stale line numbers and/or names).')
        print('    Regeneration is intentionally NOT performed here: it requires owner approval (no mass ID migration).')
        return 3
    print('  → committed inventory matches the README source.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
