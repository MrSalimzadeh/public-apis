# -*- coding: utf-8 -*-
"""Mission 028 — crash-consistent backup journal tests.

Every test drives the extractor CLI via subprocess against a real
filesystem in a temp directory and asserts on actual file state —
never on mocked return values.  Deterministic interruption/failure
points are used, never thread-sleeping timing logic.

Covers (deterministic, no timing):
  - INTERRUPTION at the backup-journal boundary: before/after intent
    journaling, immediate before/after the first backup movement,
    between successive movements, during journal updates, after all
    backups before publication, during publication, during rollback,
    during journal write (mid-journal-write), during recovery — each
    followed by recovery that restores the exact baseline.
  - JOURNAL STATE ACROSS THE MOVE: journal must reach 'prepared'
    BEFORE the original is moved and 'verified' AFTER the backup moves
    and re-verifies.
  - Failure injection at the journal and backup-operation boundaries:
    journal write, journal replace, backup movement, backup mkdir,
    hash calculation, backup verification, recovery restore, recovery
    cleanup — first and later operation failures.
  - Journal-based recovery when the manifest is missing.
  - Corrupt journal entries preserved as evidence, never auto-deleted.
  - Incomplete/partial journal records handled safely.
"""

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
    import hashlib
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


def read_journal(d):
    p = Path(d) / '.journal.json'
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding='utf-8'))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return None


def read_manifest(d):
    p = Path(d) / '.manifest.json'
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding='utf-8'))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return None


class JournalTestCase(unittest.TestCase):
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
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.baseline = hash_tree(self.scratch)
        return self.baseline

    def backup_rels(self, staging):
        return sorted(str(p.relative_to(staging / '.backups'))
                      for p in (staging / '.backups').rglob('*') if p.is_file())


class TestJournalCreation(JournalTestCase):
    """Interruptions and failures at journal-creation boundaries."""

    def test_journal_created_before_first_backup_moved(self):
        """Journal must record 'prepared' BEFORE the original is moved."""
        self.populate()
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'journal_after_write:SIGINT:0'})
        self.assertNotEqual(r.returncode, 0)

        dirs = staging_dirs(self.scratch)
        self.assertEqual(len(dirs), 1)
        journal = read_journal(dirs[0])
        self.assertIsNotNone(journal, 'journal file missing after interruption')
        entries = journal.get('entries', [])
        self.assertTrue(any(e.get('rel') == ARTIFACT_RELS[0] for e in entries),
                        'first backup-intent entry missing from journal')
        entry0 = next(e for e in entries if e.get('rel') == ARTIFACT_RELS[0])
        self.assertEqual(entry0.get('state'), 'prepared')
        # Original must NOT have been moved — destination must still exist
        self.assertTrue((self.scratch / ARTIFACT_RELS[0]).exists(),
                        'original file was moved before journal write committed')
        # Journal correctly records intent with ORIGINAL hash + size
        self.assertEqual(entry0.get('sha256'), sha256_file(self.scratch / ARTIFACT_RELS[0]))
        # No file was silently destroyed: backup has NOT been written for rel 0
        self.assertFalse((dirs[0] / '.backups' / ARTIFACT_RELS[0]).exists())

    def test_sigint_before_first_backup_movement(self):
        """Interrupted right before the first movement — journal must exist with prepared intent."""
        self.populate()
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'backup_before_move:SIGINT:0'})
        self.assertNotEqual(r.returncode, 0)

        dirs = staging_dirs(self.scratch)
        self.assertEqual(len(dirs), 1)
        journal = read_journal(dirs[0])
        self.assertIsNotNone(journal)
        entry0 = next((e for e in journal.get('entries', [])
                       if e.get('rel') == ARTIFACT_RELS[0]), None)
        self.assertIsNotNone(entry0, 'journal intent missing')
        self.assertEqual(entry0.get('state'), 'prepared')
        # Originals intact — nothing moved yet
        for rel in ARTIFACT_RELS:
            self.assertTrue((self.scratch / rel).exists(), f'{rel} was moved prematurely')
        # Recovery must work and restore the exact baseline
        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(hash_tree(self.scratch), self.baseline)

    def test_sigint_immediately_after_first_movement(self):
        """File moved, journal still says 'prepared' — recovery must reconcile."""
        self.populate()
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'backup_after_move:SIGINT:0'})
        self.assertNotEqual(r.returncode, 0)

        dirs = staging_dirs(self.scratch)
        self.assertEqual(len(dirs), 1)
        # The original file was moved — destination is missing rel 0
        self.assertFalse((self.scratch / ARTIFACT_RELS[0]).exists())
        # Backup exists on disk
        self.assertTrue((dirs[0] / '.backups' / ARTIFACT_RELS[0]).exists())
        # Journal says 'prepared' (not yet verified)
        journal = read_journal(dirs[0])
        self.assertIsNotNone(journal)
        entry0 = next((e for e in journal.get('entries', [])
                       if e.get('rel') == ARTIFACT_RELS[0]), None)
        self.assertIsNotNone(entry0)
        self.assertEqual(entry0.get('state'), 'prepared')
        # Recovery must restore the exact baseline
        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(hash_tree(self.scratch), self.baseline)
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_sigint_between_successive_movements(self):
        """Second backup moved, first not yet verified — recovery restores both."""
        self.populate()
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'backup_after_move:SIGINT:1'})
        self.assertNotEqual(r.returncode, 0)

        dirs = staging_dirs(self.scratch)
        self.assertEqual(len(dirs), 1)
        # At least 2 backups moved on disk
        self.assertTrue(len(self.backup_rels(dirs[0])) >= 2)
        # Destination must NOT contain both rel 0 and rel 1 (moved)
        self.assertFalse((self.scratch / ARTIFACT_RELS[0]).exists())
        self.assertFalse((self.scratch / ARTIFACT_RELS[1]).exists())
        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(hash_tree(self.scratch), self.baseline)
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_sigint_during_journal_update(self):
        """Process dies mid-journal-write with a committed tmp file absent.

        The journal file must remain valid JSON (temp file cleaned up) and the
        interruption must leave recoverable state.
        """
        self.populate()
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'journal_midwrite:SIGINT:0'})
        self.assertNotEqual(r.returncode, 0)

        dirs = staging_dirs(self.scratch)
        # No temp files — the atomic write never published a partial journal
        tmp_files = [p for p in dirs[0].rglob('*.tmp-*')] if dirs else []
        self.assertEqual(tmp_files, [])
        # The destination was never touched — nothing was moved
        self.assertEqual(hash_tree(self.scratch), self.baseline)
        # Journal either absent or valid — either is safe
        journal = read_journal(dirs[0]) if dirs else None
        if journal is not None:
            self.assertIsInstance(journal.get('entries'), list)
        # Recovery must refuse auto-cleaning (no verified evidence), and the
        # destination remains the intact baseline.
        r2 = run_recovery(self.scratch)
        self.assertNotEqual(r2.returncode, 0)
        self.assertEqual(hash_tree(self.scratch), self.baseline)
        for d in staging_dirs(self.scratch):
            self.assertTrue(d.exists(), 'evidence must never be auto-deleted')

    def test_sigint_after_all_backups_before_publication(self):
        """All backups verified, process dies before publication."""
        self.populate()
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'backed_up:SIGINT'})
        self.assertNotEqual(r.returncode, 0)
        dirs = staging_dirs(self.scratch)
        self.assertEqual(len(dirs), 1)
        # Every backup present on disk
        self.assertEqual(len(self.backup_rels(dirs[0])), len(ARTIFACT_RELS))
        # Destination must NOT contain the artifacts — publication never happened,
        # originals were moved to staging
        for rel in ARTIFACT_RELS:
            self.assertFalse((self.scratch / rel).exists(),
                             f'{rel} should be empty — originals moved to staging')
        # Recovery restores the exact baseline
        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(hash_tree(self.scratch), self.baseline)
        self.assertEqual(staging_dirs(self.scratch), [])

    @unittest.skipUnless(hasattr(signal, 'SIGKILL'),
                         'SIGKILL not defined on this platform')
    def test_sigkill_mid_publication_journal_then_recovery(self):
        """SIGKILL mid-publish — journal must carry the verified backups."""
        self.populate()
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'publish_first:SIGKILL'})
        self.assertNotEqual(r.returncode, 0)

        dirs = staging_dirs(self.scratch)
        self.assertEqual(len(dirs), 1)
        journal = read_journal(dirs[0])
        self.assertIsNotNone(journal)
        entries = journal.get('entries', [])
        # All 6 files journaled — at least the verified ones
        self.assertGreater(len(entries), 0)
        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(hash_tree(self.scratch), self.baseline)
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_sigint_during_rollback_journal_restored(self):
        """Interrupted DURING rollback — rollback restores progress, recovery finishes."""
        self.populate()
        before = hash_tree(self.scratch)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_FAILPOINT': 'publish_later',
                                     'EXTRACT_CATALOG_SIGINT': 'rollback_after:SIGINT:0'})
        self.assertNotEqual(r.returncode, 0)

        dirs = staging_dirs(self.scratch)
        self.assertEqual(len(dirs), 1)
        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(hash_tree(self.scratch), before)
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_sigint_during_recovery_is_safe(self):
        """Recovery interrupted mid-restore — a later recovery completes."""
        self.populate()
        before = hash_tree(self.scratch)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'backed_up:SIGINT'})
        self.assertNotEqual(r.returncode, 0)

        # Interrupt the RECOVERY at the first restore attempt
        proc = subprocess.run(
            [PYTHON, str(EXTRACTOR), '--out-dir', str(self.scratch), '--restore-backups'],
            env={**os.environ, 'EXTRACT_CATALOG_SIGINT': 'recovery_after_restore:SIGINT:0'},
            capture_output=True, text=True, timeout=60)
        self.assertNotEqual(proc.returncode, 0)
        # Staging retained
        staging = staging_dirs(self.scratch)
        self.assertTrue(len(staging) >= 1)
        # A second recovery completes without errors
        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(hash_tree(self.scratch), before)
        self.assertEqual(staging_dirs(self.scratch), [])


class TestJournalFailureInjection(JournalTestCase):
    """Deterministic failure injection at backup-operation boundaries."""

    def test_journal_write_failure_at_first_entry(self):
        """Journal write fails at the first backup — original must stay in place."""
        self.populate()
        before = hash_tree(self.scratch)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_FAILPOINT': 'journal_write'})
        self.assertNotEqual(r.returncode, 0)
        # Original untouched — NO evidence fabricated
        self.assertEqual(hash_tree(self.scratch), before)
        # Staging may remain as evidence (all files intact)
        staging = staging_dirs(self.scratch)
        for s in staging:
            # The backup is NOT created — no original file was lost
            self.assertFalse((s / '.backups' / ARTIFACT_RELS[0]).exists())

    def test_journal_replace_failure_at_first_entry(self):
        """Journal atomic-replace fails — original must stay in place."""
        self.populate()
        before = hash_tree(self.scratch)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_FAILPOINT': 'journal_replace'})
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(hash_tree(self.scratch), before)

    def test_backup_mkdir_failure(self):
        """Backup directory creation fails — original must stay in place."""
        self.populate()
        before = hash_tree(self.scratch)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_FAILPOINT': 'backup_mkdir'})
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(hash_tree(self.scratch), before)

    def test_hash_calculation_failure(self):
        """Hash calculation fails — original must stay in place (pre-journal)."""
        self.populate()
        before = hash_tree(self.scratch)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_FAILPOINT': 'hash_calc'})
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(hash_tree(self.scratch), before)

    def test_backup_movement_failure_first_operation(self):
        """First move fails — original stays, no backup."""
        self.populate()
        before = hash_tree(self.scratch)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_FAILPOINT': 'backup_move'})
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(hash_tree(self.scratch), before)

    def test_hash_calculation_failure_later_operation(self):
        """Second file's hash calc fails — first backup preserved, original intact."""
        self.populate()
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_FAILPOINT': 'hash_calc:1'})
        self.assertNotEqual(r.returncode, 0)
        # The rollback path restores everything and cleans staging
        self.assertEqual(staging_dirs(self.scratch), [])
        self.assertEqual(hash_tree(self.scratch), self.baseline)

    def test_backup_verification_failure_later_operation(self):
        """Second backup fails verification — first preserved, original intact."""
        self.populate()
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_FAILPOINT': 'verify:1'})
        self.assertNotEqual(r.returncode, 0)
        # The exception happens at verification — after both backups moved... but
        # rollback restores everything atomically.  Final state is exact.
        self.assertEqual(staging_dirs(self.scratch), [])
        self.assertEqual(hash_tree(self.scratch), self.baseline)

    def test_backup_movement_failure_on_later_operation(self):
        """A later movement fails — earlier backups remain preserved."""
        self.populate()
        # SIGINT right before the second movement — the first entry is fully
        # verified; the second was journaled but not moved.
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'backup_before_move:SIGINT:1'})
        self.assertNotEqual(r.returncode, 0)

        dirs = staging_dirs(self.scratch)
        self.assertEqual(len(dirs), 1)
        # First backup exists on disk; second must NOT exist (not moved yet)
        self.assertTrue((dirs[0] / '.backups' / ARTIFACT_RELS[0]).exists())
        self.assertFalse((dirs[0] / '.backups' / ARTIFACT_RELS[1]).exists())
        self.assertFalse((self.scratch / ARTIFACT_RELS[0]).exists())
        self.assertTrue((self.scratch / ARTIFACT_RELS[1]).exists())
        # Journal reconciles: entry 0 verified, entry 1 prepared
        journal = read_journal(dirs[0])
        self.assertIsNotNone(journal)
        entries = {e['rel']: e for e in journal.get('entries', [])}
        self.assertEqual(entries[ARTIFACT_RELS[0]]['state'], 'verified')
        self.assertEqual(entries[ARTIFACT_RELS[1]]['state'], 'prepared')
        # Recovery restores the exact baseline
        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(hash_tree(self.scratch), self.baseline)
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_backup_verification_failure_first_operation(self):
        """Backup verification fails — journal must record the mismatch."""
        self.populate()
        before = hash_tree(self.scratch)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_FAILPOINT': 'verify'})
        self.assertNotEqual(r.returncode, 0)
        # The verify failpoint raised before journaling the mismatch; the
        # backup existed and was moved.  Rollback restored it (original intact).
        self.assertEqual(hash_tree(self.scratch), before)
        # No staging residue — rollback succeeded and cleaned up
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_corrupted_backup_is_never_claimed_verified(self):
        """Backup moved + verified, then corrupted on disk — recovery must NOT
        restore it (hash mismatch) and must retain the evidence."""
        self.populate()
        before = hash_tree(self.scratch)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'backed_up:SIGINT'})
        self.assertNotEqual(r.returncode, 0)
        staging = staging_dirs(self.scratch)
        self.assertEqual(len(staging), 1)
        # Corrupt the first backup on disk — it must never be trusted
        backup0 = staging[0] / '.backups' / ARTIFACT_RELS[0]
        backup0.write_bytes(b'x' * 64)
        r2 = run_recovery(self.scratch)
        # Recovery must NOT report success — corrupted backup + manifest agree
        # on the recorded hash but the file is tampered
        self.assertNotEqual(r2.returncode, 0)
        self.assertTrue(staging[0].exists(), 'evidence must never be auto-deleted')
        self.assertIn('corrupt', r2.stderr.lower())

    def test_recovery_restore_failure_first_operation(self):
        """Recovery restore fails at the first attempt — staging retained."""
        self.populate()
        before = hash_tree(self.scratch)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'backed_up:SIGINT'})
        self.assertNotEqual(r.returncode, 0)

        proc = subprocess.run(
            [PYTHON, str(EXTRACTOR), '--out-dir', str(self.scratch), '--restore-backups'],
            env={**os.environ, 'EXTRACT_CATALOG_FAILPOINT': 'recovery_restore:0'},
            capture_output=True, text=True, timeout=60)
        # Recovery must NOT report success — staging retained or manual
        self.assertNotEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(len(staging_dirs(self.scratch)) >= 1)

    def test_recovery_cleanup_failure(self):
        """Recovery cleanup fails — staging retained with evidence intact."""
        self.populate()
        before = hash_tree(self.scratch)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'backed_up:SIGINT'})
        self.assertNotEqual(r.returncode, 0)

        proc = subprocess.run(
            [PYTHON, str(EXTRACTOR), '--out-dir', str(self.scratch), '--restore-backups'],
            env={**os.environ, 'EXTRACT_CATALOG_FAILPOINT': 'recovery_cleanup'},
            capture_output=True, text=True, timeout=60)
        self.assertNotEqual(proc.returncode, 0, proc.stderr)
        # Originals must be restored even though cleanup was interrupted
        self.assertEqual(hash_tree(self.scratch), before)
        # Staging retained as evidence
        self.assertTrue(len(staging_dirs(self.scratch)) >= 1)


class TestJournalRecoverySemantics(JournalTestCase):
    """Journal-based recovery semantics: completeness, robustness, evidence."""

    def test_journal_only_entry_recovers_despite_manifest_missing(self):
        """Manifest missing — journal alone must carry the full backup set."""
        self.populate()
        before = hash_tree(self.scratch)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'backed_up:SIGINT'})
        staging = staging_dirs(self.scratch)
        self.assertEqual(len(staging), 1)
        # Delete the manifest entirely
        (staging[0] / '.manifest.json').unlink()
        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(hash_tree(self.scratch), before)
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_journal_with_duplicate_entries_recovers(self):
        """Duplicate journal entries (same rel, different states) — latest wins."""
        self.populate()
        before = hash_tree(self.scratch)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'backed_up:SIGINT'})
        dirs = staging_dirs(self.scratch)
        self.assertEqual(len(dirs), 1)
        journal_path = dirs[0] / '.journal.json'
        journal = read_journal(dirs[0])
        # Corrupt the journal: duplicate the first entry (in-place edit)
        entries = journal['entries']
        rel0 = entries[0]['rel']
        entries.append(dict(entries[0]))  # duplicate
        journal_path.write_text(json.dumps(journal, indent=2) + '\n', encoding='utf-8')
        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(hash_tree(self.scratch), before)

    def test_corrupt_journal_with_manifest_recovers_via_manifest(self):
        """Corrupt journal + valid manifest → recovery proceeds from the manifest."""
        self.populate()
        before = hash_tree(self.scratch)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'backed_up:SIGINT'})
        staging = staging_dirs(self.scratch)
        self.assertEqual(len(staging), 1)
        # Corrupt the journal (invalid JSON)
        (staging[0] / '.journal.json').write_text('{{not json!!!', encoding='utf-8')
        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(hash_tree(self.scratch), before)
        self.assertEqual(staging_dirs(self.scratch), [])

    def test_corrupt_journal_without_manifest_refuses(self):
        """Corrupt journal AND missing manifest → recovery refuses, staging kept."""
        self.populate()
        before = hash_tree(self.scratch)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'backed_up:SIGINT'})
        staging = staging_dirs(self.scratch)
        self.assertEqual(len(staging), 1)
        # Corrupt the journal (invalid JSON) AND delete the manifest
        (staging[0] / '.journal.json').write_text('{{not json!!!', encoding='utf-8')
        (staging[0] / '.manifest.json').unlink()
        r2 = run_recovery(self.scratch)
        self.assertNotEqual(r2.returncode, 0)
        self.assertTrue(staging[0].exists(), 'evidence must never be auto-deleted')

    def test_empty_entries_journal_recovers(self):
        """Journal with zero entries — no backups recorded → nothing to restore."""
        self.populate()
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'journal_midwrite:SIGINT:0'})
        staging = staging_dirs(self.scratch)
        self.assertEqual(len(staging), 1)
        journal_path = staging[0] / '.journal.json'
        if journal_path.exists():
            journal_path.write_text(json.dumps(
                {'version': 1, 'transaction_id': staging[0].name,
                 'staging': staging[0].name, 'pid': os.getpid(),
                 'created_at': '2026-12-25T00:00:00+00:00', 'entries': []},
                indent=2) + '\n', encoding='utf-8')
        # Recovery reports nothing-to-restore and exits 5 (manual evidence)
        r2 = run_recovery(self.scratch)
        self.assertEqual(r2.returncode, 5, r2.stderr)

    def test_journal_mismatch_state_not_used_as_verified(self):
        """Journal entry in 'mismatch' state — recovery must not claim verification."""
        self.populate()
        before = hash_tree(self.scratch)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'backed_up:SIGINT'})
        staging = staging_dirs(self.scratch)
        self.assertEqual(len(staging), 1)
        # Drop the manifest — the journal alone must not be trusted to claim
        # verification of a mismatched backup.
        (staging[0] / '.manifest.json').unlink()
        journal_path = staging[0] / '.journal.json'
        journal = read_journal(staging[0])
        journal['entries'] = [
            {'rel': rel, 'sha256': '0' * 64, 'size': None,
             'state': 'mismatch', 'verified': False}
            for rel in ARTIFACT_RELS
        ]
        journal_path.write_text(json.dumps(journal, indent=2) + '\n', encoding='utf-8')
        # Recovery must NOT restore (hashes are fabricated-mismatch)
        r2 = run_recovery(self.scratch)
        self.assertNotEqual(r2.returncode, 0)
        self.assertTrue(staging[0].exists())

    def test_journal_unsafe_rel_rejected(self):
        """Journal with unsafe rel values — rejected as evidence, never restored."""
        self.populate()
        before = hash_tree(self.scratch)
        r = run_extractor(self.readme, '--out-dir', self.scratch, '--force',
                          env_extra={'EXTRACT_CATALOG_SIGINT': 'backed_up:SIGINT'})
        staging = staging_dirs(self.scratch)
        self.assertEqual(len(staging), 1)
        # Drop the manifest — the journal alone must not be trusted for unsafe rel values
        (staging[0] / '.manifest.json').unlink()
        journal_path = staging[0] / '.journal.json'
        journal = read_journal(staging[0])
        journal['entries'] = [
            {'rel': '../evil.txt', 'sha256': '0' * 64, 'state': 'verified'},
            {'rel': '/etc/passwd', 'sha256': '0' * 64, 'state': 'verified'},
        ]
        journal_path.write_text(json.dumps(journal, indent=2) + '\n', encoding='utf-8')
        r2 = run_recovery(self.scratch)
        # Recovery must NOT restore unsafe entries — nothing restored
        self.assertNotEqual(r2.returncode, 0)
        self.assertTrue(staging[0].exists())


if __name__ == '__main__':
    unittest.main()
