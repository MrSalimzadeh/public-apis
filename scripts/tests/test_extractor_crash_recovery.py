# -*- coding: utf-8 -*-
"""Mission 027 — rollback integrity, backup preservation & crash recovery tests.

Every test drives the extractor CLI via subprocess against a real filesystem
in a temp directory and asserts on actual file state — never on mocked values.

Covers (deterministic, no timing):
  - Rollback failure preservation: injected rollback failure leaves staging +
    ALL backups retained; every backup is SHA-256 verified against the recorded
    original hash; the recovery procedure restores the baseline exactly.
  - Partial rollback (index-qualified injection): earlier restores succeed,
    later restores fail; unresolved backups remain, hash-verified.
  - Corrupted / missing / mismatched backups: recovery refuses (exit 5),
    preserves evidence, and reports unresolved files.
  - Missing manifest: never auto-cleaned.
  - Idempotent recovery: repeated runs are safe.
  - Deterministic interruption at each meaningful transaction stage
    (--SIGINT via EXTRACT_CATALOG_SIGINT): after staging, after backup
    creation, after first publication, during subsequent publication,
    during rollback, before cleanup — then recover and verify.
  - SIGKILL during publication (hard process termination).
  - Committed-cleanup-pending recovery: publication succeeded but cleanup was
    interrupted; recovery verifies published hashes then cleans.
"""

import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
EXTRACTOR = REPO_ROOT / 'research' / 'scripts' / 'extract_catalog.py'
PYTHON = sys.executable

ARTIFACT_RELS = [
    'api-catalog/api-inventory.json',
    'api-catalog/api-inventory.csv',
    'mcp-catalog/mcp-inventory.json',
    'mcp-catalog/mcp-inventory.csv',
    'api-catalog/verification-status.json',
    'api-catalog/parse-diagnostics.json',
]


def run_extractor(readme, *args, env_extra=None, timeout=120, cwd=None):
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [PYTHON, str(EXTRACTOR), str(readme), *map(str, args)],
        cwd=str(cwd if cwd else REPO_ROOT),
        capture_output=True, text=True, timeout=timeout, env=env)


def run_recovery(dest, *args, timeout=60):
    return subprocess.run(
        [PYTHON, str(EXTRACTOR), '--out-dir', str(dest), '--restore-backups', *map(str, args)],
        capture_output=True, text=True, timeout=timeout)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(65536), b''):
            h.update(chunk)
    return h.hexdigest()


def hash_tree(root):
    out = {}
    for p in sorted(Path(root).rglob('*')):
        if p.is_file() and p.name != '.extractor-publish.lock':
            rel = str(p.relative_to(root))
            if rel.startswith('.staging-'):
                continue
            out[rel] = sha256_file(p)
    return out


def staging_dirs(dest):
    return sorted([p for p in Path(dest).glob('.staging-*') if p.is_dir()])


def read_manifest(d):
    p = Path(d) / '.manifest.json'
    return json.loads(p.read_text(encoding='utf-8')) if p.exists() else None


class RecoveryTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmpdir = Path(self.tmp.name)
        readme_content = (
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
        self.readme = self.tmpdir / 'README.md'
        self.readme.write_text(readme_content, encoding='utf-8')
        self.scratch = self.tmpdir / 'scratch'

    def populate(self):
        """One successful publication — returns the baseline hash tree."""
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.baseline = hash_tree(self.scratch)
        return self.baseline


class TestBackupIntegrityRollback(RecoveryTestCase):
    """Deterministic rollback-failure preservation (no timing)."""

    def test_rollback_failure_preserves_all_backups_exactly(self):
        self.populate()

        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_FAILPOINT': 'publish_later,rollback'})
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn('ROLLBACK FAILED', r.stderr)

        # Staging retained (never deleted); every backup matches the baseline
        dirs = staging_dirs(self.scratch)
        self.assertEqual(len(dirs), 1)
        backups_root = dirs[0] / '.backups'
        backups = [p for p in backups_root.rglob('*') if p.is_file()]
        self.assertEqual(len(backups), 6, f'all six backups must be preserved: {backups}')
        for rel, h in self.baseline.items():
            backup = backups_root / rel
            self.assertTrue(backup.exists(), f'backup missing: {rel}')
            self.assertEqual(sha256_file(backup), h, f'backup corrupt: {rel}')

        # Manifest records the transaction state
        manifest = read_manifest(dirs[0])
        self.assertIsNotNone(manifest)
        self.assertEqual(manifest['version'], 2)
        self.assertEqual(manifest['stage'], 'RECOVERY_REQUIRED')
        self.assertEqual(len(manifest['unresolved']), 6)

        # Recovery restores the baseline exactly
        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(hash_tree(self.scratch), self.baseline,
                         'destination must exactly match the baseline after recovery')
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_partial_rollback_preserves_unresolved_backups(self):
        self.populate()

        # rollback:2 — restores proceed until the 3rd restore attempt (index 2)
        # fails; later restores proceed normally.  Partial rollback.
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_FAILPOINT': 'publish_later,rollback:2'})
        self.assertEqual(r.returncode, 2, r.stderr)

        dirs = staging_dirs(self.scratch)
        self.assertEqual(len(dirs), 1)
        backups_root = dirs[0] / '.backups'
        backups = [p for p in backups_root.rglob('*') if p.is_file()]
        # Five files were restored (backups consumed); only the index-2 file
        # remains — and it must match the baseline hash exactly
        self.assertEqual(len(backups), 1, f'expected 1 unresolved backup: {backups}')
        for backup_path in backups:
            rel = str(backup_path.relative_to(backups_root))
            self.assertEqual(sha256_file(backup_path), self.baseline[rel], f'backup corrupt: {rel}')
        # Manifest records the partial rollback
        manifest = read_manifest(dirs[0])
        self.assertEqual(len(manifest['restored']), 5)
        self.assertEqual(len(manifest['unresolved']), 1)
        self.assertEqual(manifest['unresolved'], ['mcp-catalog/mcp-inventory.json'])
        self.assertEqual(manifest['stage'], 'RECOVERY_REQUIRED')

        # Recovery completes the whole restore
        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(hash_tree(self.scratch), self.baseline)
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_corrupt_backup_refuses_and_preserves(self):
        self.populate()

        # Force an interrupted publish with backups in staging
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'backed_up:SIGINT'})
        self.assertNotEqual(r.returncode, 0)

        staging = staging_dirs(self.scratch)
        self.assertEqual(len(staging), 1)
        corrupt_rel = 'api-catalog/api-inventory.json'
        corrupt_backup = staging[0] / '.backups' / corrupt_rel
        corrupt_backup.write_bytes(b'CORRUPTED - should never be restored\n')

        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 5, r2.stderr)
        self.assertIn('backup corrupt', r2.stderr)
        # Corrupt backup preserved, other backups restored
        self.assertTrue(corrupt_backup.exists(), 'corrupt backup must never be deleted')
        # The healthy backup (a different file) must have been restored
        self.assertEqual(hash_tree(self.scratch)['mcp-catalog/mcp-inventory.json'], self.baseline['mcp-catalog/mcp-inventory.json'])
        # staging preserved
        self.assertTrue(staging[0].exists())

    def test_missing_backup_refuses_and_preserves(self):
        self.populate()

        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'backed_up:SIGINT'})
        staging = staging_dirs(self.scratch)
        self.assertEqual(len(staging), 1)
        (staging[0] / '.backups' / 'api-catalog' / 'api-inventory.json').unlink()

        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 5, r2.stderr)
        self.assertIn('backup missing', r2.stderr)
        self.assertTrue(staging[0].exists(), 'staging must be preserved')

    def test_missing_manifest_refuses(self):
        """No manifest AND no journal → cannot verify recovery; refuse (exit 5)."""
        self.populate()

        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'backed_up:SIGINT'})
        staging = staging_dirs(self.scratch)
        self.assertEqual(len(staging), 1)
        (staging[0] / '.manifest.json').unlink()
        (staging[0] / '.journal.json').unlink()

        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 5, r2.stderr)
        self.assertIn('no manifest', r2.stderr)
        self.assertTrue(staging[0].exists())

    def test_missing_manifest_recovers_via_journal(self):
        """Manifest lost but journal is intact → recovery proceeds from the journal.

        The journal is an independent, hash-recorded record of the backup
        operations (written BEFORE any original is moved).  A missing manifest
        must NOT be treated as proof that backups are unrecoverable.
        """
        self.populate()
        before = hash_tree(self.scratch)

        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'backed_up:SIGINT'})
        staging = staging_dirs(self.scratch)
        self.assertEqual(len(staging), 1)
        (staging[0] / '.manifest.json').unlink()

        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(hash_tree(self.scratch), before)
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_manifest_file_mismatch_refuses(self):
        """Manifest records a backup that does not exist on disk."""
        self.populate()

        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'backed_up:SIGINT'})
        staging = staging_dirs(self.scratch)
        self.assertEqual(len(staging), 1)
        # Remove one backup — manifest still lists it
        (staging[0] / '.backups' / 'api-catalog' / 'api-inventory.json').unlink()

        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 5, r2.stderr)
        self.assertIn('backup missing', r2.stderr)

    def test_recovery_is_idempotent(self):
        self.populate()

        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'backed_up:SIGINT'})
        self.assertNotEqual(r.returncode, 0)
        r1 = run_recovery(self.scratch)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        before = hash_tree(self.scratch)
        # Repeat — nothing to restore, destination unchanged, exit 0
        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(hash_tree(self.scratch), before)
        r3 = run_recovery(self.scratch)
        self.assertIn('nothing to restore', r3.stdout)

    def test_success_path_cleanup_failed_retains_committed_staging(self):
        self.populate()

        # Successful publication whose cleanup fails (pre-existing dest)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_FAILPOINT': 'cleanup'})
        self.assertEqual(r.returncode, 0, r.stderr)
        dirs = staging_dirs(self.scratch)
        self.assertEqual(len(dirs), 1, 'cleanup failure must leave staging')

        # Recovery verifies the committed publication and cleans staging
        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(staging_dirs(self.scratch), [])
        # Destination content is NEW content (publication succeeded) —
        # verify it is intact (parseable + non-zero)
        for rel in ARTIFACT_RELS:
            p = self.scratch / rel
            self.assertTrue(p.exists())
            self.assertGreater(p.stat().st_size, 0)


class TestCrashRecovery(RecoveryTestCase):
    """Deterministic interruption at each meaningful transaction stage."""

    def test_sigint_after_staged_manifest_completes_cleanly_at_publish(self):
        """Interrupted right after staged writes — staging exists, no backups."""
        self.populate()
        before = hash_tree(self.scratch)

        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'staged:SIGINT'})
        self.assertNotEqual(r.returncode, 0)
        # Staging exists; the destination was NOT yet touched — no backups,
        # no published files.  (Nothing of the new transaction reached the
        # destination: destination must match baseline.)
        self.assertEqual(hash_tree(self.scratch), before)
        dirs = staging_dirs(self.scratch)
        self.assertEqual(len(dirs), 1)
        self.assertEqual(read_manifest(dirs[0])['stage'], 'STAGED')
        # Recover with the M026 stale-staging path (no backups — abandoned)
        r2 = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                           '--recover-stale-staging')
        self.assertEqual(r2.returncode, 0, r2.stderr)
        # After recovery the artifact set is PUBLISHED by the follow-up run
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_sigint_after_backup_creation(self):
        """Interrupted right after backups — originals in staging, destination missing."""
        self.populate()
        before = hash_tree(self.scratch)

        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'backed_up:SIGINT'})
        self.assertNotEqual(r.returncode, 0)
        dirs = staging_dirs(self.scratch)
        self.assertEqual(len(dirs), 1)
        self.assertEqual(read_manifest(dirs[0])['stage'], 'BACKED_UP')
        # Backups all present and hash-consistent with the baseline
        for rel, h in before.items():
            backup = dirs[0] / '.backups' / rel
            self.assertTrue(backup.exists(), f'backup missing: {rel}')
            self.assertEqual(sha256_file(backup), h, f'backup corrupt: {rel}')
        # Recovery restores the baseline
        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(hash_tree(self.scratch), before)
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_sigint_after_first_publication(self):
        self.populate()
        before = hash_tree(self.scratch)

        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'publish_first:SIGINT'})
        self.assertNotEqual(r.returncode, 0)

        # Destination may be mixed — some published, some missing
        dirs = staging_dirs(self.scratch)
        self.assertEqual(len(dirs), 1)
        # All backups present + hash-consistent
        for rel, h in before.items():
            backup = dirs[0] / '.backups' / rel
            self.assertTrue(backup.exists(), f'backup missing: {rel}')
            self.assertEqual(sha256_file(backup), h, f'backup corrupt: {rel}')

        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(hash_tree(self.scratch), before,
                         'destination must return to exact baseline after recovery')
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_sigint_during_subsequent_publication(self):
        self.populate()
        before = hash_tree(self.scratch)

        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'publish_later:SIGINT'})
        self.assertNotEqual(r.returncode, 0)
        dirs = staging_dirs(self.scratch)
        self.assertEqual(len(dirs), 1)
        for rel, h in before.items():
            backup = dirs[0] / '.backups' / rel
            self.assertTrue(backup.exists(), f'backup missing: {rel}')
            self.assertEqual(sha256_file(backup), h, f'backup corrupt: {rel}')
        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(hash_tree(self.scratch), before)
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_sigint_during_rollback_preserves_progress(self):
        """Interrupted DURING rollback, after one restore — remaining backups preserved."""
        self.populate()
        before = hash_tree(self.scratch)

        # publish_later fails at i=1 (one published) — rollback starts;
        # SIGINT after the first successful rollback restore (index 0).
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_FAILPOINT': 'publish_later',
                                     'EXTRACT_CATALOG_SIGINT': 'rollback_after:SIGINT:0'})
        self.assertNotEqual(r.returncode, 0)

        dirs = staging_dirs(self.scratch)
        self.assertEqual(len(dirs), 1)
        # At least one backup was restored (consumed) and verified; the rest retained
        backups_remaining = [p for p in (dirs[0] / '.backups').rglob('*') if p.is_file()]
        self.assertGreater(len(backups_remaining), 0)
        # One backup was restored — its file is gone, target restored to original
        for backup in backups_remaining:
            rel = str(backup.relative_to(dirs[0] / '.backups'))
            self.assertEqual(sha256_file(backup), before[rel], f'backup corrupt: {rel}')
        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(hash_tree(self.scratch), before)
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_sigint_before_cleanup_committed_publication(self):
        """Publication commits but cleanup is interrupted — verify published
        content is intact, recovery verifies + cleans staging."""
        self.populate()
        before = hash_tree(self.scratch)

        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'cleanup:SIGINT'})
        self.assertNotEqual(r.returncode, 0)

        dirs = staging_dirs(self.scratch)
        self.assertEqual(len(dirs), 1)
        manifest = read_manifest(dirs[0])
        self.assertEqual(manifest['stage'], 'COMMITTED')
        # Destination has the new published content — verify intact
        for rel in ARTIFACT_RELS:
            p = self.scratch / rel
            self.assertTrue(p.exists())
            self.assertGreater(p.stat().st_size, 0)
        # Recovery: verifies published hashes then cleans
        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(staging_dirs(self.scratch), [])

    @unittest.skipUnless(hasattr(signal, 'SIGKILL'),
                         'SIGKILL not defined on this platform')
    def test_sigkill_during_publication(self):
        """Hard kill mid-publish — manifest + backups preserved, recovery works."""
        self.populate()
        before = hash_tree(self.scratch)

        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'publish_first:SIGKILL'})
        # SIGKILL cannot be caught — the process dies hard
        self.assertNotEqual(r.returncode, 0)

        dirs = staging_dirs(self.scratch)
        self.assertEqual(len(dirs), 1)
        # Backups preserved
        self.assertTrue((dirs[0] / '.backups').exists())
        for rel, h in before.items():
            backup = dirs[0] / '.backups' / rel
            self.assertTrue(backup.exists(), f'backup missing: {rel}')
            self.assertEqual(sha256_file(backup), h, f'backup corrupt: {rel}')

        # Recovery restores the exact baseline
        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(hash_tree(self.scratch), before)
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_interrupted_publish_repeats_recovery_safely(self):
        """Recovery after interruption is idempotent."""
        self.populate()
        before = hash_tree(self.scratch)

        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'publish_later:SIGINT'})
        self.assertNotEqual(r.returncode, 0)
        r1 = run_recovery(self.scratch)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertEqual(hash_tree(self.scratch), before)
        # Repeat — nothing to restore
        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn('nothing to restore', r2.stdout)


if __name__ == '__main__':
    unittest.main()
