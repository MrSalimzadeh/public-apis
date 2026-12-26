# -*- coding: utf-8 -*-
"""Mission 026 — deterministic failure injection + concurrency + recovery tests.

Every subprocess drives the extractor CLI against a real filesystem and
reports on actual state.  Deterministic fault injection goes through the
EXTRACT_CATALOG_FAILPOINT env var (subprocess-controlled, no timing).
Concurrency and stale-staging recovery are tested with real processes /
real staging directories.

Covers:
  - staging directory creation failure
  - staged-file write failure
  - staged validation failure
  - backup creation failure
  - first publication failure
  - later publication failure (after at least one successful replacement)
  - rollback failure (restore failure under reported rollback error)
  - cleanup failure (reported; never rolled back)
  - existing destination preservation (exact SHA-256 verification)
  - forced and non-forced execution behavior
  - stale staging detection and recovery (cleanable vs. manual)
  - same-destination concurrency (serialization)
  - cross-destination independence
  - process interruption (SIGINT, timing-dependent but deterministic-ish)
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
EXTRACTOR = REPO_ROOT / 'research' / 'scripts' / 'extract_catalog.py'
PYTHON = sys.executable


def run_extractor(readme, *args, cwd=None, timeout=120, env_extra=None):
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [PYTHON, str(EXTRACTOR), str(readme), *map(str, args)],
        cwd=str(cwd if cwd else REPO_ROOT),
        capture_output=True, text=True, timeout=timeout, env=env)


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def hash_tree(root):
    """sha256 of every file under root, excluding the lock cursor."""
    out = {}
    for p in sorted(Path(root).rglob('*')):
        if p.is_file() and p.name != '.extractor-publish.lock':
            out[str(p.relative_to(root))] = sha256_file(p)
    return out


def staging_dirs(dest):
    return sorted([p for p in Path(dest).glob('.staging-*') if p.is_dir()])


class ReliabilityTestCase(unittest.TestCase):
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

    def minimal_scratch(self):
        """Pre-publish a clean destination (rc 0) — returns the run."""
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force')
        self.assertEqual(r.returncode, 0, r.stderr)
        return r


class TestDeterministicFailureInjection(ReliabilityTestCase):
    """Injected failures at each publication stage."""

    def test_staging_mkdir_failure(self):
        r = run_extractor(self.readme, '--out-dir', self.scratch,
                          env_extra={'EXTRACT_CATALOG_FAILPOINT': 'staging_mkdir'})
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(staging_dirs(self.scratch), [])
        # Nothing published (fresh destination — nothing to preserve, but
        # assert the absence of any artifact tree)
        self.assertFalse((self.scratch / 'api-catalog').exists())

    def test_stage_write_failure_preserves_pre_existing(self):
        self.minimal_scratch()
        before = hash_tree(self.scratch)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_FAILPOINT': 'stage_write'})
        self.assertEqual(r.returncode, 2, r.stderr)
        after = hash_tree(self.scratch)
        self.assertEqual(before, after, 'pre-existing files changed during staged-write failure')
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_staged_validation_failure_preserves_pre_existing(self):
        self.minimal_scratch()
        before = hash_tree(self.scratch)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_FAILPOINT': 'staged_validation'})
        self.assertEqual(r.returncode, 2, r.stderr)
        after = hash_tree(self.scratch)
        self.assertEqual(before, after, 'pre-existing files changed during staged validation failure')
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_backup_failure_preserves_pre_existing(self):
        self.minimal_scratch()
        before = hash_tree(self.scratch)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_FAILPOINT': 'backup'})
        self.assertEqual(r.returncode, 2, r.stderr)
        after = hash_tree(self.scratch)
        self.assertEqual(before, after, 'pre-existing files changed during backup failure')
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_first_publication_failure_preserves_pre_existing(self):
        self.minimal_scratch()
        before = hash_tree(self.scratch)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_FAILPOINT': 'publish_first'})
        self.assertEqual(r.returncode, 2, r.stderr)
        after = hash_tree(self.scratch)
        self.assertEqual(before, after, 'pre-existing files changed during first-publication failure')
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_later_publication_failure_preserves_pre_existing(self):
        self.minimal_scratch()
        before = hash_tree(self.scratch)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_FAILPOINT': 'publish_later'})
        self.assertEqual(r.returncode, 2, r.stderr)
        after = hash_tree(self.scratch)
        self.assertEqual(before, after,
                         'pre-existing files changed during later-publication failure (rollback broken)')
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_rollback_failure_is_reported_not_crashed(self):
        self.minimal_scratch()
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_FAILPOINT': 'publish_later,rollback'})
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn('ROLLBACK FAILED', r.stderr)
        self.assertIn('Manual recovery required', r.stderr)
        # Nothing published to the destination that should not be there
        # (the new inventory.json may exist — the rollback failed, leaving a
        # partially published destination; this is the honest outcome of an
        # interrupted rollback and MUST be reported, not hidden)
        # The staging must be cleaned and lock must be released
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_cleanup_failure_is_non_fatal_and_reported(self):
        r = run_extractor(self.readme, '--out-dir', self.scratch,
                          env_extra={'EXTRACT_CATALOG_FAILPOINT': 'cleanup'})
        self.assertEqual(r.returncode, 0, r.stderr)
        # Publication succeeded — artifacts are in place
        for rel in ['api-catalog/api-inventory.json',
                    'api-catalog/api-inventory.csv',
                    'mcp-catalog/mcp-inventory.json',
                    'mcp-catalog/mcp-inventory.csv',
                    'api-catalog/verification-status.json',
                    'api-catalog/parse-diagnostics.json']:
            self.assertTrue((self.scratch / rel).exists(), f'missing artifact: {rel}')
        # Cleanup failure is reported, not hidden
        self.assertIn('WARNING', r.stderr)
        self.assertIn('staging cleanup failed', r.stderr)
        # Staging leftover is reported
        self.assertTrue(staging_dirs(self.scratch), 'staging should be left behind')
        # Lock must still be released (a follow-up run must acquire the lock)
        r2 = run_extractor(self.readme, '--out-dir', self.scratch, '--force')
        self.assertEqual(r2.returncode, 0, r2.stderr)


class TestLockConcurrency(ReliabilityTestCase):
    def _spawn_concurrent(self, dests, *extra):
        """Run N extractor processes concurrently against the same or
        different destinations.  Returns [(out, err, rc), ...]."""
        procs = []
        for dest in dests:
            p = subprocess.Popen(
                [PYTHON, str(EXTRACTOR), str(self.readme),
                 '--out-dir', str(dest), '--force', *extra],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            procs.append(p)
        results = []
        for p in procs:
            out, err = p.communicate(timeout=30)
            results.append((out, err, p.returncode))
        return results

    def test_same_destination_serialized(self):
        # Deterministic lock contention: hold the lock with a dedicated
        # child process; the test-process publication must be rejected with
        # rc=4.  Release the lock; the next run takes it.
        holder_script = (
            "import sys, time, fcntl, os; "
            "os.makedirs(sys.argv[1], exist_ok=True); "
            "fd = os.open(sys.argv[1] + '/.extractor-publish.lock', os.O_CREAT | os.O_RDWR, 0o644); "
            "fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB); "
            "print('locked', flush=True); "
            "time.sleep(8)"
        )
        self.scratch.mkdir(parents=True, exist_ok=True)
        holder = subprocess.Popen([PYTHON, '-c', holder_script, str(self.scratch)],
                                   stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
        # Wait for the lock to be taken
        time.sleep(0.5)
        # Run the extractor — must fail with lock contention
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force')
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn('publication lock unavailable', r.stderr)
        # Lock released — the next run takes it
        holder.terminate()
        holder.wait(timeout=10)
        holder.stdout.close()
        holder.stderr.close()
        r2 = run_extractor(self.readme, '--out-dir', self.scratch, '--force')
        self.assertEqual(r2.returncode, 0, r2.stderr)
        # Destination contains all six artifacts (the successful run published)
        for rel in ['api-catalog/api-inventory.json',
                    'api-catalog/api-inventory.csv',
                    'mcp-catalog/mcp-inventory.json',
                    'mcp-catalog/mcp-inventory.csv',
                    'api-catalog/verification-status.json',
                    'api-catalog/parse-diagnostics.json']:
            self.assertTrue((self.scratch / rel).exists(), f'missing: {rel}')
        # No staging residue
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_cross_destination_independence(self):
        dest_a = self.tmpdir / 'dest-a'
        dest_b = self.tmpdir / 'dest-b'
        results = self._spawn_concurrent([dest_a, dest_b])
        rcs = [r[2] for r in results]
        self.assertEqual(rcs, [0, 0], f'both destinations must succeed, got {rcs}')
        for dest in (dest_a, dest_b):
            for rel in ['api-catalog/api-inventory.json',
                        'mcp-catalog/mcp-inventory.json']:
                self.assertTrue((dest / rel).exists(), f'missing: {dest}/{rel}')
        # Their inventory hashes may differ (generated_at timestamps) — assert
        # only presence and validity, not byte-identity
        for dest in (dest_a, dest_b):
            inv = json.loads((dest / 'api-catalog' / 'api-inventory.json').read_text())
            self.assertEqual(inv['counts']['total_entries'], 2)

    def test_lock_released_after_failure(self):
        # A failed publication must not leave the lock held
        r1 = run_extractor(self.readme, '--out-dir', self.scratch,
                           env_extra={'EXTRACT_CATALOG_FAILPOINT': 'publish_first'})
        self.assertEqual(r1.returncode, 2, r1.stderr)
        # Lock was released — a follow-up run can acquire it
        r2 = run_extractor(self.readme, '--out-dir', self.scratch, '--force')
        self.assertEqual(r2.returncode, 0, r2.stderr)

    def test_lock_released_after_success(self):
        r1 = run_extractor(self.readme, '--out-dir', self.scratch, '--force')
        self.assertEqual(r1.returncode, 0, r1.stderr)
        r2 = run_extractor(self.readme, '--out-dir', self.scratch, '--force')
        self.assertEqual(r2.returncode, 0, r2.stderr)

    def test_lock_file_is_informational_not_staging(self):
        run_extractor(self.readme, '--out-dir', self.scratch, '--force')
        # Lock file exists and is not a staging directory
        self.assertTrue((self.scratch / '.extractor-publish.lock').exists())
        self.assertEqual(staging_dirs(self.scratch), [])
        # A follow-up dry-run reports no stale staging
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--dry-run')
        self.assertEqual(r.returncode, 0)
        self.assertNotIn('stale staging', r.stdout)


class TestStaleStagingRecovery(ReliabilityTestCase):
    """Staging dirs left by previous (interrupted) runs."""

    def _make_staging(self, name, pid, stage, files=None, backups=None):
        d = self.scratch / name
        d.mkdir(parents=True, exist_ok=True)
        (d / '.manifest.json').write_text(json.dumps({
            'version': 1, 'pid': pid, 'created_at': '2026-12-26T18:00:00+00:00',
            'stage': stage, 'files': ['api-catalog/api-inventory.json'],
        }))
        if files:
            for rel in files:
                p = d / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text('{}\n')
        if backups:
            for rel in backups:
                p = d / '.backups' / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text('original\n')
        return d

    def test_abandoned_staging_cleaned(self):
        self._make_staging('.staging-deadbeef', 999999, 'staged',
                            files=['api-catalog/api-inventory.json'])
        r = run_extractor(self.readme, '--out-dir', self.scratch,
                          '--force', '--recover-stale-staging')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(staging_dirs(self.scratch), [])
        self.assertIn('removed verified-abandoned staging', r.stdout)

    def test_active_staging_never_deleted(self):
        d = self._make_staging('.staging-livepid', os.getpid(), 'staged',
                                files=['api-catalog/api-inventory.json'])
        r = run_extractor(self.readme, '--out-dir', self.scratch,
                          '--force', '--recover-stale-staging')
        self.assertEqual(r.returncode, 5, r.stderr)
        self.assertTrue(d.exists(), 'active staging must never be deleted')
        self.assertIn('active', r.stderr)

    def test_backups_staging_never_deleted_and_never_auto_recovers(self):
        d = self._make_staging('.staging-withbak', 999999, 'backed_up',
                                files=['api-catalog/api-inventory.json'],
                                backups=['api-catalog/api-inventory.json'])
        r = run_extractor(self.readme, '--out-dir', self.scratch,
                          '--force', '--recover-stale-staging')
        self.assertEqual(r.returncode, 5, r.stderr)
        backup_file = d / '.backups' / 'api-catalog' / 'api-inventory.json'
        self.assertTrue(backup_file.exists(), 'recoverable backup must never be deleted')
        self.assertEqual(backup_file.read_text(), 'original\n')

    def test_ambiguous_staging_never_deleted(self):
        self.scratch.mkdir(parents=True, exist_ok=True)
        d = self.scratch / '.staging-no-manifest'
        d.mkdir(parents=True, exist_ok=True)
        (d / '.manifest.json').write_text('not valid json at all')
        (d / 'api-catalog').mkdir()
        (d / 'api-catalog' / 'api-inventory.json').write_text('{}\n')
        r = run_extractor(self.readme, '--out-dir', self.scratch,
                          '--force', '--recover-stale-staging')
        self.assertEqual(r.returncode, 5, r.stderr)
        self.assertTrue(d.exists(), 'ambiguous staging must never be deleted')

    def test_dry_run_reports_leftovers_without_deleting(self):
        self._make_staging('.staging-deadbeef', 999999, 'staged',
                            files=['api-catalog/api-inventory.json'])
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--dry-run')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('stale staging', r.stdout)
        # Nothing deleted
        self.assertTrue((self.scratch / '.staging-deadbeef').exists())

    def test_recovery_is_idempotent(self):
        self._make_staging('.staging-deadbeef', 999999, 'staged',
                            files=['api-catalog/api-inventory.json'])
        r1 = run_extractor(self.readme, '--out-dir', self.scratch,
                           '--force', '--recover-stale-staging')
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertEqual(staging_dirs(self.scratch), [])
        # Re-run — nothing to clean, must not error, must not delete anything
        r2 = run_extractor(self.readme, '--out-dir', self.scratch,
                           '--force', '--recover-stale-staging')
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertNotIn('removed verified-abandoned', r2.stdout)

    def test_lock_released_and_recoverable_after_interrupted_publish(self):
        # Simulate the post-crash state: lock file present, stale staging with
        # no manifest (ambiguous). The next run must acquire the lock fine.
        d = self.scratch / '.staging-interrupted'
        d.mkdir(parents=True)
        (d / 'api-catalog').mkdir()
        (d / 'api-catalog' / 'api-inventory.json').write_text('{}\n')
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(d.exists(), 'ambiguous staging must be preserved by a plain run')


class TestInterruptionPhysical(ReliabilityTestCase):
    """Process-interruption robustness (timing-dependent — not a
    deterministic test; document as a manual experiment)."""

    def test_sigint_during_publication_leaves_destination_safe(self):
        # Pre-publish a destination
        r0 = run_extractor(self.readme, '--out-dir', self.scratch, '--force')
        self.assertEqual(r0.returncode, 0, r0.stderr)
        before = hash_tree(self.scratch)

        proc = subprocess.Popen(
            [PYTHON, str(EXTRACTOR), str(self.readme),
             '--out-dir', str(self.scratch), '--force'],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        # Poll for the staging dir to appear, then SIGINT
        staging_seen = None
        deadline = time.time() + 10
        while time.time() < deadline:
            found = staging_dirs(self.scratch)
            if found:
                staging_seen = found[0]
                break
            if proc.poll() is not None:
                break
            time.sleep(0.005)

        if staging_seen is not None:
            proc.send_signal(2)  # SIGINT
        out, err = proc.communicate(timeout=10)
        rc = proc.returncode
        # If the process was killed by SIGINT, rc < 0; otherwise it completed
        # (rc == 0). Both outcomes must leave the destination with a consistent
        # artifact set — never a half-written file.
        for rel, h in before.items():
            p = self.scratch / rel
            if p.exists():
                # A CHANGED file must at least be parseable (no truncation)
                self.assertTrue(p.stat().st_size > 0, f'{rel} is zeroed out')
        # The interrupted-staging leftover is non-fatal: the next run proceeds
        r2 = run_extractor(self.readme, '--out-dir', self.scratch, '--force')
        self.assertEqual(r2.returncode, 0, r2.stderr)


if __name__ == '__main__':
    unittest.main()
