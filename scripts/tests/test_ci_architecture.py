# -*- coding: utf-8 -*-
"""Mission 012 — CI architecture and dependency-pinging gates.

Static validation of the GitHub workflow files and the pinned dependency
requirements used by the research branch + upstream workflows. These tests
are read-only and offline; they never hit the network.

Guardrails:
  - every workflow pins actions to full SHAs (no @vN floating refs)
  - every workflow declares least-privilege permissions
  - no workflow uses pull_request_target (untrusted code + secrets pattern)
  - no workflow references repository secrets
  - no workflow soft-disables gates (continue-on-error)
  - research_branch.yml keeps fetch-depth: 0 on the determinism gate job
  - requirements.txt pins every dependency with ==
"""

import re
import sys
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS_DIR = REPO_ROOT / '.github' / 'workflows'
REQUIREMENTS = REPO_ROOT / 'scripts' / 'requirements.txt'

SHA_PIN_RE = re.compile(r'^[0-9a-f]{40}$')
FLOATING_RE = re.compile(r'@(v\d|[a-zA-Z]+(-[a-zA-Z0-9]+)*)')


def load_workflow(path):
    data = yaml.safe_load(path.read_text(encoding='utf-8'))
    # PyYAML (YAML 1.1) parses a bare top-level `on:` as the boolean True.
    # Normalize so trigger checks work exactly as the YAML author meant them.
    if True in data and 'on' not in data:
        data['on'] = data.pop(True)
    return data


class TestWorkflowBasics(unittest.TestCase):
    def test_all_four_workflow_files_parse(self):
        expected = {'research_branch.yml', 'test_of_validate_package.yml',
                    'test_of_push_and_pull.yml', 'validate_links.yml'}
        found = {p.name for p in WORKFLOWS_DIR.glob('*.yml')}
        self.assertEqual(found, expected)
        for name in expected:
            d = load_workflow(WORKFLOWS_DIR / name)
            self.assertIsInstance(d, dict)

    def test_every_workflow_has_name_and_triggers(self):
        for p in WORKFLOWS_DIR.glob('*.yml'):
            with self.subTest(workflow=p.name):
                d = load_workflow(p)
                self.assertIn('name', d)
                self.assertIn('on', d)

    def test_every_workflow_has_permissions_block(self):
        for p in WORKFLOWS_DIR.glob('*.yml'):
            with self.subTest(workflow=p.name):
                d = load_workflow(p)
                perms = d.get('permissions')
                self.assertIsInstance(perms, dict,
                                        f'{p.name} is missing a permissions block')
                self.assertEqual(perms, {'contents': 'read'},
                                 f'{p.name} permissions must be least-privilege contents: read')

    def test_no_workflow_references_repository_secrets(self):
        for p in WORKFLOWS_DIR.glob('*.yml'):
            with self.subTest(workflow=p.name):
                text = p.read_text(encoding='utf-8')
                self.assertNotIn('secrets.', text,
                                 f'{p.name} references repository secrets')
                self.assertNotIn('GITHUB_TOKEN', text.replace('contents: read', ''),
                                 f'{p.name} references GITHUB_TOKEN beyond the least-privilege block')

    def test_no_workflow_uses_pull_request_target_trigger(self):
        for p in WORKFLOWS_DIR.glob('*.yml'):
            with self.subTest(workflow=p.name):
                text = p.read_text(encoding='utf-8')
                self.assertNotRegex(text, r'(?m)pull_request_target',
                                    f'{p.name} uses pull_request_target (unsafe for untrusted PRs)')

    def test_no_workflow_uses_continue_on_error(self):
        for p in WORKFLOWS_DIR.glob('*.yml'):
            with self.subTest(workflow=p.name):
                d = load_workflow(p)
                for job_name, job in (d.get('jobs') or {}).items():
                    self.assertNotIn('continue-on-error', job,
                                     f'{p.name} job {job_name} disables gate with continue-on-error')
                    for step in job.get('steps') or []:
                        self.assertNotIn('continue-on-error', step,
                                         f'{p.name} job {job_name} disables gate via continue-on-error')

    def test_no_floating_action_refs_anywhere(self):
        for p in WORKFLOWS_DIR.glob('*.yml'):
            with self.subTest(workflow=p.name):
                d = load_workflow(p)
                for job_name, job in (d.get('jobs') or {}).items():
                    for step in job.get('steps') or []:
                        uses = step.get('uses')
                        if not uses:
                            continue
                        self.assertRegex(uses.split('@', 1)[1], SHA_PIN_RE,
                                         f'{p.name} job {job_name} step uses floating ref {uses}')

    def test_actions_checkout_and_setup_python_are_full_sha_pinned(self):
        for p in WORKFLOWS_DIR.glob('*.yml'):
            with self.subTest(workflow=p.name):
                text = p.read_text(encoding='utf-8')
                self.assertNotIn('actions/checkout@v', text)
                self.assertNotIn('actions/setup-python@v', text)


class TestResearchBranchWorkflow(unittest.TestCase):
    def test_has_four_jobs(self):
        d = load_workflow(WORKFLOWS_DIR / 'research_branch.yml')
        self.assertEqual(set(d['jobs']),
                         {'unittest', 'runtime-bundle', 'catalog-structure', 'readme-static-checks'})

    def test_runtime_bundle_job_uses_full_history_for_determinism_gate(self):
        d = load_workflow(WORKFLOWS_DIR / 'research_branch.yml')
        job = d['jobs']['runtime-bundle']
        checkout = next(s for s in job['steps'] if s.get('uses', '').startswith('actions/checkout'))
        self.assertEqual(checkout.get('with', {}).get('fetch-depth'), 0)

    def test_runtime_bundle_job_runs_determinism_and_validator_and_schema_and_audit(self):
        d = load_workflow(WORKFLOWS_DIR / 'research_branch.yml')
        steps_text = '\n'.join(step.get('run', '') for step in d['jobs']['runtime-bundle']['steps'])
        self.assertIn('generate_runtime_bundle.py --check', steps_text)
        self.assertIn('validate_runtime_bundle.py', steps_text)
        self.assertIn('test_schema_validation.py', steps_text)
        self.assertIn('audit_research_data.py', steps_text)

    def test_unittest_job_runs_from_scripts_directory(self):
        d = load_workflow(WORKFLOWS_DIR / 'research_branch.yml')
        steps_text = '\n'.join(step.get('run', '') for step in d['jobs']['unittest']['steps'])
        self.assertIn('cd scripts', steps_text)
        self.assertIn('python -m unittest discover tests/', steps_text)

    def test_pins_python_and_dependencies_via_env(self):
        d = load_workflow(WORKFLOWS_DIR / 'research_branch.yml')
        env = d.get('env', {})
        self.assertEqual(env.get('PYTHON_VERSION'), '3.12')
        self.assertEqual(env.get('JSONSCHEMA_VERSION'), '4.26.0')
        self.assertEqual(env.get('REQUESTS_VERSION'), '2.34.2')

    def test_unittest_job_runs_on_correct_event_triggers(self):
        d = load_workflow(WORKFLOWS_DIR / 'research_branch.yml')
        triggers = d.get('on') or {}
        self.assertIn('push', triggers)
        self.assertIn('pull_request', triggers)


class TestAlignedMasterWorkflows(unittest.TestCase):
    """test_of_validate_package.yml + test_of_push_and_pull.yml + validate_links.yml"""

    def test_master_workflows_keep_master_trigger(self):
        for name in ('test_of_validate_package.yml', 'test_of_push_and_pull.yml'):
            with self.subTest(workflow=name):
                d = load_workflow(WORKFLOWS_DIR / name)
                triggers = d.get('on') or {}
                self.assertIn('push', triggers)
                self.assertIn('pull_request', triggers)
                for t in ('push', 'pull_request'):
                    if isinstance(triggers.get(t), dict):
                        self.assertEqual(triggers[t].get('branches'), ['master'])

    def test_validate_links_keeps_schedule_and_dispatch_triggers(self):
        d = load_workflow(WORKFLOWS_DIR / 'validate_links.yml')
        triggers = d.get('on') or {}
        self.assertIn('schedule', triggers)
        self.assertIn('workflow_dispatch', triggers)

    def test_validate_package_workflow_runs_unittest_from_scripts_directory(self):
        d = load_workflow(WORKFLOWS_DIR / 'test_of_validate_package.yml')
        steps_text = '\n'.join(step.get('run', '') for step in d['jobs']['unittest']['steps'])
        self.assertIn('cd scripts', steps_text)
        self.assertIn('python -m unittest discover tests/', steps_text)

    def test_push_and_pull_workflow_runs_format_and_duplicate_link_gates(self):
        d = load_workflow(WORKFLOWS_DIR / 'test_of_push_and_pull.yml')
        steps_text = '\n'.join(step.get('run', '') for step in d['jobs']['tests']['steps'])
        self.assertIn('scripts/validate/format.py', steps_text)
        self.assertIn('--only_duplicate_links_checker', steps_text)

    def test_validate_links_runs_link_validator_with_filename_env(self):
        d = load_workflow(WORKFLOWS_DIR / 'validate_links.yml')
        steps_text = '\n'.join(step.get('run', '') for step in d['jobs']['validate_links']['steps'])
        self.assertIn('scripts/validate/links.py', steps_text)
        self.assertIn('${FILENAME}', steps_text)


class TestRequirementsFile(unittest.TestCase):
    def test_requirements_file_exists(self):
        self.assertTrue(REQUIREMENTS.exists())

    def test_every_dependency_is_pinned_with_double_equals(self):
        for i, line in enumerate(REQUIREMENTS.read_text(encoding='utf-8').splitlines(), 1):
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            if line.startswith('-r') or line.startswith('--'):
                # a require/option line, not a dependency
                continue
            self.assertIn('==', line,
                          f'requirements.txt line {i} is not pinned with ==: {line!r}')

    def test_no_loose_version_specifiers(self):
        for i, line in enumerate(REQUIREMENTS.read_text(encoding='utf-8').splitlines(), 1):
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            self.assertNotRegex(line, r'(>=|<=|~=|\*|\^|\+)',
                                f'requirements.txt line {i} has a loose specifier: {line!r}')

    def test_no_git_or_file_references(self):
        for i, line in enumerate(REQUIREMENTS.read_text(encoding='utf-8').splitlines(), 1):
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            self.assertNotRegex(line, r'(git\+|file:|http://|https://)',
                                f'requirements.txt line {i} is not a plain pinned dependency: {line!r}')

    def test_requests_pin_matches_workflow_env_pin(self):
        reqs = REQUIREMENTS.read_text(encoding='utf-8')
        self.assertIn('requests==2.34.2', reqs)
        research = load_workflow(WORKFLOWS_DIR / 'research_branch.yml')
        self.assertEqual(research.get('env', {}).get('REQUESTS_VERSION'), '2.34.2')


if __name__ == '__main__':
    unittest.main()
