#!/usr/bin/env python3
"""
Extract the full API catalog from README.md into structured JSON/CSV.

Usage:
    python research/scripts/extract_catalog.py <README.md>

Outputs (defaults to files under research/):
    research/api-catalog/api-inventory.json
    research/api-catalog/api-inventory.csv
    research/mcp-catalog/mcp-inventory.json
    research/mcp-catalog/mcp-inventory.csv
    research/api-catalog/verification-status.json

This script is READ-ONLY with respect to the repository contents. It only reads
README.md and writes research artifacts. It does not access the network.
"""
import csv
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

try:
    from atomic_write import atomic_write_text, atomic_write_json
except ImportError:  # when imported as a module from a different cwd
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from atomic_write import atomic_write_text, atomic_write_json

LINK_RE = re.compile(r'\[(.+?)\]\((.+?)\)')

# --- diagnostics --------------------------------------------------------------
# A structured, machine-readable diagnostic list is collected during parsing.
# Each item is a dict: {'line': int|None, 'kind': 'warning'|'error', 'message': str}
# kind='error'   -> the row could not be parsed as a valid record; it is skipped
# kind='warning' -> the row was recovered with caveats (e.g. missing index heading)
# Parsers are set up so that silence is the exception, not the rule.

def _diag(diagnostics, line, kind, message):
    if diagnostics is not None:
        diagnostics.append({'line': line, 'kind': kind, 'message': message})


def _full_line_number(readme, slice_start, slice_index):
    """Line number in the ORIGINAL readme for the slice row at slice_index (0-based).

    slice_start is the character offset of the first line of the slice within the readme.
    Returns the 1-based line number of the slice row, i.e. the position in the source
    document — never a slice-relative index.
    """
    return readme.count('\n', 0, slice_start) + 1 + slice_index


def _section_line_range(readme, start_marker, end_marker):
    """Return (start_line_1based, end_line_1based_exclusive) for an ascii-marker section.

    Each marker must be found in the readme; returns None if either is missing.
    """
    s = readme.find(start_marker)
    if s == -1:
        return None
    e = readme.find(end_marker, s)
    if e == -1:
        e = len(readme)
    start_line = readme.count('\n', 0, s) + 1
    end_line = readme.count('\n', 0, e) + 1
    return start_line, end_line

# --- Source reading -----------------------------------------------------------

def read_readme(path: Path):
    return path.read_text(encoding='utf-8')


def split_sections(readme: str):
    """Split README into the structural sections we care about.

    All section boundaries are returned relative to the ORIGINAL readme.
    The optional api_layer slice is positioned by marker search on the
    original text (never on a re-sliced copy), so slice offsets never
    leak into reported line numbers.
    """
    mcp_start = readme.find('## MCP Servers')
    mcp_end = readme.find('## Learn more about Public APIs')
    index_start = readme.find('## Index')
    license_start = readme.find('## License')
    return {
        'mcp': readme[mcp_start:mcp_end] if mcp_start != -1 and mcp_end != -1 else '',
        'mcp_start': mcp_start,
        'index': readme[index_start:license_start] if index_start != -1 and license_start != -1 else '',
        'index_start': index_start,
        'api_layer': readme[readme.find('### APILayer APIs'):mcp_start] if '### APILayer APIs' in readme else '',
        'api_layer_start': readme.find('### APILayer APIs'),
    }


# --- Row-level parsing --------------------------------------------------------

def split_row(line):
    """Split a Markdown table row into stripped segments (no leading/trailing pipe).

    Handling rules (all documented here; see Mission 010):
    - The row must start with '|' — anything else is unparseable (returns None).
    - Pipes inside inline code spans (`...`) are literal, not delimiters.
    - Pipes preceded by a backslash (\\|) are literal, not delimiters — they are
      unescaped in the result (\\| -> |).
    - Trailing empty cells are dropped (`` | API | ... |`` is the common
      trailing-pipe-after-5-columns pattern).
    - Leading empty cell after the opening pipe is dropped.
    """
    if not line.startswith('|'):
        return None
    segments = []
    cur = []
    in_code = False
    i = 0
    while i < len(line):
        ch = line[i]
        if ch == '\\':
            # Run of backslashes. An odd run ending before a pipe escapes it:
            # the pair(s) of backslashes collapse to literal backslashes and the
            # pipe becomes a literal character inside the cell.
            run = 1
            k = i + 1
            while k < len(line) and line[k] == '\\':
                run += 1
                k += 1
            if k < len(line) and line[k] == '|' and run % 2 == 1:
                cur.append('\\' * ((run - 1) // 2))
                cur.append('|')
                i = k + 1
                continue
            if run % 2 == 0:
                cur.append('\\' * (run // 2))
                i = k
                continue
            # Odd run without a pipe after it: backslash stays literal
            cur.append('\\' * run)
            i = k
            continue
        if ch == '`':
            in_code = not in_code
            cur.append(ch)
            i += 1
            continue
        if ch == '|' and not in_code:
            segments.append(''.join(cur).strip())
            cur = []
            i += 1
            continue
        cur.append(ch)
        i += 1
    segments.append(''.join(cur).strip())
    # Leading empty cell after the opening pipe is dropped
    if segments and segments[0] == '':
        segments = segments[1:]
    # Drop trailing empty cells (trailing-pipe-after-5-columns pattern)
    while segments and segments[-1] == '':
        segments = segments[:-1]
    return segments


def clean_field(value):
    """Normalize a README cell value: trim whitespace and strip surrounding
    backticks. The raw source value is preserved separately in the *_raw fields.
    Returns ``None`` for empty/missing values (never fabricates data)."""
    if value is None:
        return None
    v = str(value).strip()
    if v == '':
        return None
    cleaned = re.sub(r'`', '', v).strip()
    # A value that was only backticks (or backticks + whitespace) has no
    # content — it must not leak through as an empty string.
    return cleaned if cleaned else None

def parse_api_row(line, line_number, category, section_kind, diagnostics=None):
    segments = split_row(line)
    if segments is None:
        _diag(diagnostics, line_number, 'error', 'row does not start with a pipe — unparseable')
        return None
    # Column count is structural: standard rows must have exactly 5 cells,
    # apilayer must have exactly 3. Missing or extra columns are reported
    # instead of silently accepted.
    expected_cols = 3 if section_kind == 'apilayer' else 5
    if len(segments) < expected_cols:
        _diag(diagnostics, line_number, 'error',
              f'row has {len(segments)} cells; expected {expected_cols} — skipped')
        return None
    if len(segments) > expected_cols:
        _diag(diagnostics, line_number, 'warning',
              f'row has {len(segments)} cells; expected {expected_cols} — extra cells ignored')
        segments = segments[:expected_cols]

    if section_kind == 'apilayer':
        # API | Description | Call this API
        raw_title, description, call_this_api = segments[0], segments[1], segments[2]
        title_match = LINK_RE.match(raw_title)
        if not title_match:
            _diag(diagnostics, line_number, 'error',
                  'apilayer row name is not a markdown link — skipped')
            return None
        name = title_match.group(1).strip()
        url = title_match.group(2).strip()
        # Validate frame: empty name/url must not be silently accepted
        if not name:
            _diag(diagnostics, line_number, 'error', 'apilayer row has empty name — skipped')
            return None
        if not url or not re.match(r'^https?://', url):
            _diag(diagnostics, line_number, 'warning',
                  f'apilayer row url does not look like http(s): {url!r} — kept for diagnostics, skipped downstream')
        link_url = call_this_api if '](' in call_this_api else None
        api = {
            'name': name,
            'url': url if re.match(r'^https?://', url) else '',
            'description': description.strip(),
            'auth': None,
            'https': None,
            'cors': None,
            'call_this_api_url': link_url,
            'section': 'APILayer APIs',
            'line': line_number,
            'category': category,
            'auth_raw': None,
            'https_raw': None,
            'cors_raw': None,
        }
        return api
    # Standard API row: API | Description | Auth | HTTPS | CORS
    raw_title, description, auth, https, cors = segments[:5]
    title_match = LINK_RE.match(raw_title)
    if not title_match:
        _diag(diagnostics, line_number, 'error',
              'standard row name is not a markdown link — skipped')
        return None
    name = title_match.group(1).strip()
    url = title_match.group(2).strip()
    if not name:
        _diag(diagnostics, line_number, 'error', 'standard row has empty name — skipped')
        return None
    if not url or not re.match(r'^https?://', url):
        _diag(diagnostics, line_number, 'warning',
              f'standard row url does not look like http(s): {url!r} — kept for diagnostics, skipped downstream')
        url = ''
    api = {
        'name': name,
        'url': url,
        'description': description.strip(),
        'auth': clean_field(auth),
        'https': clean_field(https),
        'cors': clean_field(cors),
        'section': category,
        'category': category,
        'line': line_number,
        'auth_raw': auth.strip(),
        'https_raw': https.strip(),
        'cors_raw': cors.strip(),
    }
    return api


def parse_mcp_row(line, line_number, diagnostics=None):
    segments = split_row(line)
    if segments is None:
        _diag(diagnostics, line_number, 'error', 'row does not start with a pipe — unparseable')
        return None
    expected_cols = 5
    if len(segments) < expected_cols:
        _diag(diagnostics, line_number, 'error',
              f'row has {len(segments)} cells; expected {expected_cols} — skipped')
        return None
    if len(segments) > expected_cols:
        _diag(diagnostics, line_number, 'warning',
              f'row has {len(segments)} cells; expected {expected_cols} — extra cells ignored')
        segments = segments[:expected_cols]
    raw_title, description, auth, transport, install = segments
    title_match = LINK_RE.match(raw_title)
    if not title_match:
        _diag(diagnostics, line_number, 'error', 'MCP row name is not a markdown link — skipped')
        return None
    name = title_match.group(1).strip()
    url = title_match.group(2).strip()
    if not name:
        _diag(diagnostics, line_number, 'error', 'MCP row has empty name — skipped')
        return None
    if not url or not re.match(r'^https?://', url):
        _diag(diagnostics, line_number, 'warning',
              f'MCP row url does not look like http(s): {url!r} — kept for diagnostics, skipped downstream')
        url = ''
    install_links = LINK_RE.findall(install)
    install_urls = [u for _, u in install_links]
    return {
        'name': name,
        'url': url,
        'description': description.strip(),
        'auth': clean_field(auth),
        'transport': clean_field(transport),
        'install': install.strip(),
        'install_urls': install_urls,
        'line': line_number,
    }


# --- Categories -----------------------------------------------------------------

def extract_api_catalog(readme: str, diagnostics=None):
    sections = split_sections(readme)
    index_text = sections['index']

    # Parse the Index list (names in order)
    index_entries = []
    in_index = False
    for line in readme.splitlines():
        if line.strip() == '## Index':
            in_index = True
            continue
        if in_index:
            if line.startswith('### '):
                in_index = False  # leaving index section (index list is above categories)
                break
            m = re.match(r'\*\s\[(.+?)\]\(#(.+?)\)', line.strip())
            if m:
                index_entries.append({'name': m.group(1), 'anchor': m.group(2)})

    # Section boundaries: standard parse covers every ### section except
    # APILayer. We skip any line whose 1-based number falls in the APILayer
    # marker range to prevent double-counting or cross-section mis-classification.
    apilayer_start = readme.find('### APILayer APIs')
    apilayer_end = readme.find('## MCP Servers')
    apilayer_start_line = readme.count('\n', 0, apilayer_start) + 1 if apilayer_start != -1 else None
    apilayer_end_line = readme.count('\n', 0, apilayer_end) + 1 if apilayer_end != -1 else None

    current_category = None
    entries = []
    for i, line in enumerate(readme.splitlines()):
        line_no = i + 1
        stripped = line.strip()
        if stripped.startswith('### '):
            current_category = stripped[4:].strip()
            continue
        if stripped.startswith('## '):
            # Any other top-level heading resets the category
            current_category = None
            continue
        if current_category is None:
            continue
        # Skip the APILayer region entirely (parsed separately below)
        if apilayer_start_line is not None and apilayer_end_line is not None:
            if apilayer_start_line <= line_no < apilayer_end_line:
                continue
        if not (stripped.startswith('| ') and not stripped.startswith('|:---')):
            continue
        if stripped.lower().startswith('| api'):
            continue
        row = parse_api_row(line, line_no, current_category, 'standard', diagnostics)
        if row and row['name'] and row.get('url', '').startswith('http'):
            entries.append(row)

    # Parse APILayer section separately (3-column format) using original
    # README line numbers.
    all_lines = readme.splitlines()
    apilayer_start_idx = readme.count('\n', 0, apilayer_start) if apilayer_start != -1 else -1
    apilayer_end_idx = readme.count('\n', 0, apilayer_end) if apilayer_end != -1 else -1
    apilayer_entries = []
    if apilayer_start_idx != -1 and apilayer_end_idx != -1:
        for i in range(apilayer_start_idx, apilayer_end_idx):
            line = all_lines[i]
            stripped = line.strip()
            if not stripped.startswith('| ') or stripped.startswith('|:---') or stripped.lower().startswith('| api'):
                continue
            row = parse_api_row(line, i + 1, 'APILayer APIs', 'apilayer', diagnostics)
            if row and row['name'] and row.get('url', '').startswith('http'):
                apilayer_entries.append(row)

    # Remove any APILayer rows that the standard parse may have double-counted
    entries = [r for r in entries if r['section'] != 'APILayer APIs']

    all_api_entries = apilayer_entries + entries

    return {
        'index_entries': index_entries,
        'apilayer_entries': apilayer_entries,
        'standard_entries': entries,
        'all': all_api_entries,
    }


def extract_mcp_catalog(readme: str, diagnostics=None):
    sections = split_sections(readme)
    mcp_start = sections.get('mcp_start', -1)
    if mcp_start == -1:
        _diag(diagnostics, None, 'error', 'MCP section marker not found — 0 MCP entries')
        return []
    mcp_lines = readme.splitlines()
    mcp_start_idx = readme.count('\n', 0, mcp_start)
    learn_more = readme.find('## Learn more about Public APIs', mcp_start)
    mcp_end_idx = readme.count('\n', 0, learn_more) if learn_more != -1 else len(mcp_lines)
    entries = []
    for i in range(mcp_start_idx, mcp_end_idx):
        line = mcp_lines[i]
        stripped = line.strip()
        if not stripped.startswith('| '):
            continue
        if stripped.startswith('|:---'):
            continue
        if stripped.lower().startswith('| name'):
            continue
        row = parse_mcp_row(line, i + 1, diagnostics)
        if row and row['name'] and row['url'].startswith('http'):
            entries.append(row)
    return entries


# --- IDs and stats --------------------------------------------------------------

def build_ids(entries, prefix, diagnostics=None):
    seen = {}
    id_by_name = {}
    for idx, e in enumerate(entries):
        slug = re.sub(r'[^a-z0-9]+', '-', e['name'].lower()).strip('-')
        key = (e['name'], e.get('url', ''))
        if key in seen:
            seen[key] += 1
            slug = f"{slug}-{seen[key]}"
        else:
            seen[key] = 1
        e['id'] = f"{prefix}-{idx + 1:04d}-{slug}"
        id_by_name[e['name']] = e['id']
    return entries


def main():
    readme_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('README.md')
    out_dir = Path('research')
    readme = read_readme(readme_path)

    diagnostics = []
    api_data = extract_api_catalog(readme, diagnostics)
    mcp_entries = extract_mcp_catalog(readme, diagnostics)

    api_entries = api_data['all']
    build_ids(api_entries, 'api', diagnostics)
    build_ids(mcp_entries, 'mcp', diagnostics)

    # --- fail fast on hard errors: no partial publication -------------------
    # A hard error means rows were dropped (or the source is unusable). We must
    # not write inventories that look valid but are silently not
    # complete — do not overwrite the committed artifacts.
    errors = sum(1 for d in diagnostics if d['kind'] == 'error')
    if errors:
        errors_diag = [d for d in diagnostics if d['kind'] == 'error']
        warnings = sum(1 for d in diagnostics if d['kind'] == 'warning')
        print(f'ERROR: {errors} hard error(s) during extraction — no artifacts written', file=sys.stderr)
        for d in errors_diag[:10]:
            print(f"  line {d.get('line')}: [{d['kind']}] {d['message']}", file=sys.stderr)
        print(f'Diagnostics: {errors} errors, {warnings} warnings', file=sys.stderr)
        sys.exit(2)

    # --- JSON: API inventory --------------------------------------------------
    api_inventory = {
        'schema_version': '1.0',
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'source': 'README.md',
        'source_url': 'https://github.com/public-apis/public-apis',
        'counts': {
            'total_entries': len(api_entries),
            'apilayer_featured': len(api_data['apilayer_entries']),
            'main_categories': len({e['category'] for e in api_data['standard_entries']}),
            'index_categories': len(api_data['index_entries']),
            'unique_names': len({e['name'] for e in api_entries}),
        },
        'categories': [],
        'entries': api_entries,
    }

    # Per-category breakdown
    cat_map = {}
    for e in api_data['standard_entries']:
        cat_map.setdefault(e['category'], []).append(e)
    for cat, rows in cat_map.items():
        api_inventory['categories'].append({
            'name': cat,
            'entry_count': len(rows),
            'unique_names': len({r['name'] for r in rows}),
            'auth_values': sorted({r['auth'] for r in rows}),
            'https_values': sorted({r['https'] for r in rows}),
            'cors_values': sorted({r['cors'] for r in rows}),
        })

    api_inventory['categories'].sort(key=lambda c: c['name'])

    # Duplicate names across categories
    name_counts = {}
    for e in api_entries:
        name_counts.setdefault(e['name'], 0)
        name_counts[e['name']] += 1
    api_inventory['duplicate_names'] = {n: c for n, c in name_counts.items() if c > 1}

    out_api_json = out_dir / 'api-catalog' / 'api-inventory.json'
    out_api_json.parent.mkdir(parents=True, exist_ok=True)
    # atomic JSON write (read-after-write never exposes a partial file)
    atomic_write_json(out_api_json, api_inventory, indent=2, ensure_ascii=False)

    # --- CSV: API inventory ----------------------------------------------------
    # Built in memory then written atomically (never partially-written).
    import io
    out_api_csv = out_dir / 'api-catalog' / 'api-inventory.csv'
    api_csv_buf = io.StringIO()
    writer = csv.DictWriter(api_csv_buf, fieldnames=[
        'id', 'name', 'url', 'description', 'section', 'category',
        'auth', 'https', 'cors', 'line',
    ], quoting=csv.QUOTE_MINIMAL, lineterminator='\n')
    writer.writeheader()
    for e in api_entries:
        writer.writerow({
            'id': e['id'],
            'name': e['name'],
            'url': e['url'],
            'description': e['description'],
            'section': e['section'],
            'category': e['category'],
            'auth': e['auth'] or '',
            'https': e['https'] or '',
            'cors': e['cors'] or '',
            'line': e['line'],
        })
    atomic_write_text(out_api_csv, api_csv_buf.getvalue())

    # --- JSON: MCP inventory ---------------------------------------------------
    mcp_inventory = {
        'schema_version': '1.0',
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'source': 'README.md',
        'source_url': 'https://github.com/public-apis/public-apis',
        'count': len(mcp_entries),
        'entries': mcp_entries,
    }
    out_mcp_json = out_dir / 'mcp-catalog' / 'mcp-inventory.json'
    out_mcp_json.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(out_mcp_json, mcp_inventory, indent=2, ensure_ascii=False)

    # --- CSV: MCP inventory ----------------------------------------------------
    out_mcp_csv = out_dir / 'mcp-catalog' / 'mcp-inventory.csv'
    mcp_csv_buf = io.StringIO()
    writer = csv.DictWriter(mcp_csv_buf, fieldnames=[
        'id', 'name', 'url', 'description', 'auth', 'transport', 'install', 'install_urls', 'line',
    ], quoting=csv.QUOTE_MINIMAL, lineterminator='\n')
    writer.writeheader()
    for e in mcp_entries:
        writer.writerow({
            'id': e['id'],
            'name': e['name'],
            'url': e['url'],
            'description': e['description'],
            'auth': e['auth'] or '',
            'transport': e['transport'] or '',
            'install': e['install'] or '',
            'install_urls': ' · '.join(e.get('install_urls', [])),
            'line': e['line'],
        })
    atomic_write_text(out_mcp_csv, mcp_csv_buf.getvalue())

    # --- verification-status.json ----------------------------------------------
    verification_status = {
        'schema_version': '1.0',
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'source': 'README.md',
        'methodology': {
            'verification_date': '2026-12-25',
            'note': 'Catalog entries are listed in the upstream README; none have been personally verified for liveness by this research process. Status values below reflect structural parsing only.',
            'verification_method': 'Structural parse of README.md (no network calls)',
        },
        'api': {
            'total_listed_entries': len(api_entries),
            'unique_names': api_inventory['counts']['unique_names'],
            'duplicate_named_entries': len(api_inventory['duplicate_names']),
            'categories_indexed': api_inventory['counts']['index_categories'],
            'api_layer_featured_entries': len(api_data['apilayer_entries']),
            # Distinguish three groups explicitly (null is never anonymous):
            #   authentication required: a recognized auth value other than "No"
            #   explicitly anonymous:    auth == "No"
            #   unknown:                 auth == null (e.g. APILayer featured rows)
            'entries_authentication_required': sum(1 for e in api_entries if e['auth'] not in (None, 'No')),
            'entries_explicitly_anonymous': sum(1 for e in api_entries if e['auth'] == 'No'),
            'entries_unknown_auth': sum(1 for e in api_entries if e['auth'] is None),
            'https_yes': sum(1 for e in api_entries if e['https'] == 'Yes'),
            'https_no': sum(1 for e in api_entries if e['https'] == 'No'),
            'cors_yes': sum(1 for e in api_entries if e['cors'] == 'Yes'),
            'cors_no': sum(1 for e in api_entries if e['cors'] == 'No'),
            'cors_unknown': sum(1 for e in api_entries if e['cors'] == 'Unknown'),
        },
        'mcp': {
            'total_listed_entries': len(mcp_entries),
            'entries_authentication_required': sum(1 for e in mcp_entries if e['auth'] not in (None, 'No')),
            'entries_explicitly_anonymous': sum(1 for e in mcp_entries if e['auth'] == 'No'),
            'entries_unknown_auth': sum(1 for e in mcp_entries if e['auth'] is None),
            'transports': sorted({t.strip() for e in mcp_entries for t in e['transport'].split(',')}),
            'transport_values': sorted({e['transport'] for e in mcp_entries}),
        },
    }
    out_status_json = out_dir / 'api-catalog' / 'verification-status.json'
    atomic_write_json(out_status_json, verification_status, indent=2, ensure_ascii=False)

    print(f"API entries extracted: {len(api_entries)}")
    print(f"  - standard category entries: {len(api_data['standard_entries'])}")
    print(f"  - APILayer featured entries: {len(api_data['apilayer_entries'])}")
    print(f"  - unique names: {api_inventory['counts']['unique_names']}")
    print(f"  - categories in index: {len(api_data['index_entries'])}")
    # --- Diagnostics output ---------------------------------------------------
    # Persist every parsing diagnostic (including errors that were recovered)
    # alongside the generated artifacts so audits can compare runs and CI can
    # surface failures instead of silently accepting them.
    out_diag = out_dir / 'api-catalog' / 'parse-diagnostics.json'
    out_diag.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(out_diag, {
        'schema_version': '1.0',
        'source': 'README.md',
        'diagnostics': diagnostics,
        'counts': {
            'errors': sum(1 for d in diagnostics if d['kind'] == 'error'),
            'warnings': sum(1 for d in diagnostics if d['kind'] == 'warning'),
            'total': len(diagnostics),
        },
    }, indent=2, ensure_ascii=False)

    print(f"MCP entries extracted: {len(mcp_entries)}")
    print(f"Wrote: {out_api_json}")
    print(f"Wrote: {out_api_csv}")
    print(f"Wrote: {out_mcp_json}")
    print(f"Wrote: {out_mcp_csv}")
    print(f"Wrote: {out_status_json}")
    print(f"Wrote: {out_diag}")
    errors = sum(1 for d in diagnostics if d['kind'] == 'error')
    warnings = sum(1 for d in diagnostics if d['kind'] == 'warning')
    print(f"Diagnostics: {errors} errors, {warnings} warnings (see {out_diag})")
    # Non-zero exit when the extraction failed hard (errors) — callers and CI
    # can distinguish a successful extraction from one that silently dropped rows.
    if errors:
        sys.exit(2)


if __name__ == '__main__':
    main()
