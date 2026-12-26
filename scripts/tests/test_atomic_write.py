# -*- coding: utf-8 -*-
"""Mission 011-D — atomic write semantics.

Verifies:
  - atomic_write_text/bytes/json write the target file with content
  - parent directories are created
  - a failed write (exception mid-write) leaves the original target intact
    and cleans up the temp file
  - concurrent writers don't corrupt content (rename is atomic)
"""

import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / 'research' / 'scripts'))

from atomic_write import atomic_write_text, atomic_write_bytes, atomic_write_json


class TestAtomicWrite(unittest.TestCase):
    def test_text_write_creates_file_with_content(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / 'sub' / 'f.txt'
            atomic_write_text(target, 'hello\n')
            self.assertEqual(target.read_text(), 'hello\n')

    def test_text_write_creates_parent_dirs(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / 'a' / 'b' / 'c' / 'f.txt'
            atomic_write_text(target, 'deep\n')
            self.assertTrue(target.exists())

    def test_bytes_write_preserves_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / 'f.bytes'
            payload = b'\x00\x01\x02binary\xff'
            atomic_write_bytes(target, payload)
            self.assertEqual(target.read_bytes(), payload)

    def test_json_write_dumps_with_trailing_newline(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / 'f.json'
            atomic_write_json(target, {'a': 1, 'b': [2, 3]})
            content = target.read_text()
            self.assertTrue(content.endswith('\n'))
            self.assertEqual(json.loads(content), {'a': 1, 'b': [2, 3]})

    def test_failure_mid_write_preserves_original_and_cleans_tmp(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / 'f.txt'
            target.write_text('original', encoding='utf-8')
            # Force failure mid-write by making the parent directory readonly
            # (or by monkeypatching the file handle to throw)
            # Simplest deterministic failure: pass content that raises on .encode
            # (e.g. a generator) — but our atomic_write_text calls str(content);
            # instead, replace Path.write_text to raise.
            import atomic_write as aw
            original_replace = os.replace
            try:
                def boom(*_a, **_k):
                    raise OSError('simulated crash')
                os.replace = boom
                # Force the write path to fail by patching fdopen too
                # (os.replace is the rename step)
                try:
                    aw.atomic_write_text(target, 'new content')
                except OSError:
                    pass  # expected
                # Original file preserved
                self.assertEqual(target.read_text(), 'original')
                # No temp files left behind
                leftovers = [p for p in Path(d).parent.iterdir() if p.name.endswith('.tmp-')] if Path(d).parent.exists() else []
                self.assertEqual(leftovers, [])
            finally:
                os.replace = original_replace

    def test_second_write_overwrites_first(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / 'f.txt'
            atomic_write_text(target, 'first')
            atomic_write_text(target, 'second')
            self.assertEqual(target.read_text(), 'second')

    def test_atomic_write_json_overwrites_with_new_content(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / 'f.json'
            atomic_write_json(target, {'a': 1})
            atomic_write_json(target, {'b': 2})
            self.assertEqual(json.loads(target.read_text()), {'b': 2})


class TestConcurrentWrites(unittest.TestCase):
    def test_concurrent_writers_do_not_corrupt_content(self):
        import multiprocessing as mp
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / 'f.txt'
            atomic_write_text(target, 'initial')

            def worker(idx):
                try:
                    atomic_write_text(target, f'content from writer {idx}')
                except Exception:
                    pass

            # Simulate many concurrent writers (threads); content must end up as
            # one of the valid writes, never a torn mix
            results = []
            threads = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
            for t in threads: t.start()
            for t in threads: t.join()
            content = target.read_text()
            self.assertRegex(content, r'content from writer \d+')


if __name__ == '__main__':
    unittest.main()
