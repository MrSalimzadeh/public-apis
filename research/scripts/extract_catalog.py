#!/usr/bin/env python3
"""
Extract the full API catalog from README.md into structured JSON/CSV.

Usage:
    python research/scripts/extract_catalog.py <README.md> [--out-dir DIR] [--force] [--dry-run]
    python research/scripts/extract_catalog.py --out-dir DIR --restore-backups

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
    5 — manual recovery required (--recover-stale-staging found unverifiable staging
        or --restore-backups could not verify every backup)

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
      process death.  --restore-backups is bracketed by the same lock.
    - Staged publication: all artifacts are staged to a uuid-named
      staging directory, validated (JSON parses, counts/CSVs consistent),
      then renamed into place one by one (per-file atomic replace).
      Pre-existing files are preserved via backup/restore on failure;
      every preserved backup is hash-verified before it is used and the
      staging directory is NEVER deleted while restoration is incomplete
      or uncertain.  Staged staging retains a manifest with the
      transaction state (STAGING/STAGED/VALIDATED/BACKED_UP/PUBLISHING/
      COMMITTED/ROLLING_BACK/RECOVERED/RECOVERY_REQUIRED).
    - --restore-backups is an explicit, standalone recovery command:
      it restores every recorded backup (SHA-256 verified before and after),
      cleans the staging directory only after full verification, and
      never publishes anything. Corrupt, missing or ambiguous staging is
      preserved and reported (exit 5).
    - --recover-stale-staging reports + auto-cleans verified-abandoned
      staging dirs with NO backups.  Active staging, staging with backups,
      and ambiguous staging are never deleted.
    - Nothing is written outside the destination directory; nothing is
      deleted silently.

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
    - No cross-file atomic transaction: a crash mid-publish can leave a
      partially-replaced set (per-file atomicity only).  Recovery via the
      documented procedure restores the pre-publication state — it never
      fabricates artifacts.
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
import signal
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
JOURNAL_NAME = '.journal.json'
DEFAULT_STALE_GRACE_SECONDS = 3600
JOURNAL_VERSION = 1

# Journal entry states — never reorder or renumber.
JOURNAL_PREPARED = 'prepared'     # backup intent recorded; not yet moved
JOURNAL_VERIFIED = 'verified'     # original moved + hash-verified
JOURNAL_MISMATCH = 'mismatch'     # post-move verification failed

# Mission 027 — explicit transaction states (recorded in the staging manifest).
# Never reorder or renumber — the manifest format depends on these strings.
STG_STAGING = 'STAGING'               # staging dir created, nothing staged yet
STG_STAGED = 'STAGED'                 # artifacts staged
STG_VALIDATED = 'VALIDATED'           # staged artifacts validated
STG_BACKED_UP = 'BACKED_UP'           # pre-existing targets moved into .backups
STG_PUBLISHING = 'PUBLISHING'         # replacing targets one by one
STG_COMMITTED = 'COMMITTED'           # all targets published
STG_ROLLING_BACK = 'ROLLING_BACK'     # rollback in progress
STG_RECOVERED = 'RECOVERED'           # rollback verified — staging cleanable
STG_RECOVERY_REQUIRED = 'RECOVERY_REQUIRED'  # unresolved backups — NEVER auto-clean

# States during which the destination still holds pre-existing originals as
# backup files — the staging dir is recoverable evidence and MUST NOT be deleted.
BACKUP_HELD_STATES = {
    STG_STAGING, STG_STAGED, STG_VALIDATED, STG_BACKED_UP, STG_PUBLISHING,
    STG_ROLLING_BACK, STG_RECOVERY_REQUIRED,
}

# Manifest schema version written by this implementation.
MANIFEST_VERSION = 2

# Test-only deterministic failure injection.  All injection goes through
# _failpoint, which raises immediately when EXTRACT_CATALOG_FAILPOINT matches
# a stage name.  In production the environment variable is not set, so these
# never fire.  Valid stage names: staging_mkdir, stage_write,
# staged_validation, backup, publish_first, publish_later, cleanup.
def _failpoint(stage, index=None):
    """Deterministic failure injection (test-only, subprocess-driven).

    Raises immediately when EXTRACT_CATALOG_FAILPOINT lists this stage
    (comma-separated).  Tests use this with subprocess env vars — deterministic,
    no timing.  Never set in production.

    Stage names: staging_mkdir, stage_write, staged_validation, backup,
                publish_first, publish_later, rollback, cleanup.

    Index-qualified form 'rollback:<k>' fires only on the k-th rollback
    attempt (0-based), letting tests inject a failure into a later restore
    while earlier restores proceed successfully.
    """
    fp = os.environ.get('EXTRACT_CATALOG_FAILPOINT', '')
    if not fp:
        return
    candidates = []
    for token in fp.split(','):
        token = token.strip()
        if not token:
            continue
        name, _, idx = token.partition(':')
        if idx:
            try:
                idx_n = int(idx)
            except ValueError:
                continue
            candidates.append((name, idx_n))
        else:
            candidates.append((name, None))
    for name, idx_n in candidates:
        if name != stage:
            continue
        if idx_n is not None and index != idx_n:
            continue
        if name == 'staged_validation':
            raise AssertionError(f'injected failure at {name}')
        raise OSError(f'injected failure at {name}')


# --- Mission 027: deterministic interruption hook ---------------------------
# Test-only.  EXTRACT_CATALOG_SIGINT lists comma-separated '<stage>:<signal>'
# or '<stage>:<signal>:<index>' entries (e.g. 'backed_up:SIGINT',
# 'publish_first:SIGINT', 'rollback:SIGINT:2' — after the 3rd restore attempt).
# In production this variable is never set, so no signal is ever delivered.

def _signal_marker(stage, index=None):
    """Deliver a real OS signal (SIGINT/SIGTERM/SIGKILL) to the current
    process when EXTRACT_CATALOG_SIGINT names this transaction stage.
    Deterministic interruption tests interrupt at exact points — no timing."""
    spec = os.environ.get('EXTRACT_CATALOG_SIGINT', '')
    if not spec:
        return
    for item in spec.split(','):
        item = item.strip()
        if not item:
            continue
        parts = item.split(':')
        name = parts[0].strip()
        sig_name = parts[1].strip().upper() if len(parts) > 1 else 'SIGINT'
        sig_idx = None
        if len(parts) > 2:
            try:
                sig_idx = int(parts[2])
            except ValueError:
                sig_idx = None
        if name != stage:
            continue
        if sig_idx is not None and sig_idx != index:
            continue
        sig = getattr(signal, sig_name, None)
        if sig is None:
            return
        os.kill(os.getpid(), sig)


def _sha256_file(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(65536), b''):
            h.update(chunk)
    return h.hexdigest()


def _fsync_dir(path):
    """Best-effort fsync of a directory entry (POSIX). Never raises."""
    try:
        fd = os.open(str(path), os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except Exception:
        pass


def _write_journal_atomic(staging, payload, idx=None, signal_index=None):
    """Atomic write of the backup journal (temp file + fsync + rename + dir fsync).

    Never raises on transient errors beyond the injected failpoints — callers
    decide how to handle failure.  This is the durable record of backup intent:
    it must be written BEFORE an original file is moved.
    """
    path = staging / JOURNAL_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    _failpoint('journal_write')
    import tempfile
    fd, tmp = tempfile.mkstemp(prefix=f'.{JOURNAL_NAME}.tmp-', dir=staging)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            fh.write(json.dumps(payload, indent=2, ensure_ascii=False) + '\n')
            fh.flush()
            os.fsync(fh.fileno())
            # test-only injection points
            _failpoint('journal_replace')
            _signal_marker('journal_midwrite', signal_index)
        os.replace(tmp, path)
        _fsync_dir(path.parent)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_journal(staging):
    """Read the backup journal.  Returns (journal_dict, error_string|None).

    Journal is READ-ONLY evidence. Returns (None, reason) when missing or
    unreadable — never raises.  Callers must never treat a missing journal as
    proof that no backups were created.
    """
    p = staging / JOURNAL_NAME
    if not p.exists():
        return None, 'missing'
    try:
        text = p.read_text(encoding='utf-8')
        data = json.loads(text)
        if not isinstance(data, dict):
            return None, 'not-an-object'
        if not isinstance(data.get('entries'), list):
            return None, 'entries-not-a-list'
        return data, None
    except json.JSONDecodeError:
        return None, 'corrupt-json'
    except (OSError, UnicodeDecodeError) as exc:
        return None, f'unreadable: {exc}'


def _journal_write_entries(staging, entries, signal_index=None):
    """Atomic write of the full journal payload."""
    payload = {
        'version': JOURNAL_VERSION,
        'transaction_id': staging.name,
        'staging': staging.name,
        'pid': os.getpid(),
        'created_at': datetime.now(timezone.utc).isoformat(),
        'entries': entries,
    }
    _write_journal_atomic(staging, payload, signal_index=signal_index)
    return payload


def _journal_upsert(staging, rel, entry, signal_index=None):
    """Record (or replace) the backup-intent entry for rel.

    The intent entry is written and durably committed BEFORE the original file
    is moved.  Idempotent — repeated calls for the same rel update the entry.
    """
    journal, err = _read_journal(staging)
    entries = [e for e in (journal or {}).get('entries', []) if isinstance(e, dict)]
    # replace existing entry for this rel
    entries = [e for e in entries if e.get('rel') != rel]
    entry = dict(entry)
    entry.setdefault('rel', rel)
    entry['updated_at'] = datetime.now(timezone.utc).isoformat()
    entries.append(entry)
    _journal_write_entries(staging, entries, signal_index=signal_index)
    return entries


def _journal_update(staging, rel, changes, signal_index=None):
    """Update the entry for rel in the journal. Returns the updated entries."""
    journal, err = _read_journal(staging)
    entries = [e for e in (journal or {}).get('entries', []) if isinstance(e, dict)]
    updated = []
    for e in entries:
        if e.get('rel') == rel:
            e = dict(e)
            e.update(changes)
            e['updated_at'] = datetime.now(timezone.utc).isoformat()
        updated.append(e)
    if not any(e.get('rel') == rel for e in updated):
        # entry never existed — create it as intent (defensive)
        updated.append({'rel': rel, 'state': JOURNAL_PREPARED,
                        'updated_at': datetime.now(timezone.utc).isoformat(),
                        **changes} if isinstance(changes, dict) else {'rel': rel, 'state': JOURNAL_PREPARED})
    _journal_write_entries(staging, updated, signal_index=signal_index)
    return updated


def _journal_verify_and_update(staging, rel, info, signal_index=None):
    """Verify a moved backup against its recorded hash and update the journal.

    Returns True (verified) or False (corrupt — journal records the mismatch).
    Never raises on mismatch — callers decide how to report.
    """
    backup = staging / '.backups' / rel
    if not backup.exists():
        _journal_update(staging, rel, {'state': JOURNAL_MISMATCH, 'verified': False},
                        signal_index=signal_index)
        return False
    try:
        actual = _sha256_file(backup)
    except Exception:
        _journal_update(staging, rel, {'state': JOURNAL_MISMATCH, 'verified': False},
                        signal_index=signal_index)
        return False
    if actual != info.get('hash'):
        _journal_update(staging, rel, {'state': JOURNAL_MISMATCH, 'verified': False,
                                       'journal_error': 'backup-hash-mismatch'},
                        signal_index=signal_index)
        return False
    _journal_update(staging, rel, {'state': JOURNAL_VERIFIED, 'verified': True},
                    signal_index=signal_index)
    return True


def _restore_one_backup(staging, out_dir, rel, info):
    """Restore / confirm one preserved original.  Pure I/O, never raises.

    Cases (never deletes anything, returns (ok, reason)):
      - Backup exists and hash-matches recorded hash → the backup is the
        authoritative copy.  Restore it atomically (replace consumes the
        backup) and re-verify the target.
      - Backup missing/mismatched but the target exists and hash-matches
        → the original was never moved (backup is redundant) — nothing to do.
      - Backup exists but hash-mismatches and target is missing/modified → corrupt.
      - Backup missing and target missing/modified → cannot restore.

    Returns (True, None) ONLY when the original is verified in place.
    """
    backup = staging / '.backups' / rel
    target = out_dir / rel
    recorded = info.get('hash')
    if not isinstance(recorded, str):
        return False, 'no recorded hash'
    backup_hash = None
    if backup.exists():
        try:
            backup_hash = _sha256_file(backup)
        except Exception:
            backup_hash = None
    target_hash = None
    if target.exists():
        try:
            target_hash = _sha256_file(target)
        except Exception:
            target_hash = None

    # 1. Original intact and hash-verified → nothing to do.  The backup
    #    (if any) is redundant and no evidence is lost by leaving it.
    if target_hash is not None and target_hash == recorded:
        return True, None
    # 2. Backup exists and verifies → the backup is the authoritative copy.
    if backup_hash is not None and backup_hash == recorded:
        try:
            os.replace(str(backup), str(target))
        except OSError as exc:
            return False, f'restore failed: {exc}'
        actual = _sha256_file(target) if target.exists() else None
        if actual == recorded:
            return True, None
        return False, 'hash mismatch after restore'
    if backup_hash is not None:
        return False, 'backup corrupt (hash mismatch)'
    if target_hash is not None:
        return False, 'original missing or modified'
    return False, 'backup missing and target not verified'


def _fsync_and_report(staging, rels):
    """Best-effort fsync of staging and staging/.backups after backup moves."""
    _fsync_dir(staging)
    _fsync_dir(staging / '.backups')


def _reconcile_preserve(staging, manifest=None):
    """Reconcile the journal and manifest into the authoritative preservation map.

    The journal is a durable intent record written BEFORE an original is moved.
    The manifest is the authoritative record of verified backups written after
    the transaction's backup phase completes.  On recovery (or stale-staging
    detection) the union is reconciled: shared entries prefer the manifest's
    hash (verified at publish time); journal-only entries are accepted when
    their recorded hash matches the backup file on disk.

    Returns (preserved, info) where preserved is
      {rel: {'hash': sha, 'size': int|None, 'source': 'manifest'|'journal',
             'verified': bool|None}}
    and info reports journal state/consistency.  Never raises.
    """
    manifest = manifest if isinstance(manifest, dict) else _read_manifest(staging)
    info = {'journal_state': 'missing', 'journal_error': None,
            'journal_entries': 0, 'journal_verified': 0, 'journal_unreadable': False,
            'conflicts': []}
    preserved = {}

    # 1. manifest (authoritative verified record)
    if manifest:
        for rel, data in (manifest.get('backed_up') or {}).items():
            if not isinstance(rel, str) or not isinstance(data, dict):
                continue
            # Never build paths from unsafe rel values
            if rel.startswith('/') or '..' in rel.split('/'):
                info['conflicts'].append((rel, 'unsafe-rel'))
                continue
            preserved[rel] = {'hash': data.get('hash'), 'size': data.get('size'),
                             'source': 'manifest', 'verified': True}

    # 2. journal (supplement for interruptions)
    journal, journal_err = _read_journal(staging)
    if journal:
        info['journal_state'] = 'ok'
        entries = journal.get('entries', [])
        info['journal_entries'] = len(entries)
        successful_transaction = (journal.get('transaction_id') == staging.name)
        if not successful_transaction:
            info['conflicts'].append(('*', f'transaction-mismatch: journal={journal.get("transaction_id")!r}'))
        for e in entries:
            if not isinstance(e, dict):
                continue
            rel = e.get('rel')
            if not isinstance(rel, str):
                continue
            if rel.startswith('/') or '..' in rel.split('/'):
                info['conflicts'].append((rel, 'unsafe-rel'))
                continue
            hash_ = e.get('sha256') or e.get('hash')
            if not isinstance(hash_, str):
                info['conflicts'].append((rel, 'no-hash'))
                continue
            state = e.get('state')
            entry = {'hash': hash_, 'size': e.get('size'),
                     'source': 'journal',
                     'verified': (state == JOURNAL_VERIFIED),
                     'journal_state': state}
            # Manifest entry wins on hash; journal supplies anything missing
            if rel in preserved and preserved[rel].get('source') == 'manifest':
                # manifest hash wins — but verify journal corroborates
                if preserved[rel]['hash'] != hash_:
                    info['conflicts'].append((rel, 'sha-mismatch-manifest-vs-journal'))
                continue
            if not successful_transaction:
                # journal belongs to a different transaction — do not trust it
                info['conflicts'].append((rel, 'wrong-transaction'))
                continue
            preserved[rel] = entry
        # count verified journal entries
        info['journal_verified'] = sum(1 for e in entries if isinstance(e, dict)
                                       and e.get('state') == JOURNAL_VERIFIED)
    elif journal_err:
        info['journal_state'] = 'unreadable'
        info['journal_error'] = journal_err
        info['journal_unreadable'] = True

    return preserved, info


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


def _read_manifest(d):
    """Read the manifest from a staging directory.  Returns a dict or None."""
    manifest_path = d / MANIFEST_NAME
    if not manifest_path.exists():
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        return manifest if isinstance(manifest, dict) else None
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return None


def _staging_leftover_report(out_dir, grace_seconds=DEFAULT_STALE_GRACE_SECONDS):
    """Classify every `.staging-*` directory directly under out_dir.

    Read-only.  Never deletes anything.  Returns a list of dicts with
    classification, safe_to_clean flag, reason and manifest evidence.

    Classifications:
      'active'               — manifest names a live pid; do NOT touch.
      'recovery_required'    — backups preserved (v2 manifest with backed_up
                              entries, or backups present on disk); the staging
                              dir holds recoverable evidence. NEVER auto-clean.
      'abandoned'            — pid is dead (POSIX) or older than the grace
                              period (Windows fallback); may be cleanable only
                              if no backups.
      'ambiguous'            — no/unreadable manifest, or age cannot be proven
                              safe.  NEVER cleanable.  Manual review required.
    """
    now = datetime.now(timezone.utc)
    leftovers = []
    for d in sorted(out_dir.glob(STAGING_PREFIX + '*')):
        if not d.is_dir():
            continue
        files_on_disk = [p for p in d.rglob('*') if p.is_file()]
        staged_files = len(files_on_disk)
        backups_dir = d / '.backups'
        backup_files = [p for p in backups_dir.rglob('*') if p.is_file()] if backups_dir.exists() else []
        has_backups = bool(backup_files)
        manifest = _read_manifest(d)
        pid = manifest.get('pid') if isinstance(manifest, dict) else None
        stage = manifest.get('stage') if isinstance(manifest, dict) else None
        created_at = manifest.get('created_at') if isinstance(manifest, dict) else None
        # journal evidence (Mission 028) — reported, never trusted alone
        journal, journal_err = _read_journal(d)
        journal_verified = 0
        journal_state = 'missing'
        journal_pid = None
        if journal:
            journal_state = 'ok'
            journal_pid = journal.get('pid')
            journal_verified = sum(1 for e in (journal.get('entries') or [])
                                   if isinstance(e, dict) and e.get('state') == JOURNAL_VERIFIED)
        elif journal_err is not None:
            journal_state = 'unreadable'
        pid = pid or journal_pid
        unresolved = (manifest or {}).get('unresolved', []) or [] if isinstance(manifest, dict) else []
        backed_up_info = (manifest or {}).get('backed_up', {}) or {} if isinstance(manifest, dict) else {}
        journal_entries = (journal or {}).get('entries', []) if journal else []
        journal_has_backups = any(
            isinstance(e, dict)
            and e.get('state') in (JOURNAL_PREPARED, JOURNAL_VERIFIED)
            for e in journal_entries)

        classification = 'ambiguous'
        reason = 'no manifest or unreadable manifest — cannot prove the staging directory is abandoned'
        safe_to_clean = False

        if isinstance(manifest, dict):
            if stage in (STG_RECOVERY_REQUIRED,):
                classification = 'recovery_required'
                reason = f'manifest stage=RECOVERY_REQUIRED ({len(unresolved)} unresolved file(s)) — backups preserved, manual recovery required'
            elif stage in (STG_COMMITTED,):
                # Publication completed; staging retained only because cleanup
                # failed or was interrupted.  Staged files are gone; backups
                # hold pre-existing originals that are NO LONGER needed.
                # Verify published files (hash vs manifest) before cleaning.
                classification = 'committed_cleanup_pending'
                reason = 'publication committed but staging retained (cleanup failed or interrupted) — verify published files, then clean'
            elif stage in (STG_RECOVERED,):
                # Rollback verified already (all originals restored); staging
                # retained only because cleanup failed or was interrupted.
                classification = 'verified_recovered_cleanup_pending'
                reason = 'rollback verified but staging retained (cleanup failed or interrupted) — safe to clean'
            elif backed_up_info or has_backups or journal_has_backups:
                # Pre-existing originals are preserved — this is recoverable
                # evidence and must never be auto-cleaned.
                classification = 'recovery_required'
                if unresolved:
                    reason = f'manifest lists {len(unresolved)} unresolved file(s) — backups preserved, manual recovery required'
                elif journal_has_backups:
                    reason = f'journal lists {len(journal_entries)} backup intent(s) — manual recovery required'
                else:
                    reason = f'backups present ({len(backup_files)} file(s)) — manual recovery required'
            elif stage in (STG_STAGING, STG_STAGED, STG_VALIDATED, STG_BACKED_UP, STG_PUBLISHING, STG_ROLLING_BACK):
                # Mid-transaction staging with no recorded backups: the pid
                # check decides.
                alive = _classify_pid_alive(pid)
                if alive is True:
                    classification = 'active'
                    reason = f'pid {pid} is alive — do NOT touch'
                elif alive is False:
                    classification = 'abandoned'
                    reason = f'pid {pid} is dead (stage: {stage})'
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
                        safe_to_clean = True
                    elif created is not None:
                        reason = 'pid check unavailable and manifest too recent to prove abandoned'
                        classification = 'ambiguous'
                    else:
                        reason = 'manifest timestamp invalid or missing'
                        classification = 'ambiguous'
            else:
                # stage is unknown (e.g. version-1 manifest or future value)
                alive = _classify_pid_alive(pid)
                if alive is True:
                    classification = 'active'
                    reason = f'pid {pid} is alive — do NOT touch'
                elif alive is False:
                    classification = 'abandoned'
                    reason = f'pid {pid} is dead (stage: {stage or "unknown"})'
                    safe_to_clean = True
                else:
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
                        safe_to_clean = True
                    elif created is not None:
                        reason = 'pid check unavailable and manifest too recent to prove abandoned'
                        classification = 'ambiguous'
                    else:
                        reason = 'manifest timestamp invalid or missing'
                        classification = 'ambiguous'
        else:
            # No manifest (version-1 handmade cases) — conservative behavior.
            reason = 'no manifest or unreadable manifest — cannot prove the staging directory is abandoned'
            classification = 'ambiguous'
            safe_to_clean = False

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
            'unresolved': list(unresolved),
            'version': manifest.get('version') if isinstance(manifest, dict) else None,
            'journal_state': journal_state,
            'journal_verified': journal_verified,
            'journal_pid': journal_pid,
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
    """Publish artifacts from a staging directory with a verified rollback path.

    artifact_specs: list of dicts:
        {'rel': str,            # relative path under out_dir, e.g. 'api-catalog/api-inventory.json'
         'kind': 'json'|'text', # write kind
         'payload': object}     # payload to write

    Transaction states (recorded in the manifest inside the staging directory):
        STAGING -> STAGED -> VALIDATED -> BACKED_UP -> PUBLISHING -> COMMITTED

    On failure at any point the pre-existing files are restored from the
    preserved backups (atomic per-file replace + SHA-256 verification of each
    restored file against the hash recorded at backup time).  Backups are NEVER
    deleted while restoration is incomplete or uncertain:

      - staging dir + backups are retained until every preserved original is
        restored AND verified (hash matches the recorded original hash).
      - any rollback error → staging retained; exit 2 with ROLLBACK FAILED.
      - cleanup cannot overwrite or hide the original publication error.
      - a leftover STAGING dir with backups is classified RECOVERY_REQUIRED
        and must never be auto-cleaned.

    Final state of the destination on success: every target file replaced by
    the staged content (per-file atomic replace — NO cross-file atomicity).
    The staging dir is deleted only when the transaction committed, or after a
    fully verified rollback (all backups restored, all restored files verified).

    SIGINT/SIGKILL mid-transaction leaves staging behind (by design); the
    manifest + backups make the interrupted state discoverable and the
    documented recovery procedure (--restore-backups) restores it.

    Guarantees: staged files are fully written and validated before any
    target is replaced; no file is ever truncated/partial; pre-existing files
    are preserved on failure; no backup is ever silently deleted; leftover
    staging is reported loudly, never hidden.
    Not guaranteed: cross-file atomicity (per-file atomic replace only);
    durability across power loss (no fsync directory entry).
    """
    staging = out_dir / f'{STAGING_PREFIX}{uuid.uuid4().hex[:8]}'
    created_at = datetime.now(timezone.utc).isoformat()
    manifest = {
        'version': MANIFEST_VERSION,
        'pid': os.getpid(),
        'created_at': created_at,
        'stage': STG_STAGING,
        'files': [spec['rel'] for spec in artifact_specs],
        'backed_up': {},      # rel -> {'hash': original sha256, 'size': bytes}
        'published': [],
        'restored': [],
        'unresolved': [],
        'rollback': 'none',
        'error': None,
        'cleanup_error': None,
    }
    staged_paths = []
    published = []

    def _write_manifest(stage=None):
        """Best-effort manifest write — never raises."""
        try:
            if not staging.exists():
                return
            if stage is not None:
                manifest['stage'] = stage
            atomic_write_json(staging / MANIFEST_NAME, manifest, indent=2, ensure_ascii=False)
        except Exception:
            pass

    try:
        # --- stage ----------------------------------------------------------
        _failpoint('staging_mkdir')
        staging.mkdir(parents=True, exist_ok=False)
        _write_manifest(STG_STAGING)
        _signal_marker('created')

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
        _write_manifest(STG_STAGED)
        _signal_marker('staged')

        # --- validate staged --------------------------------------------------
        _failpoint('staged_validation')
        _validate_staged([sp for sp, _ in staged_paths])
        _write_manifest(STG_VALIDATED)
        _signal_marker('validated')

        # --- backup existing targets (preserve on failure) --------------------
        # Crash consistency: every backup operation is journaled BEFORE the
        # original file is moved, verified afterward, and the manifest is only
        # updated after everything is verified.  A crash at ANY boundary leaves
        # either (a) the original in place (journal says 'prepared'), or
        # (b) a verified backup (journal says 'verified') — the recovery path
        # reconciles both with the filesystem.
        for i, (_, target_rel) in enumerate(staged_paths):
            _failpoint('backup', i)
            target = out_dir / target_rel
            if not target.exists():
                continue
            backup = staging / '.backups' / target_rel
            _failpoint('backup_mkdir', i)
            backup.parent.mkdir(parents=True, exist_ok=True)

            # hash + size of the ORIGINAL (must come from disk)
            _failpoint('hash_calc', i)
            original_hash = _sha256_file(target)
            original_size = target.stat().st_size

            # 1. Journal intent — durably recorded BEFORE any movement
            _signal_marker('journal_before_write', i)
            _journal_upsert(staging, target_rel, {
                'rel': target_rel,
                'size': original_size,
                'sha256': original_hash,
                'state': JOURNAL_PREPARED,
                'transaction_id': staging.name,
                'created_at': datetime.now(timezone.utc).isoformat(),
            }, signal_index=i)
            _signal_marker('journal_after_write', i)

            # 2. Move the original into the backup location
            _signal_marker('backup_before_move', i)
            _failpoint('backup_move', i)
            shutil.move(str(target), str(backup))
            _fsync_and_report(staging, None)
            _signal_marker('backup_after_move', i)

            # 3. Verify the backup against the recorded hash
            _failpoint('verify', i)
            journal_ok = _journal_verify_and_update(staging, target_rel, {'hash': original_hash},
                                                    signal_index=i)
            if not journal_ok:
                # Backup moved but verification failed — NEVER present this as
                # "backed up".  Raise so the failure path retains evidence.
                raise ValueError(f'backup verification failed for {target_rel}')
            _signal_marker('journal_after_verify', i)

            # 4. Record verified backup in the manifest (in-memory)
            manifest['backed_up'][target_rel] = {
                'hash': original_hash, 'size': original_size,
            }
        has_any_backed_up = bool(manifest['backed_up'])
        if has_any_backed_up:
            _write_manifest(STG_BACKED_UP)
        _signal_marker('backed_up')

        # --- publish (atomic per-file) ---------------------------------------
        manifest['published_hashes'] = {}
        _write_manifest(STG_PUBLISHING)
        _signal_marker('publishing')
        for i, (staged, target_rel) in enumerate(staged_paths):
            # 'publish_first' fires on the first replace; 'publish_later' on any
            # subsequent replace (i >= 1) — at least one replacement succeeds
            # before a later-stage failure.
            _failpoint('publish_first' if i == 0 else 'publish_later')
            _signal_marker('publish_first' if i == 0 else 'publish_later', i)
            target = out_dir / target_rel
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(str(staged), str(target))
            published.append(target_rel)
            manifest['published'].append(target_rel)
            manifest['published_hashes'][target_rel] = _sha256_file(target)

        # --- success path: verify, commit, cleanup ---------------------------
        manifest['stage'] = STG_COMMITTED
        atomic_write_json(staging / MANIFEST_NAME, manifest, indent=2, ensure_ascii=False)
        _signal_marker('committed')
        _signal_marker('cleanup')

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
            print(f'  BACKUPS INSIDE: {len(manifest.get("backed_up", {}))} pre-existing file(s) — verify the published artifacts, then clean up manually or use --restore-backups.', file=sys.stderr)
            print('  Publication IS complete — the artifacts are in place.', file=sys.stderr)
            manifest['cleanup_error'] = cleanup_err
            _write_manifest()
        return published

    except Exception as exc:
        # --- failure path: restore pre-existing files, retain evidence -------
        manifest['error'] = str(exc)
        manifest['stage'] = STG_ROLLING_BACK

        # Build the authoritative preservation set from the journal (durability)
        # and the in-memory manifest.  The journal may know about backups that
        # were verified but never recorded in the manifest (interrupted before
        # the manifest write) — never lose track of preserved originals.
        preserved, _ = _reconcile_preserve(staging, manifest=manifest)
        _write_manifest(STG_ROLLING_BACK)
        rollback_errors = []
        restore_idx = 0

        for rel, info in list(preserved.items()):
            restore_idx += 1
            try:
                _failpoint('rollback', restore_idx - 1)
                ok, reason = _restore_one_backup(staging, out_dir, rel, info)
            except Exception as rb_exc:
                ok, reason = False, str(rb_exc)
            if ok:
                manifest['restored'].append(rel)
                manifest['unresolved'] = [r for r in manifest['unresolved'] if r != rel]
                # Mark the backup consumed — journal records the restore
                if not (staging / '.backups' / rel).exists():
                    try:
                        _journal_update(staging, rel, {'state': 'restored'})
                    except Exception:
                        pass
            else:
                manifest['unresolved'].append(rel)
                rollback_errors.append((rel, reason or 'restore failed'))
            # Persist progress after each restore attempt — never hide it
            _write_manifest()
            # Deterministic post-restore interruption hook.
            _signal_marker('rollback_after', restore_idx - 1)

        if not manifest['unresolved']:
            # Rollback verified — staging can be deleted safely
            manifest['rollback'] = 'success'
            manifest['stage'] = STG_RECOVERED
            _write_manifest()
            cleanup_err = None
            try:
                _failpoint('cleanup')
                ok, err = _cleanup_staging(staging)
                if not ok:
                    cleanup_err = err
            except Exception as exc2:
                cleanup_err = str(exc2)
        else:
            # Incomplete recovery — NEVER delete the staging directory.
            manifest['rollback'] = 'partial' if manifest['restored'] else 'failed'
            manifest['stage'] = STG_RECOVERY_REQUIRED
            _write_manifest()
            cleanup_err = 'unresolved backups — staging retained for recovery'
            ok = False

        # --- report: original error FIRST, then rollback results, then cleanup ---
        print(f"ERROR: extraction failed — publication aborted: {exc}", file=sys.stderr)
        if published:
            print(f"  published before failure (rolled back if backed up): {published}", file=sys.stderr)
        if rollback_errors:
            print('  ROLLBACK INCOMPLETE — pre-existing files NOT restored:', file=sys.stderr)
            for rel, rb_exc in rollback_errors:
                print(f"  ROLLBACK FAILED for {rel}: {rb_exc}", file=sys.stderr)
            print('  Manual recovery required — inspect staging and use --restore-backups.', file=sys.stderr)
        if cleanup_err:
            print(f"  STAGING LEFT BEHIND: {staging} — manual recovery required; see research/scripts/EXTRACTOR_USAGE.md.", file=sys.stderr)
            print(f"  ({cleanup_err})", file=sys.stderr)
        print('  Nothing outside the destination directory was deleted.', file=sys.stderr)
        raise SystemExit(2)




def _recover_backups(out_dir, dry_run=False):
    """Recover pre-existing originals preserved in staging backups.

    For every leftover staging directory this function does one of:
      - restore every recorded backup (hash-verified before and after),
        then clean the staging directory; or
      - verify a committed publication's published artifacts against the
        recorded hashes, then clean the staging directory; or
      - verify a verified-recovery leftover's restored targets, then clean; or
      - report the state as unresolved (corrupt/missing backup, missing
        manifest, version mismatch) and KEEP the staging directory.

    Never deletes unverified or ambiguous evidence.  Never publishes anything.

    Returns (cleaned, manual, plan):
      cleaned — list of staging dir names fully verified + removed
      manual  — list of (name, reason) that must not be cleaned
      plan    — list of human-readable lines (dry-run mode)
    """
    cleaned = []
    manual = []
    plan = []

    for leftover in _staging_leftover_report(out_dir):
        d = leftover['dir']
        name = d.name
        cls = leftover['classification']
        manifest = _read_manifest(d)
        journal, journal_err = _read_journal(d)

        # --- Safety: never recover a live process's staging ------------------
        # Manifest-pid or journal-pid alive → the transaction may be in flight.
        mrefs = []
        if isinstance(manifest, dict):
            mrefs.append(manifest.get('pid'))
        if isinstance(journal, dict):
            mrefs.append(journal.get('pid'))
        live_pid = None
        for pid in mrefs:
            if _classify_pid_alive(pid) is True:
                live_pid = pid
                break
        if live_pid is not None:
            manual.append((name, f'active staging — pid {live_pid} is alive, do NOT touch'))
            continue

        if journal_err is not None and journal is None and manifest is None:
            manual.append((name, 'no manifest and no readable journal — cannot verify recovery'))
            continue

        version = (manifest or {}).get('version')
        if manifest is not None and version != MANIFEST_VERSION:
            # Unsupported manifest version — only journal-based evidence is usable.
            if journal is None:
                manual.append((name,
                               f'manifest version {version!r} — no journal evidence; manual recovery required'))
                continue

        backed_up = (manifest or {}).get('backed_up') or {}
        published_hashes = (manifest or {}).get('published_hashes') or {}

        # State 1: committed publication whose cleanup failed/was interrupted.
        # Staged files are already in place; .backups holds originals that are
        # no longer needed.  Verify the published artifacts hash-match the
        # recorded commit hashes, then clean.  Requires a v2 manifest.
        if cls == 'committed_cleanup_pending':
            if manifest is None or version != MANIFEST_VERSION:
                manual.append((name, 'committed staging without a v2 manifest — cannot verify recovery'))
                continue
            targets_ok = bool(published_hashes)
            for rel, h in published_hashes.items():
                target = out_dir / rel
                if not target.exists() or _sha256_file(target) != h:
                    targets_ok = False
                    break
            if targets_ok:
                if dry_run:
                    plan.append(f'{name}: would clean (published files verified — {len(published_hashes)} file(s))')
                    continue
                try:
                    shutil.rmtree(d)
                    cleaned.append(name)
                except OSError as exc:
                    manual.append((name, f'cleanup failed: {exc}'))
                continue
            manual.append((name, 'committed staging retained but published files fail hash verification — manual recovery required'))
            continue

        # State 2: verified-recovery leftover (rollback already completed and
        # verified; staging retained only because cleanup failed/was interrupted).
        if cls == 'verified_recovered_cleanup_pending':
            targets_ok = True
            for rel, info in backed_up.items():
                target = out_dir / rel
                if not target.exists() or _sha256_file(target) != info.get('hash'):
                    targets_ok = False
                    break
            if targets_ok:
                if dry_run:
                    plan.append(f'{name}: would clean (verified recovery — no unresolved backups)')
                    continue
                try:
                    shutil.rmtree(d)
                    cleaned.append(name)
                except OSError as exc:
                    manual.append((name, f'cleanup failed: {exc}'))
                continue
            manual.append((name, 'verified-recovery staging retained but targets fail hash verification — manual recovery required'))
            continue

        # State 3: recovery-required / mid-transaction — restore every recorded
        # backup.  The preservation set is reconciled across the manifest AND
        # the backup journal so no verified original is ever lost track of.
        preserved, reconcile_info = _reconcile_preserve(d, manifest=manifest)
        if not preserved:
            manual.append((name, 'no backups recorded — nothing to restore (may be safe to clean manually)'))
            continue
        unresolved = []
        restore_idx = 0
        for rel, info in preserved.items():
            restore_idx += 1
            if not dry_run:
                _failpoint('recovery_restore', restore_idx - 1)
                _signal_marker('recovery_entry', restore_idx - 1)
            backup = d / '.backups' / rel
            target = out_dir / rel
            if dry_run:
                # Report intent only — dry-run never restores
                if backup.exists() and _sha256_file(backup) == info.get('hash'):
                    continue
                if target.exists() and _sha256_file(target) == info.get('hash'):
                    continue
                unresolved.append((rel, 'backup missing and target not verified'))
                continue
            try:
                ok, reason = _restore_one_backup(d, out_dir, rel, info)
            except Exception as exc:
                ok, reason = False, str(exc)
            if not ok:
                unresolved.append((rel, reason or 'restore failed'))
            else:
                # Only mark 'restored' when the backup was consumed or already
                # absent — a redundant backup (original intact) must not be
                # presented as restored.
                if not (d / '.backups' / rel).exists():
                    try:
                        _journal_update(d, rel, {'state': 'restored'})
                    except Exception:
                        pass
            if not dry_run:
                _signal_marker('recovery_after_restore', restore_idx - 1)
        if unresolved:
            manual.append((name, 'unresolved files: ' + '; '.join(f'{rel} ({r})' for rel, r in unresolved)))
            # Persist progress — never hide it
            try:
                manifest = _read_manifest(d) or {}
                manifest['unresolved'] = [r for r, _ in unresolved]
                manifest['stage'] = STG_RECOVERY_REQUIRED
                atomic_write_json(d / MANIFEST_NAME, manifest, indent=2, ensure_ascii=False)
            except Exception:
                pass
            continue
        if dry_run:
            plan.append(f'{name}: would restore and clean ({len(preserved)} backed-up file(s), hash-verified)')
            continue
        _failpoint('recovery_cleanup')
        _signal_marker('recovery_before_cleanup')
        try:
            shutil.rmtree(d)
            cleaned.append(name)
        except OSError as exc:
            manual.append((name, f'cleanup failed: {exc}'))

    return cleaned, manual, plan


def main():
    import argparse

    parser = argparse.ArgumentParser(
        description='Extract the full API/MCP catalog from README.md into '
                    'structured JSON/CSV. Non-destructive by default.')
    parser.add_argument(
        'readme',
        nargs='?',
        default=None,
        help='Path to the README.md to extract (required unless --restore-backups is passed)')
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
    parser.add_argument(
        '--restore-backups',
        action='store_true',
        help='Standalone recovery: restore pre-existing originals preserved in staging '
             'backups left by an interrupted or failed publication. Verifies every backup '
             '(SHA-256) before restoring it, restores originals atomically, and only then '
             'cleans the staging directory. Never publishes anything. Corrupt, missing or '
             'unverifiable staging is preserved and reported (exit 5).')
    args = parser.parse_args()

    if args.restore_backups:
        out_dir = Path(args.out_dir)
        leftovers = _staging_leftover_report(out_dir)
        if not leftovers:
            print('[--restore-backups] no staging directories found — nothing to restore.')
            return
        print(f'[--restore-backups] {len(leftovers)} staging director(y|ies) found — recovering:')
        for l in leftovers:
            print(f'  {l["dir"].name}: {l["classification"]} — {l["reason"]} ({l["staged_files"]} file(s), has_backups={l["has_backups"]})')
        if args.dry_run:
            print('[--restore-backups] dry-run — nothing will be modified. Re-run without --dry-run to restore.')
            return
        with _publish_lock(out_dir):
            cleaned, manual, plan = _recover_backups(out_dir)
        for name in cleaned:
            print(f'[--restore-backups] verified + cleaned staging: {name}')
        if manual:
            print(f'[--restore-backups] MANUAL RECOVERY REQUIRED ({len(manual)} staging director(y|ies)):', file=sys.stderr)
            for name, reason in manual:
                print(f'  {name}: {reason}', file=sys.stderr)
            print('  Backups and evidence are preserved in the staging directory(ies) above.', file=sys.stderr)
            print('  Re-run with --restore-backups after records are repaired; never delete', file=sys.stderr)
            print('  staging manually unless you have verified every file is either restored', file=sys.stderr)
            print('  or no longer needed. Documentation: research/scripts/EXTRACTOR_USAGE.md', file=sys.stderr)
            raise SystemExit(5)
        if not cleaned:
            print('[--restore-backups] nothing cleaned — nothing left to restore.')
        return

    if not args.readme:
        parser.error('a README.md path is required unless --restore-backups is passed')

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
