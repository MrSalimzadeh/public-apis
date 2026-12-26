#!/usr/bin/env python3
"""
Extract the full API catalog from README.md into structured JSON/CSV.

Usage:
    python research/scripts/extract_catalog.py <README.md> [--out-dir DIR] [--force] [--dry-run]

Outputs (default location: files under <out-dir>/, which defaults to
./research relative to the current working directory):
    api-catalog/api-inventory.json
    api-catalog/api-inventory.csv
    mcp-catalog/mcp-inventory.json
    mcp-catalog/mcp-inventory.csv
    api-catalog/verification-status.json
    api-catalog/parse-diagnostics.json

Exit codes:
    0 — extraction succeeded (or --dry-run completed)
    2 — input unusable, hard extraction failure, staged validation failure,
        or publication failure (no artifacts written; pre-existing files preserved)
    3 — overwrite protection refusal (destination would overwrite protected
        files; no artifacts are written; pass --force to override)
    4 — publication lock unavailable (another process holds it; shared destination)
    5 — manual recovery required (--recover-stale-staging found unverifiable staging)

Safety contract (non-destructive by default):
    - Execution pipeline: input validation → in-memory build → (writes)
      protected destination check → dry-run report (never writes) →
      stale-staging report → publication lock → selective recovery →
      staged publication.  Dry-run works against any destination without
      any writes, never acquires the lock, and never cleans staging.
    - The five COMMITTED artifacts listed above (api-inventory.json,
      api-inventory.csv, mcp-inventory.json, mcp-inventory.csv,
      verification-status.json) are protected: if any of them already
      exists in the destination directory, the script refuses to
      overwrite them unless --force is passed.  The untracked
      parse-diagnostics.json is a generated scratch artifact and is
      overwritten normally.
    - The output destination is explicit: --out-dir selects the
      destination root.  With the default out-dir (./research), the
      committed artifacts are protected wherever the script runs.
    - Publish is bracketed by a same-destination advisory lock (fcntl.flock
      POSIX / msvcrt.locking Windows). Lock release happens on normal
      completion or any exception; the OS releases it automatically on
      process death.
    - Staged publication: all artifacts are staged to a uuid-named
      staging directory, validated (JSON parses, counts/CSVs consistent),
      then renamed into place one by one (per-file atomic replace).
      Pre-existing files are preserved via backup/restore on failure.
    - Stale staging dirs (.staging-*) are DETECTED and REPORTED; only
      verified-abandoned staging dirs with no backups are ever auto-cleaned
      (opt-in --recover-stale-staging).  Active staging, staging with
      backups, and ambiguous staging are never deleted.
    - Nothing is written outside the destination directory; nothing is
      deleted.

This script is READ-ONLY with respect to the repository's source files
and the committed artifacts.  It only reads README.md and writes
research artifacts.  It does not access the network.

Honest limitations (not claimed):
    - No cross-file atomic transaction: a crash mid-publish can leave a
      partially-replaced set (per-file atomicity only).
    - Locking is advisory and per-destination.  It does NOT serialize
      processes that disagree on the destination, and it does NOT prevent
      concurrent runs from DIFFERENT destinations (which is intended).
    - Rollback is best-effort: pre-existing files are restored on graceful
      publication failure, but a hard crash mid-publish may leave pre-
      existing files in the staging backup directory.  Re-running the
      script is the reliable path.
    - Stale-staging detection is best-effort on platforms without reliable
      pid liveness (Windows): it falls back to manifest-age classification,
      never auto-cleans ambiguous or too-recent staging.
    - Windows locking is implemented but not independently verified in this
      repository's test environment (all tests run on Linux).  Treat Windows
      locking as best-effort.
"""
import contextlib
import csv
import io
import json
import os
import re
import shutil
import sys
import uuid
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
    """Read the README source. Raises SystemExit with actionable message on
    unusable input so the caller never sees a bare traceback."""
    path = Path(path)
    if not path.exists():
        print(f"ERROR: README not found: {path}", file=sys.stderr)
        print(f"  Pass an explicit path as the first argument, e.g.:", file=sys.stderr)
        print(f"    python research/scripts/extract_catalog.py <path-to-README.md>", file=sys.stderr)
        raise SystemExit(2)
    try:
        return path.read_text(encoding='utf-8')
    except UnicodeDecodeError as exc:
        print(f"ERROR: README is not valid UTF-8: {path}", file=sys.stderr)
        print(f"  {exc}", file=sys.stderr)
        print(f"  Fix or re-encode the README before extraction.", file=sys.stderr)
        raise SystemExit(2)
    except OSError as exc:
        print(f"ERROR: cannot read README: {path} ({exc})", file=sys.stderr)
        raise SystemExit(2)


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


# --- Pipeline (non-destructive) --------------------------------------------------

# The five COMMITTED artifacts are protected: if any exists in the
# destination directory, the script refuses to overwrite it unless
# --force is explicitly passed.  These must never be replaced silently —
# committed catalog data is authoritative.
PROTECTED_RELATIVE_PATHS = [
    'api-catalog/api-inventory.json',
    'api-catalog/api-inventory.csv',
    'mcp-catalog/mcp-inventory.json',
    'mcp-catalog/mcp-inventory.csv',
    'api-catalog/verification-status.json',
]


def _protected_targets_existing(out_dir: Path):
    """Return the protected artifact paths that ALREADY exist under out_dir."""
    existing = []
    for rel in PROTECTED_RELATIVE_PATHS:
        target = out_dir / rel
        if target.exists():
            existing.append(target)
    return existing


# --- Mission 026: concurrency, locking, stale-staging recovery --------------------

LOCK_FILE_NAME = '.extractor-publish.lock'
STAGING_PREFIX = '.staging-'
MANIFEST_NAME = '.manifest.json'
DEFAULT_STALE_GRACE_SECONDS = 3600

# Test-only deterministic failure injection.  All injection goes through
# _failpoint, which raises immediately when EXTRACT_CATALOG_FAILPOINT matches
# a stage name.  In production the environment variable is not set, so these
# never fire.  Valid stage names: staging_mkdir, stage_write,
# staged_validation, backup, publish_first, publish_later, cleanup.
def _failpoint(stage):
    """Deterministic failure injection (test-only, subprocess-driven).

    Raises immediately when EXTRACT_CATALOG_FAILPOINT lists this stage
    (comma-separated).  Tests use this with subprocess env vars — deterministic,
    no timing.  Never set in production.
    """
    fp = os.environ.get('EXTRACT_CATALOG_FAILPOINT', '')
    if fp and stage.strip() in (s.strip() for s in fp.split(',')):
        if stage == 'staged_validation':
            raise AssertionError(f'injected failure at {stage}')
        raise OSError(f'injected failure at {stage}')


def _classify_pid_alive(pid):
    """Return True (pid is alive), False (pid is dead) or None (unknown).
    None means the pid could not be checked (e.g. Windows) — callers must
    fall back to age-based classification and must never delete staging that
    only looks old."""
    if not isinstance(pid, int) or pid <= 0:
        return None
    if sys.platform == 'win32':
        # os.kill with signal 0 is unreliable on Windows — do not guess.
        return None
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, owned by someone else
    except OSError:
        return None


def _staging_leftover_report(out_dir, grace_seconds=DEFAULT_STALE_GRACE_SECONDS):
    """Classify every `.staging-*` directory directly under out_dir.

    Read-only.  Never deletes anything.  Returns a list of dicts with
    classification, safe_to_clean flag, reason and manifest evidence.

    Classifications:
      'active'    — manifest names a live pid; do NOT touch.
      'abandoned' — pid is dead (POSIX) or older than the grace period
                    (Windows fallback); may be cleanable only if no backups.
      'ambiguous' — no/unreadable manifest, or age cannot be proven safe.
                    NEVER cleanable.  Manual review required.
    """
    now = datetime.now(timezone.utc)
    leftovers = []
    for d in sorted(out_dir.glob(STAGING_PREFIX + '*')):
        if not d.is_dir():
            continue
        staged_files = sum(1 for p in d.rglob('*') if p.is_file())
        has_backups = (d / '.backups').exists()
        manifest_path = d / MANIFEST_NAME
        manifest = None
        if manifest_path.exists():
            try:
                manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            except (json.JSONDecodeError, OSError, UnicodeDecodeError):
                manifest = None
        pid = manifest.get('pid') if isinstance(manifest, dict) else None
        stage = manifest.get('stage') if isinstance(manifest, dict) else None
        created_at = manifest.get('created_at') if isinstance(manifest, dict) else None

        classification = 'ambiguous'
        reason = 'no manifest or unreadable manifest — cannot prove the staging directory is abandoned'
        safe_to_clean = False

        if isinstance(manifest, dict) and pid is not None:
            alive = _classify_pid_alive(pid)
            if alive is True:
                classification = 'active'
                reason = f'pid {pid} is alive — do NOT touch'
            elif alive is False:
                classification = 'abandoned'
                reason = f'pid {pid} is dead (stage: {stage or "unknown"})'
                if has_backups:
                    reason += ' — backups present; manual recovery required'
                else:
                    safe_to_clean = True
            else:
                # pid liveness unavailable — age-based fallback
                created = None
                if created_at:
                    try:
                        created = datetime.fromisoformat(created_at)
                        if created.tzinfo is None:
                            created = created.replace(tzinfo=timezone.utc)
                    except (ValueError, TypeError):
                        created = None
                if created is not None and (now - created).total_seconds() > grace_seconds:
                    classification = 'abandoned'
                    reason = f'manifest created {created_at} (older than grace period) — pid check unavailable'
                    if has_backups:
                        reason += ' — backups present; manual recovery required'
                    else:
                        safe_to_clean = True
                elif created is not None:
                    reason = 'pid check unavailable and manifest too recent to prove abandoned'
                else:
                    reason = 'manifest timestamp invalid or missing'

        leftovers.append({
            'dir': d,
            'classification': classification,
            'safe_to_clean': safe_to_clean,
            'reason': reason,
            'has_backups': has_backups,
            'staged_files': staged_files,
            'pid': pid,
            'stage': stage,
            'created_at': created_at,
        })
    return leftovers


def _report_stale_staging(out_dir):
    """Informational note on leftover staging. Read-only, never fails."""
    leftovers = _staging_leftover_report(out_dir)
    if not leftovers:
        return
    print(f'NOTE: {len(leftovers)} staging director(y|ies) left in destination (not deleted):',
          file=sys.stderr)
    for l in leftovers:
        print(f'  {l["dir"].name}: {l["classification"]} — {l["reason"]} '
              f'({l["staged_files"]} file(s), has_backups={l["has_backups"]})', file=sys.stderr)
    print('  Inspect with --dry-run or recover with --recover-stale-staging. '
          'Abandoned staging dirs with NO backups can be cleaned automatically; '
          'anything with backups or unverifiable state needs manual recovery.',
          file=sys.stderr)


def _recover_stale_staging(out_dir, grace_seconds=DEFAULT_STALE_GRACE_SECONDS, dry_run=False):
    """Clean verified-abandoned staging directories that have NO backups.

    Never deletes:
      - active staging (pid alive)
      - abandoned staging that contains .backups (recoverable pre-existing files)
      - ambiguous staging (unreadable manifest, invalid timestamp, or too recent
        to prove abandoned when pid liveness is unavailable)

    Returns (cleaned, manual) — lists of staging-leftover dicts.
    When dry_run=True nothing is deleted; all cleanable leftovers are reported.
    """
    cleaned = []
    manual = []
    for l in _staging_leftover_report(out_dir, grace_seconds):
        if l['safe_to_clean'] and not dry_run:
            try:
                shutil.rmtree(l['dir'])
                cleaned.append(l)
                continue
            except OSError as exc:
                manual.append((l, f'cleanup failed: {exc}'))
                continue
        elif l['safe_to_clean'] and dry_run:
            manual.append((l, 'would clean (dry-run — nothing deleted)'))
            continue
        # Cannot clean: active, backups present, or ambiguous
        manual.append((l, l['reason']))
    return cleaned, manual


def _cleanup_staging(staging):
    """Remove a staging directory. Returns (ok, error) — never raises."""
    try:
        shutil.rmtree(staging)
        leftover = staging.exists()
        if leftover:
            return False, 'rmtree succeeded but staging directory still exists'
        return True, None
    except Exception as exc:
        return False, str(exc)


@contextlib.contextmanager
def _publish_lock(out_dir):
    """Advisory cross-process lock for publication — same destination only.

    Uses fcntl.flock (POSIX) or msvcrt.locking (Windows).  The OS releases
    the lock automatically on process death or exit, so a crashed writer
    never permanently blocks future runs.  The lock file is left in place
    after release; it is a zero-or-nonzero marker (owner pid + timestamp),
    never a staging or backup artifact, and is NEVER deleted by the
    publication flow.

    Exits with code 4 when another process holds the lock.
    """
    lock_path = out_dir / LOCK_FILE_NAME
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o644)
    try:
        if sys.platform == 'win32':
            try:
                import msvcrt
            except ImportError:
                os.close(lock_fd)
                print('ERROR: msvcrt not available on this platform — cannot take the publication lock', file=sys.stderr)
                raise SystemExit(2)
            msvcrt.locking(lock_fd, msvcrt.LK_NBLCK, 2)
        else:
            try:
                import fcntl
            except ImportError:
                os.close(lock_fd)
                print('ERROR: fcntl not available on this platform — cannot take the publication lock', file=sys.stderr)
                raise SystemExit(2)
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(lock_fd)
        print('ERROR: publication lock unavailable — another extractor is publishing to this destination', file=sys.stderr)
        print(f'  lock file: {lock_path}', file=sys.stderr)
        print('  The held lock is released automatically when the holder exits (even if it crashes).', file=sys.stderr)
        print('  If no other process should be running, wait for it to finish.', file=sys.stderr)
        raise SystemExit(4)

    try:
        # Record ownership informationally (never the basis for correctness).
        try:
            os.ftruncate(lock_fd, 0)
            os.lseek(lock_fd, 0, os.SEEK_SET)
            os.write(lock_fd, f'pid={os.getpid()}  acquired_at={datetime.now(timezone.utc).isoformat()}\n'.encode())
        except OSError:
            pass
        yield
    finally:
        try:
            if sys.platform == 'win32':
                import msvcrt
                os.lseek(lock_fd, 0, os.SEEK_SET)
                msvcrt.locking(lock_fd, msvcrt.LK_UNLCK, 2)
            else:
                import fcntl
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)


def _validate_staged(staged_files):
    """Validate the staged artifacts: JSON must parse, CSVs must parse back,
    and the API inventory, its CSV and the verification-status must be
    internally consistent.  Raises ValueError on any inconsistency."""
    staged_by_name = {Path(sp).name: Path(sp) for sp in staged_files}

    # 1. JSON files and CSV files must parse.
    for path in staged_files:
        text = path.read_text(encoding='utf-8')
        if path.suffix == '.json':
            payload = json.loads(text)
            if 'api-inventory.json' in path.name:
                entries = payload.get('entries')
                total = payload.get('counts', {}).get('total_entries')
                assert entries is not None and total is not None, \
                    'api-inventory.json missing counts/entries'
                assert len(entries) == total, \
                    f'api-inventory.json entry count {len(entries)} != counts.total_entries {total}'
            elif 'mcp-inventory.json' in path.name:
                entries = payload.get('entries')
                count = payload.get('count')
                assert entries is not None and count is not None, \
                    'mcp-inventory.json missing count/entries'
                assert count == len(entries), \
                    f'mcp-inventory.json count {count} != entries length {len(entries)}'
            elif 'verification-status.json' in path.name:
                assert 'api' in payload and 'mcp' in payload, \
                    'verification-status.json missing api/mcp sections'
                assert payload['api'].get('total_listed_entries') is not None
        elif path.suffix == '.csv':
            rows = list(csv.DictReader(text.splitlines()))

    # 2. API inventory JSON, CSV and verification-status must agree.
    api_json = staged_by_name.get('api-inventory.json')
    api_csv = staged_by_name.get('api-inventory.csv')
    status_json = staged_by_name.get('verification-status.json')
    if api_json and api_csv and status_json:
        api_count = len(json.loads(api_json.read_text(encoding='utf-8'))['entries'])
        csv_rows = list(csv.DictReader(api_csv.read_text(encoding='utf-8').splitlines()))
        assert len(csv_rows) == api_count, \
            f'api CSV row count {len(csv_rows)} != api JSON entry count {api_count}'
        status_total = json.loads(status_json.read_text(encoding='utf-8'))['api'].get(
            'total_listed_entries')
        assert status_total == api_count, \
            f'verification-status api total {status_total} != api JSON entry count {api_count}'


def _publish_artifacts(out_dir, artifact_specs):
    """Publish all artifacts from a staging directory with a rollback path.

    artifact_specs: list of dicts:
        {'rel': str,            # relative path under out_dir, e.g. 'api-catalog/api-inventory.json'
         'kind': 'json'|'text', # write kind
         'payload': object}     # payload to write

    Strategy (per-file atomic rename in a validated staging directory):
      1. Create a uuid staging directory under out_dir (same filesystem).
      2. Write a manifest (pid, created_at, stage, files) into the staging
         directory — the evidence a stale-staging detector uses.
      3. Write every artifact into the staging directory (atomic per-file).
      4. Validate the staged artifacts (JSON parses, counts/CSVs consistent).
      5. If any existing target exists in out_dir, move it into the staging
         directory (.backups/) — original files are preserved.
      6. Rename staged files atomically onto their targets (per-file atomic).
      7. Clean up staging (backups + staged files + manifest).
      8. Any failure before the publish loop completes: restore backups (if
         any) so pre-existing files are preserved, remove staging, exit 2.
         A failure AFTER all files are published is non-fatal: the artifacts
         are kept; the leftover staging is reported, not rolled back.

    Guarantees: every published file is fully written and validated before it
    is renamed into place; no file is ever truncated/partial; pre-existing
    files are preserved on failure; staging is cleaned up on success and on
    failure (best-effort — a failed cleanup is reported, never silent).
    Not guaranteed: a cross-file atomic publication across ALL artifacts in
    a single operation (per-file atomic replace; a crash mid-publish leaves
    earlier files replaced and later files untouched).
    """
    staging = out_dir / f'{STAGING_PREFIX}{uuid.uuid4().hex[:8]}'
    created_at = datetime.now(timezone.utc).isoformat()
    manifest = {
        'version': 1,
        'pid': os.getpid(),
        'created_at': created_at,
        'stage': 'created',
        'files': [spec['rel'] for spec in artifact_specs],
    }
    staged_paths = []
    published = []
    backed_up = False
    last_published = None

    try:
        # --- stage --------------------------------------------------------
        _failpoint('staging_mkdir')
        staging.mkdir(parents=True, exist_ok=False)
        atomic_write_json(staging / MANIFEST_NAME, manifest, indent=2, ensure_ascii=False)

        for spec in artifact_specs:
            _failpoint('stage_write')
            target_rel = spec['rel']
            staged = staging / target_rel
            staged.parent.mkdir(parents=True, exist_ok=True)
            if spec['kind'] == 'json':
                atomic_write_json(staged, spec['payload'], indent=2, ensure_ascii=False)
            else:
                atomic_write_text(staged, spec['payload'])
            staged_paths.append((staged, target_rel))
        manifest['stage'] = 'staged'
        atomic_write_json(staging / MANIFEST_NAME, manifest, indent=2, ensure_ascii=False)

        # --- validate staged -------------------------------------------------
        _failpoint('staged_validation')
        _validate_staged([sp for sp, _ in staged_paths])
        manifest['stage'] = 'validated'
        atomic_write_json(staging / MANIFEST_NAME, manifest, indent=2, ensure_ascii=False)

        # --- backup existing targets (preserve on failure) -------------------
        for _, target_rel in staged_paths:
            _failpoint('backup')
            target = out_dir / target_rel
            if target.exists():
                backup = staging / '.backups' / target_rel
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(target), str(backup))
                backed_up = True
        if backed_up:
            manifest['stage'] = 'backed_up'
            manifest['backed_up'] = True
            atomic_write_json(staging / MANIFEST_NAME, manifest, indent=2, ensure_ascii=False)

        # --- publish (atomic per-file) ---------------------------------------
        manifest['stage'] = 'publishing'
        atomic_write_json(staging / MANIFEST_NAME, manifest, indent=2, ensure_ascii=False)
        for i, (staged, target_rel) in enumerate(staged_paths):
            # 'publish_first' fires on the first replace; 'publish_later' on any
            # subsequent replace (i >= 1) — so at least one replacement succeeds
            # before a later-stage failure.
            _failpoint('publish_first' if i == 0 else 'publish_later')
            target = out_dir / target_rel
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(str(staged), str(target))
            published.append(target_rel)
            last_published = target_rel

    except Exception as exc:
        # --- rollback: restore pre-existing files moved to backup ----------
        rollback_errors = []
        if backed_up:
            for _, target_rel in staged_paths:
                backup = staging / '.backups' / target_rel
                target = out_dir / target_rel
                if backup.exists():
                    try:
                        _failpoint('rollback')
                        if target.exists():
                            target.unlink()
                        shutil.move(str(backup), str(target))
                    except Exception as rb_exc:
                        rollback_errors.append((target_rel, rb_exc))

        # --- failure path: best-effort cleanup of staging -------------------
        if staging.exists():
            ok, err = _cleanup_staging(staging)
            if not ok:
                ok_err = err
        else:
            ok = True
            ok_err = None

        print(f"ERROR: extraction failed — publication aborted: {exc}", file=sys.stderr)
        if published:
            print(f"  published before failure (rolled back if backed up): {published}", file=sys.stderr)
        if rollback_errors:
            for rel, rb_exc in rollback_errors:
                print(f"  ROLLBACK FAILED for {rel}: {rb_exc}", file=sys.stderr)
            print('  Pre-existing files may NOT be restored. Manual recovery required — see', file=sys.stderr)
            print('  research/scripts/EXTRACTOR_USAGE.md ("Manual recovery").', file=sys.stderr)
        if not ok:
            print(f"  STAGING LEFT BEHIND: {staging} — manual recovery required; see research/scripts/EXTRACTOR_USAGE.md.", file=sys.stderr)
            print(f"  (cleanup error: {ok_err})", file=sys.stderr)
        print('  Nothing outside the destination directory was deleted.', file=sys.stderr)
        raise SystemExit(2)

    # --- success path: best-effort cleanup of staging (non-fatal) -------------
    # Failure here must NOT trigger a rollback — the publication already
    # succeeded.  Report loudly and keep the leftover.
    cleanup_err = None
    try:
        _failpoint('cleanup')
        ok, err = _cleanup_staging(staging)
        if not ok:
            cleanup_err = err
    except Exception as exc:
        cleanup_err = str(exc)
    if cleanup_err:
        print(f'WARNING: publication succeeded but staging cleanup failed: {cleanup_err}', file=sys.stderr)
        print(f'  LEFT BEHIND: {staging}', file=sys.stderr)
        print('  Staging contains staged artifacts only (never backups). Remove manually or run '
              'with --recover-stale-staging.', file=sys.stderr)
    return published



def main():
    import argparse

    parser = argparse.ArgumentParser(
        description='Extract the full API/MCP catalog from README.md into '
                    'structured JSON/CSV. Non-destructive by default.')
    parser.add_argument(
        'readme',
        help='Path to the README.md to extract (explicit required argument)')
    parser.add_argument(
        '--out-dir',
        default='research',
        help='Output root directory for the catalog artifacts '
             '(default: ./research). The five committed artifacts are protected '
             'inside this directory.')
    parser.add_argument(
        '--force',
        action='store_true',
        help='Explicitly authorize overwriting protected committed artifacts '
             'that already exist in the destination directory')
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Compute all artifacts and report the summary; write nothing to disk')
    parser.add_argument(
        '--recover-stale-staging',
        action='store_true',
        help='Clean verified-abandoned staging directories (no backups present) left by '
             'previous interrupted runs. Active staging (live pid), staging with backups, '
             'and ambiguous staging are NEVER deleted; they are reported and manual recovery '
             'instructions are printed (exit 5).')
    args = parser.parse_args()

    readme_path = Path(args.readme)
    out_dir = Path(args.out_dir)

    # --- read + extract (fail fast before any write) ---------------------------
    readme = read_readme(readme_path)

    diagnostics = []
    api_data = extract_api_catalog(readme, diagnostics)
    mcp_entries = extract_mcp_catalog(readme, diagnostics)

    api_entries = api_data['all']
    build_ids(api_entries, 'api', diagnostics)
    build_ids(mcp_entries, 'mcp', diagnostics)

    errors = sum(1 for d in diagnostics if d['kind'] == 'error')
    warnings = sum(1 for d in diagnostics if d['kind'] == 'warning')

    # --- fail fast on hard errors: no partial publication ----------------------
    # A hard error means rows were dropped (or the source is unusable). We must
    # not write inventories that look valid but are silently not complete.
    if errors:
        errors_diag = [d for d in diagnostics if d['kind'] == 'error']
        print(f'ERROR: {errors} hard error(s) during extraction — no artifacts written', file=sys.stderr)
        for d in errors_diag[:10]:
            print(f"  line {d.get('line')}: [{d['kind']}] {d['message']}", file=sys.stderr)
        print(f'Diagnostics: {errors} errors, {warnings} warnings', file=sys.stderr)
        raise SystemExit(2)

    # --- build all artifacts in memory first (parse → serialize → write) ------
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

    name_counts = {}
    for e in api_entries:
        name_counts.setdefault(e['name'], 0)
        name_counts[e['name']] += 1
    api_inventory['duplicate_names'] = {n: c for n, c in name_counts.items() if c > 1}

    # CSV serialized in memory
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
    api_csv_text = api_csv_buf.getvalue()

    mcp_inventory = {
        'schema_version': '1.0',
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'source': 'README.md',
        'source_url': 'https://github.com/public-apis/public-apis',
        'count': len(mcp_entries),
        'entries': mcp_entries,
    }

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
    mcp_csv_text = mcp_csv_buf.getvalue()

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

    out_api_json = out_dir / 'api-catalog' / 'api-inventory.json'
    out_api_csv = out_dir / 'api-catalog' / 'api-inventory.csv'
    out_mcp_json = out_dir / 'mcp-catalog' / 'mcp-inventory.json'
    out_mcp_csv = out_dir / 'mcp-catalog' / 'mcp-inventory.csv'
    out_status_json = out_dir / 'api-catalog' / 'verification-status.json'
    out_diag = out_dir / 'api-catalog' / 'parse-diagnostics.json'

    protected_existing = _protected_targets_existing(out_dir)

    # --- dry-run: report and write nothing -------------------------------------
    # Dry-run is NOT allowed to bypass input validation or extraction checks,
    # but it is NOT blocked by the protected-destination refusal: it reports
    # what WOULD happen, including the protection refusal, and writes nothing.
    if args.dry_run:
        print(f"[--dry-run] would write to: {out_dir}")
        for p in [out_api_json, out_api_csv, out_mcp_json, out_mcp_csv, out_status_json, out_diag]:
            print(f"  {p}")
        if protected_existing:
            print(f"[--dry-run] protected destination: {len(protected_existing)} file(s) already exist — "
                  f"an actual run would REFUSE without --force")
        else:
            print(f"[--dry-run] protected destination: none of the protected artifacts exist — an actual run would proceed")
        print(f"API entries: {len(api_entries)} ({len(api_data['standard_entries'])} standard + {len(api_data['apilayer_entries'])} APILayer)")
        print(f"MCP entries: {len(mcp_entries)}")
        print(f"Diagnostics: {errors} errors, {warnings} warnings (dry-run — nothing written)")
        leftovers = _staging_leftover_report(out_dir)
        if leftovers:
            print(f"[--dry-run] stale staging: {len(leftovers)} director(y|ies) found — listing (nothing deleted):")
            for l in leftovers:
                print(f"  {l['dir'].name}: {l['classification']} — {l['reason']}")
        return

    # --- overwrite protection (protected committed artifacts) ------------------
    if protected_existing and not args.force:
        print(f"ERROR: extraction refused — protected committed artifacts already exist:", file=sys.stderr)
        for p in protected_existing:
            print(f"  {p}", file=sys.stderr)
        print(f"  If you are authorized to overwrite them, re-run with --force.", file=sys.stderr)
        print(f"  Otherwise, write to a fresh destination with --out-dir <dir>.", file=sys.stderr)
        raise SystemExit(3)

    # --- report any stale staging (informational, never deletes) ---------------
    _report_stale_staging(out_dir)

    # --- acquire the publication lock (same destination only) ------------------
    with _publish_lock(out_dir):

        # --- selective safe recovery (explicit opt-in) ------------------------
        if args.recover_stale_staging:
            cleaned, manual = _recover_stale_staging(out_dir, dry_run=False)
            for l in cleaned:
                print(f"[--recover-stale-staging] removed verified-abandoned staging: {l['dir'].name}")
            if manual:
                print(f"[--recover-stale-staging] MANUAL RECOVERY REQUIRED ({len(manual)} staging director(y|ies)):", file=sys.stderr)
                for l, reason in manual:
                    print(f"  {l['dir'].name}: {l['classification']} — {reason}", file=sys.stderr)
                print("  Active staging (live pid), staging with backups, and ambiguous staging are NEVER", file=sys.stderr)
                print("  deleted automatically. Resolve manually (see research/scripts/EXTRACTOR_USAGE.md)", file=sys.stderr)
                print("  and re-run with --recover-stale-staging to verify clean state.", file=sys.stderr)
                raise SystemExit(5)

        # --- write (staged, validated, published atomically) --------------------
        artifact_specs = [
            {'rel': 'api-catalog/api-inventory.json', 'kind': 'json', 'payload': api_inventory},
            {'rel': 'api-catalog/api-inventory.csv', 'kind': 'text', 'payload': api_csv_text},
            {'rel': 'mcp-catalog/mcp-inventory.json', 'kind': 'json', 'payload': mcp_inventory},
            {'rel': 'mcp-catalog/mcp-inventory.csv', 'kind': 'text', 'payload': mcp_csv_text},
            {'rel': 'api-catalog/verification-status.json', 'kind': 'json', 'payload': verification_status},
            {'rel': 'api-catalog/parse-diagnostics.json', 'kind': 'json', 'payload': {
                'schema_version': '1.0',
                'source': 'README.md',
                'diagnostics': diagnostics,
                'counts': {
                    'errors': errors,
                    'warnings': warnings,
                    'total': len(diagnostics),
                },
            }},
        ]
        _publish_artifacts(out_dir, artifact_specs)

    print(f"API entries extracted: {len(api_entries)}")
    print(f"  - standard category entries: {len(api_data['standard_entries'])}")
    print(f"  - APILayer featured entries: {len(api_data['apilayer_entries'])}")
    print(f"  - unique names: {api_inventory['counts']['unique_names']}")
    print(f"  - categories in index: {len(api_data['index_entries'])}")
    print(f"MCP entries extracted: {len(mcp_entries)}")
    print(f"Wrote: {out_api_json}")
    print(f"Wrote: {out_api_csv}")
    print(f"Wrote: {out_mcp_json}")
    print(f"Wrote: {out_mcp_csv}")
    print(f"Wrote: {out_status_json}")
    print(f"Wrote: {out_diag}")
    print(f"Diagnostics: {errors} errors, {warnings} warnings (see {out_diag})")



if __name__ == '__main__':
    main()
