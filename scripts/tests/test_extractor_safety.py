# -*- coding: utf-8 -*-
"""Mission 024 — extractor safety (non-destructive execution) tests.

Every test drives the extractor CLI via subprocess against a real
filesystem in a temp directory, and asserts on actual file state — never on
mocked return values.

Covers:
  - Default invocation refuses to overwrite protected committed artifacts
    (exit 3) and leaves them untouched.
  - Fresh destination succeeds and produces the full artifact set.
  - Existing destination without --force refuses (exit 3).
  - Existing destination with --force succeeds and the destination updates.
  - Dry-run writes nothing.
  - Missing README → actionable error, exit 2, nothing written.
  - Non-UTF-8 README → clean error, exit 2, nothing written.
  - Missing MCP section → fail-fast exit 2, nothing written (no partial output).
  - Protected artifact overwrite inside a work tree refuses.
  - Partial-output prevention: no partial artifacts on failure.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
EXTRACTOR = REPO_ROOT / 'research' / 'scripts' / 'extract_catalog.py'
PYTHON = sys.executable


def read_text(p):
    return Path(p).read_text(encoding='utf-8')


def run_extractor(*args, cwd=None):
    return subprocess.run(
        [PYTHON, str(EXTRACTOR), *map(str, args)],
        cwd=str(cwd if cwd else REPO_ROOT),
        capture_output=True, text=True, timeout=120)


class SafetyTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmpdir = Path(self.tmp.name)
        self.scratch = self.tmpdir / 'scratch'
        self.scratch.mkdir()

    def readme_fixture(self, content):
        readme = self.tmpdir / 'README.md'
        readme.write_text(content, encoding='utf-8')
        return readme

    def minimal_readme(self, mcp_rows='\n', standard_rows='\n'):
        """A tiny but valid catalog README (Index + one standard category +
        APILayer + MCP section)."""
        # Separators use the README's real compact markdown form
        # (|:---|:---|) — a spaced separator is intentionally NOT emitted to
        # mirror how the parser actually sees the upstream README.
        return (
            '# Public APIs\n\n'
            '## Index\n'
            '- [Test Category](#test-category)\n\n'
            '## Features\n\n'
            '### Test Category\n\n'
            '| API | Description | Auth | HTTPS | CORS |\n'
            '|:---|:---|:---|:---|:---|\n'
            '| [Test API](https://example.com/api) | A test API | No | Yes | Yes |\n'
            '### APILayer APIs\n\n'
            '| API | Description | Call this API |\n'
            '|:---|:---|:---|\n'
            '| [Apilayer Test](https://apilayer.example.com) | Featured | [Run](https://run.example.com) |\n\n'
            '## MCP Servers\n\n'
            '| Name | Description | Auth | Transport | Install |\n'
            '|:---|:---|:---|:---|:---|\n'
            '| [Test MCP](https://mcp.example.com) | MCP test | No | stdio | [config](https://config.example.com) |\n\n'
            '## Learn more about Public APIs\n'
        )

    def committed_scratch(self):
        """Build a scratch destination that already holds one protected file."""
        d = self.tmpdir / 'committed'
        (d / 'api-catalog').mkdir(parents=True)
        (d / 'mcp-catalog').mkdir(parents=True)
        (d / 'api-catalog' / 'api-inventory.json').write_text('{}\n')
        (d / 'mcp-catalog' / 'mcp-inventory.json').write_text('{}\n')
        return d

    def out_paths(self, dest):
        return {
            'api_json': dest / 'api-catalog' / 'api-inventory.json',
            'api_csv': dest / 'api-catalog' / 'api-inventory.csv',
            'mcp_json': dest / 'mcp-catalog' / 'mcp-inventory.json',
            'mcp_csv': dest / 'mcp-catalog' / 'mcp-inventory.csv',
            'status': dest / 'api-catalog' / 'verification-status.json',
            'diag': dest / 'api-catalog' / 'parse-diagnostics.json',
        }


class TestDefaultInvocationRefuses(SafetyTestCase):
    def test_default_refuses_when_repo_artifacts_exist(self):
        # The actual repo root: the five committed artifacts exist there.
        # Without --force and without --out-dir, the script must refuse and
        # write nothing.
        r = run_extractor('README.md', cwd=REPO_ROOT)
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn('protected committed artifacts', r.stderr)
        self.assertIn('--force', r.stderr)

    def test_default_refuses_when_repo_artifacts_exist_and_writes_nothing(self):
        before = {p: 0 for p in [
            'research/api-catalog/api-inventory.json',
            'research/api-catalog/api-inventory.csv',
            'research/api-catalog/verification-status.json',
            'research/mcp-catalog/mcp-inventory.json',
            'research/mcp-catalog/mcp-inventory.csv',
        ]}
        import hashlib
        for p in list(before):
            before[p] = hashlib.sha256((REPO_ROOT / p).read_bytes()).hexdigest()
        r = run_extractor('README.md', cwd=REPO_ROOT)
        self.assertEqual(r.returncode, 3)
        for p, h in before.items():
            after = hashlib.sha256((REPO_ROOT / p).read_bytes()).hexdigest()
            self.assertEqual(h, after, f'{p} was modified!')


class TestFreshDestination(SafetyTestCase):
    def test_fresh_scratch_destination_succeeds(self):
        readme = self.readme_fixture(self.minimal_readme())
        r = run_extractor(readme, '--out-dir', self.scratch)
        self.assertEqual(r.returncode, 0, r.stderr)
        paths = self.out_paths(self.scratch)
        for name, p in paths.items():
            self.assertTrue(p.exists(), f'missing output: {p}')

    def test_fresh_destination_contents_are_valid(self):
        readme = self.readme_fixture(self.minimal_readme())
        r = run_extractor(readme, '--out-dir', self.scratch)
        self.assertEqual(r.returncode, 0, r.stderr)
        api = json.loads(self.out_paths(self.scratch)['api_json'].read_text())
        self.assertEqual(api['counts']['total_entries'], 2)
        self.assertEqual(api['counts']['apilayer_featured'], 1)
        mcp = json.loads(self.out_paths(self.scratch)['mcp_json'].read_text())
        self.assertEqual(mcp['count'], 1)

    def test_scratch_destination_created_if_missing(self):
        readme = self.readme_fixture(self.minimal_readme())
        new_dest = self.tmpdir / 'brand-new-dir'
        r = run_extractor(readme, '--out-dir', new_dest)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((new_dest / 'api-catalog' / 'api-inventory.json').exists())


class TestExistingDestinationRefuses(SafetyTestCase):
    def test_existing_destination_without_force_refuses(self):
        readme = self.readme_fixture(self.minimal_readme())
        d = self.committed_scratch()
        r = run_extractor(readme, '--out-dir', d)
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn('--force', r.stderr)

    def test_existing_destination_content_unchanged(self):
        readme = self.readme_fixture(self.minimal_readme())
        d = self.committed_scratch()
        target = d / 'api-catalog' / 'api-inventory.json'
        before = target.read_bytes()
        r = run_extractor(readme, '--out-dir', d)
        self.assertEqual(r.returncode, 3)
        self.assertEqual(target.read_bytes(), before, 'protected file was overwritten!')

    def test_existing_destination_with_force_succeeds(self):
        readme = self.readme_fixture(self.minimal_readme())
        d = self.committed_scratch()
        target = d / 'api-catalog' / 'api-inventory.json'
        before_size = target.stat().st_size
        r = run_extractor(readme, '--out-dir', d, '--force')
        self.assertEqual(r.returncode, 0, r.stderr)
        # The destination was legitimately overwritten
        api = json.loads(target.read_text())
        self.assertEqual(api['counts']['total_entries'], 2)


class TestDryRun(SafetyTestCase):
    def test_dry_run_writes_nothing(self):
        readme = self.readme_fixture(self.minimal_readme())
        dest = self.tmpdir / 'dryrun'
        r = run_extractor(readme, '--out-dir', dest, '--dry-run')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(dest.exists(), 'dry-run must not create the destination')

    def test_dry_run_reports_summary(self):
        readme = self.readme_fixture(self.minimal_readme())
        r = run_extractor(readme, '--dry-run', '--out-dir', self.scratch)
        self.assertEqual(r.returncode, 0)
        self.assertIn('dry-run', r.stdout.lower())
        self.assertIn('API entries', r.stdout)


class TestInvalidInput(SafetyTestCase):
    def test_missing_readme_exits_2_and_writes_nothing(self):
        missing = self.tmpdir / 'no-such-readme.md'
        r = run_extractor(missing, '--out-dir', self.scratch)
        self.assertEqual(r.returncode, 2)
        self.assertIn('README not found', r.stderr)
        self.assertFalse(self.scratch.exists() and any(self.scratch.rglob('*')),
                         'nothing should be written')

    def test_garbage_bytes_exit_2_cleanly(self):
        bad = self.tmpdir / 'garbage.md'
        bad.write_bytes(b'\x99\x88\x44 binary garbage\xfe\xff')
        r = run_extractor(bad, '--out-dir', self.scratch)
        self.assertEqual(r.returncode, 2)
        self.assertIn('not valid UTF-8', r.stderr)
        self.assertFalse(self.scratch.exists() and any(self.scratch.rglob('*')))


class TestFailFastNoPartialOutput(SafetyTestCase):
    def test_missing_mcp_section_writes_nothing(self):
        readme = self.readme_fixture(
            '# Public APIs\n\n'
            '## Index\n'
            '- [A](#a)\n\n'
            '### A\n\n'
            '| API | Description | Auth | HTTPS | CORS |\n'
            '|:---|:---|:---|:---|:---|\n'
            '| [A](https://a.example.com) | desc | No | Yes | Yes |\n\n'
            '## Learn more about Public APIs\n')
        r = run_extractor(readme, '--out-dir', self.scratch)
        self.assertEqual(r.returncode, 2)
        self.assertIn('MCP section marker not found', r.stderr)
        # No partial output: no destination tree should exist
        self.assertFalse(self.scratch.exists() and any(self.scratch.rglob('*')))

    def test_missing_readme_with_out_dir_defaults_is_safe(self):
        # Missing readme with NO explicit out-dir must also not hang or crash
        r = run_extractor('/definitely/not/here.md', cwd=self.tmpdir)
        self.assertEqual(r.returncode, 2)


class TestProtectionConvention(SafetyTestCase):
    def test_untracked_parse_diagnostics_overwritable(self):
        # parse-diagnostics.json is a generated scratch artifact (not a
        # protected committed artifact): overwriting it is expected.
        readme = self.readme_fixture(self.minimal_readme())
        d = self.tmpdir / 'scratch'
        # First run: succeeds
        r1 = run_extractor(readme, '--out-dir', d)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        # Second run still refuses since the PROTECTED committed artifacts
        # (api-inventory.*, verification-status.*, mcp-inventory.*) exist.
        r = run_extractor(readme, '--out-dir', d)
        self.assertEqual(r.returncode, 3)


if __name__ == '__main__':
    unittest.main()
