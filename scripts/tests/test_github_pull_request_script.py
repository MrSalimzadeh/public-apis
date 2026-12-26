# -*- coding: utf-8 -*-
"""Mission 012 — hardened github_pull_request.sh.

Mix of static checks (script content) and dynamic subprocess checks (real
script executed with fake curl/python stubs on PATH so no network is hit).
"""

import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / 'scripts' / 'github_pull_request.sh'


def run_script(args, env=None, cwd=None):
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    return subprocess.run(
        ['bash', str(SCRIPT), *args],
        capture_output=True, text=True, env=full_env, cwd=cwd or REPO_ROOT,
    )


class TestStaticGuardrails(unittest.TestCase):
    def test_script_exists(self):
        self.assertTrue(SCRIPT.exists())

    def test_script_is_executable(self):
        mode = SCRIPT.stat().st_mode
        self.assertTrue(mode & stat.S_IXUSR, f'{SCRIPT} is not executable')

    def test_sets_strict_mode_with_pipefail(self):
        text = SCRIPT.read_text(encoding='utf-8')
        self.assertIn('set -euo pipefail', text)

    def test_curl_is_fail_and_timed_out(self):
        text = SCRIPT.read_text(encoding='utf-8')
        m = re.search(r'curl\b.*?\n\s*.*\n', text, re.DOTALL)
        self.assertIsNotNone(m)
        curl_block = m.group(0)
        self.assertIn('--fail', curl_block)
        self.assertIn('--max-time', curl_block)
        self.assertIn('--retry', curl_block)

    def test_uses_temp_dir_with_trap_cleanup(self):
        text = SCRIPT.read_text(encoding='utf-8')
        self.assertIn('mktemp', text)
        self.assertIn("trap 'rm -rf", text)

    def test_does_not_write_diff_files_into_repo_root(self):
        text = SCRIPT.read_text(encoding='utf-8')
        self.assertNotIn('-o diff.txt', text)
        self.assertNotIn('> diff.txt', text)
        self.assertNotIn('> additions.txt', text)

    def test_additions_extraction_is_anchored_to_line_start(self):
        text = SCRIPT.read_text(encoding='utf-8')
        # Bare egrep "+" matches context lines; must be anchored to line start
        # and exclude the +++ file header.
        self.assertIn("'^\\+[^+]'", text)
        self.assertNotIn('egrep "\\+"', text)

    def test_validates_pull_request_number_is_integer(self):
        text = SCRIPT.read_text(encoding='utf-8')
        self.assertIn('=~ ^[0-9]+$', text)

    def test_no_eval_or_exec(self):
        text = SCRIPT.read_text(encoding='utf-8')
        self.assertNotRegex(text, r'(?m)\beval\b')
        self.assertNotRegex(text, r'(?m)\bexec\b')

    def test_no_secret_material_in_script(self):
        text = SCRIPT.read_text(encoding='utf-8')
        for pattern in (r'ghp_[A-Za-z0-9]', r'gho_[A-Za-z0-9]', r'sk-[A-Za-z0-9]',
                       r'AKIA[A-Z0-9]{16}', r'-----BEGIN '):
            self.assertNotRegex(text, pattern)


class TestArgumentHandling(unittest.TestCase):
    def test_usage_error_on_wrong_arg_count(self):
        r = run_script(['only-two', 'args'])
        self.assertEqual(r.returncode, 1)
        self.assertIn('Usage', r.stderr)

    def test_rejects_non_integer_pull_request_number(self):
        r = run_script(['owner/repo', 'abc123', 'README.md'])
        self.assertEqual(r.returncode, 1)
        self.assertIn('positive integer', r.stderr)

    def test_rejects_empty_repository(self):
        r = run_script(['', '42', 'README.md'])
        self.assertEqual(r.returncode, 1)
        self.assertIn('provided', r.stderr)

    def test_rejects_missing_workspace(self):
        env = {'GITHUB_WORKSPACE': ''}
        r = run_script(['owner/repo', '42', 'README.md'], env=env)
        # The script treats an unset/empty GITHUB_WORKSPACE as a hard error.
        self.assertEqual(r.returncode, 1)
        self.assertIn('GITHUB_WORKSPACE', r.stderr)


class TestStubbedNetworkAndValidationPaths(unittest.TestCase):
    """Run the real script with stubbed curl (no network)."""

    DIFF_CONTENT = (
        'diff --git a/README.md b/README.md\n'
        'index 111..222 100644\n'
        '--- a/README.md\n'
        '+++ b/README.md\n'
        '@@ -1,2 +1,3 @@\n'
        ' context line with + inside\n'
        '+Added link line with + inside\n'
        '+second added line\n'
    )

    def _make_workspace(self, curl_exit_code, diff_content=None):
        tmp = tempfile.TemporaryDirectory()
        ws = Path(tmp.name) / 'ws'
        (ws / 'scripts' / 'validate').mkdir(parents=True)
        # stub the validator: exits 0 (pass) unless curl failed (the stub
        # python is a fake on PATH, so the script uses our stub file instead)
        (ws / 'scripts' / 'validate' / 'links.py').write_text('# stub\n')
        bin_dir = Path(tmp.name) / 'bin'
        bin_dir.mkdir()
        # fake curl: writes the diff to the -o target, then exits with the
        # configured code
        curl_stub = bin_dir / 'curl'
        curl_stub.write_text(f'''#!/usr/bin/env bash
# Fake curl stub — no network. Writes DIFF_CONTENT to the -o target.
DIFF="{diff_content if diff_content is not None else ''}"
while [ $# -gt 0 ]; do
  if [ "$1" = "-o" ]; then
    shift
    cat > "$1" <<'STUB_DIFF_EOF'
{self.DIFF_CONTENT}
STUB_DIFF_EOF
  fi
  shift
done
exit {curl_exit_code}
''')
        curl_stub.chmod(0o755)
        # fake python: exits 0 only if the validator "passes"; the test
        # controls the exit code via FAKE_PYTHON_EXIT
        python_stub = bin_dir / 'python'
        python_stub.write_text('''#!/usr/bin/env bash
# Fake python — the test controls PASS/FAIL via FAKE_PYTHON_EXIT
exit "${FAKE_PYTHON_EXIT:-0}"
''')
        python_stub.chmod(0o755)
        # isolate PATH so the real curl/python are not used
        stub_env = os.environ.copy()
        stub_env['PATH'] = f'{bin_dir}:' + os.environ.get('PATH', '')
        stub_env['GITHUB_WORKSPACE'] = str(ws)
        return tmp, ws, stub_env

    def _parse_additions_section(self, stdout):
        m = re.search(r'------ BEGIN ADDITIONS -----\n(.*?)\n------- END ADDITIONS -----', stdout, re.DOTALL)
        return m.group(1) if m else None

    def test_success_path_exits_zero_and_prints_validated(self):
        tmp, ws, stub_env = self._make_workspace(0)
        try:
            stub_env['FAKE_PYTHON_EXIT'] = '0'
            r = subprocess.run(['bash', str(SCRIPT), 'owner/repo', '42', 'README.md'],
                               capture_output=True, text=True, env=stub_env, cwd=ws)
            self.assertEqual(r.returncode, 0, r.stderr + '\n' + r.stdout)
            self.assertIn('link validation passed', r.stdout)
        finally:
            tmp.cleanup()

    def test_validation_failure_path_exits_one(self):
        tmp, ws, stub_env = self._make_workspace(0)
        try:
            stub_env['FAKE_PYTHON_EXIT'] = '1'
            r = subprocess.run(['bash', str(SCRIPT), 'owner/repo', '42', 'README.md'],
                               capture_output=True, text=True, env=stub_env, cwd=ws)
            self.assertEqual(r.returncode, 1)
            self.assertIn('link validation failed', r.stderr)
        finally:
            tmp.cleanup()

    def test_curl_failure_exits_one_with_clear_error(self):
        tmp, ws, stub_env = self._make_workspace(22)
        try:
            r = subprocess.run(['bash', str(SCRIPT), 'owner/repo', '42', 'README.md'],
                               capture_output=True, text=True, env=stub_env, cwd=ws)
            self.assertEqual(r.returncode, 1)
            self.assertIn('failed to fetch', r.stderr)
        finally:
            tmp.cleanup()

    def test_empty_diff_exits_one(self):
        # curl exits 0 but writes an empty diff file
        tmp = tempfile.TemporaryDirectory()
        ws = Path(tmp.name) / 'ws'
        (ws / 'scripts' / 'validate').mkdir(parents=True)
        (ws / 'scripts' / 'validate' / 'links.py').write_text('# stub\n')
        bin_dir = Path(tmp.name) / 'bin'
        bin_dir.mkdir()
        curl_stub = bin_dir / 'curl'
        curl_stub.write_text('''#!/usr/bin/env bash
while [ $# -gt 0 ]; do
  if [ "$1" = "-o" ]; then
    shift
    cat > "$1" <<'STUB_DIFF_EOF'
STUB_DIFF_EOF
  fi
  shift
done
exit 0
''')
        curl_stub.chmod(0o755)
        python_stub = bin_dir / 'python'
        python_stub.write_text('#!/usr/bin/env bash\nexit 0\n')
        python_stub.chmod(0o755)
        stub_env = os.environ.copy()
        stub_env['PATH'] = f'{bin_dir}:' + os.environ.get('PATH', '')
        stub_env['GITHUB_WORKSPACE'] = str(ws)
        try:
            r = subprocess.run(['bash', str(SCRIPT), 'owner/repo', '42', 'README.md'],
                               capture_output=True, text=True, env=stub_env, cwd=ws)
            self.assertEqual(r.returncode, 1)
            self.assertIn('empty', r.stderr)
        finally:
            tmp.cleanup()

    def test_additions_section_excludes_context_lines_and_header(self):
        tmp, ws, stub_env = self._make_workspace(0)
        try:
            stub_env['FAKE_PYTHON_EXIT'] = '0'
            r = subprocess.run(['bash', str(SCRIPT), 'owner/repo', '42', 'README.md'],
                               capture_output=True, text=True, env=stub_env, cwd=ws)
            self.assertEqual(r.returncode, 0)
            additions = self._parse_additions_section(r.stdout)
            self.assertIsNotNone(additions)
            lines = additions.splitlines()
            # must only contain added lines (+ prefix), no @@ headers or context
            self.assertTrue(all(l.startswith('+') and not l.startswith('+++') for l in lines),
                            f'additions section contains non-added lines: {lines!r}')
            self.assertTrue(any('Added link line' in l for l in lines))
        finally:
            tmp.cleanup()

    def test_temp_files_are_not_left_in_repo_root(self):
        tmp, ws, stub_env = self._make_workspace(0)
        try:
            stub_env['FAKE_PYTHON_EXIT'] = '0'
            r = subprocess.run(['bash', str(SCRIPT), 'owner/repo', '42', 'README.md'],
                               capture_output=True, text=True, env=stub_env, cwd=ws)
            self.assertEqual(r.returncode, 0)
            # repo root of the temp workspace must be clean of diff files
            self.assertFalse((ws / 'diff.txt').exists())
            self.assertFalse((ws / 'additions.txt').exists())
        finally:
            tmp.cleanup()


if __name__ == '__main__':
    unittest.main()
