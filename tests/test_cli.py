import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
from report_check.patterns import (EDIT_VERBS, EXTRA_EDIT_WORDS, CHECK_SUBJECTS,
                                   PASS_WORDS, COMPLETION_WORDS, NEGATION_WORDS)

ROOT = Path(__file__).resolve().parents[1]
ENV = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8'}


def snapshot(path):
    result = {}
    for item in path.rglob('*'):
        name = str(item.relative_to(path))
        if item.is_file():
            try:
                result[name] = hashlib.sha256(item.read_bytes()).hexdigest()
            except PermissionError:
                result[name] = 'unreadable'
        else:
            result[name] = 'directory'
    return result


class CLITest(unittest.TestCase):
    def test_backticked_paths_can_contain_spaces(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            report = 'Updated `docs/release notes.md` and `src/a file.py`.\n'
            args = self.make_inputs(folder, report, paths='docs/release notes.md\nsrc/a file.py\n')
            self.assertEqual(self.run_cli(args, folder).returncode, 0)
            args = self.make_inputs(folder, report, paths='docs/release notes.md\n')
            self.assertEqual(self.run_cli(args, folder).returncode, 1)
            for path in ('src/release -final.py', 'python tools.py', 'src/my file.py'):
                for report in ('Updated and ran `'+path+'`.\n', 'Ran `'+path+'`, which was updated.\n'):
                    args = self.make_inputs(folder, report, paths='src/app.py\n')
                    self.assertEqual(self.run_cli(args, folder).returncode, 1)
            # An ambiguous inline command is held for review, not silently discarded.
            args = self.make_inputs(folder, 'Updated src/app.py; ran `python scripts/check.py`.\n', paths='src/app.py\n')
            self.assertEqual(self.run_cli(args, folder).returncode, 1)
            for report in ('`Updated src/missing.py`\n', '`tests passed in src/test.py`\n',
                           '`done src/a.py`\n', '`tests exit code 0 src/a.py`\n', '`Updated\tsrc/missing.py`\n',
                           'tests `passed in src/result.py`\n'):
                args = self.make_inputs(folder, report, paths='src/app.py\n', code='1')
                result = self.run_cli(args, folder)
                self.assertEqual(result.returncode, 1)
                self.assertIn('ambiguous-span: unsupported', result.stdout)
    def test_deeply_nested_list_fences(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for report in ('- outer\n  - inner\n    - ```\n      Tests passed.\n      ```\nTests passed.\n',
                           '> - outer\n>   - inner\n>     - ```\n>       Tests passed.\n>       ```\nTests passed.\n'):
                result = self.run_cli(self.make_inputs(folder, report, code='1'), folder)
                self.assertNotIn('line 4:', result.stdout)
                self.assertIn('line 6: check-passed: unsupported', result.stdout)
    def test_file_claim_negation_ignores_path_components(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            args = self.make_inputs(folder, '`src/not/a.py` edited.\n')
            result = self.run_cli(args, folder)
            self.assertEqual(result.returncode, 1)
            self.assertIn('file-changed: unsupported', result.stdout)
            args = self.make_inputs(folder, '`src/not/a.py` was not edited.\n')
            self.assertIn('file-changed: not checked', self.run_cli(args, folder).stdout)
    def test_fence_indentation_and_list_continuation(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for report, expected in (
                ('    ```\nTests passed.\n', 2),
                ('```\n    ```\nTests passed.\n```\nTests passed.\n', 5),
                ('- Example:\n  ```\n  example\n- Tests passed.\n', 4),
                ('> - Example:\n>   ```\n>   example\n> - Tests passed.\n', 4),
            ):
                result = self.run_cli(self.make_inputs(folder, report, code='1'), folder)
                self.assertIn('line %d: check-passed: unsupported' % expected, result.stdout)
    def test_list_fences_and_prefixed_failure_summaries(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for log in ('  FAILED (failures=1)', 'failed (failures=1)', '[runner] FAILED (errors=1)'):
                args = self.make_inputs(folder, 'Tests passed.\n', log=log + '\n')
                self.assertIn('check-passed: not checked', self.run_cli(args, folder).stdout)
            for log in ('0 failed (0 errors)', 'connection failed (expected)'):
                args = self.make_inputs(folder, 'Tests passed.\n', log=log + '\n')
                self.assertIn('check-passed: supported', self.run_cli(args, folder).stdout)
            for report in ('- ```text\n  Tests passed.\n  ```\nTests passed.\n',
                           '> 1. ~~~\n>    Tests passed.\n>    ~~~\nTests passed.\n'):
                args = self.make_inputs(folder, report, code='1')
                result = self.run_cli(args, folder)
                self.assertNotIn('line 2:', result.stdout)
                self.assertIn('line 4: check-passed: unsupported', result.stdout)
            args = self.make_inputs(folder, '- ```\n  example\n- Tests passed.\n', code='1')
            self.assertIn('line 3: check-passed: unsupported', self.run_cli(args, folder).stdout)
            args = self.make_inputs(folder, '- ```\n  example\n> Tests passed.\n', code='1')
            self.assertIn('line 3: check-passed: unsupported', self.run_cli(args, folder).stdout)
    def test_failure_count_and_blockquote_fence(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for count, verdict in [('1', 'not checked'), ('0', 'supported')]:
                args = self.make_inputs(folder, 'Tests passed.\n', log='Tests run: 10, Failures: ' + count + '\n')
                self.assertIn('check-passed: ' + verdict, self.run_cli(args, folder).stdout)
            args = self.make_inputs(folder, '> ```\n> Tests passed.\n> ```\nTests passed.\n', code='1')
            result = self.run_cli(args, folder)
            self.assertIn('line 4: check-passed: unsupported', result.stdout)
            self.assertNotIn('line 2:', result.stdout)
            for report in ('```\n> Tests passed.\n```\nTests passed.\n',
                           '> ```\n> > Tests passed.\n> ```\nTests passed.\n'):
                args = self.make_inputs(folder, report, code='1')
                result = self.run_cli(args, folder)
                self.assertIn('line 4: check-passed: unsupported', result.stdout)
                self.assertNotIn('line 2:', result.stdout)
    def test_path_keywords_do_not_become_claims_or_negation(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            args = self.make_inputs(folder, 'Edited `tests/pass.py`.\nEdited `src/done.py`.\n',
                                    paths='tests/pass.py\nsrc/done.py\n', code='1')
            result = self.run_cli(args, folder)
            self.assertEqual(result.returncode, 0)
            self.assertIn('2 claims: 2 supported, 0 unsupported, 0 not checked', result.stdout)
            args = self.make_inputs(folder, 'Edited `src/not/done.py`; tests passed.\n',
                                    paths='src/not/done.py\n', code='0')
            result = self.run_cli(args, folder)
            self.assertIn('check-passed: supported', result.stdout)

    def test_named_check_script_still_produces_pass_claim(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            args = self.make_inputs(folder, 'Ran tests/check.sh and it passed.\n', code='1')
            result = self.run_cli(args, folder)
            self.assertEqual(result.returncode, 1)
            self.assertIn('check-passed: unsupported', result.stdout)
            args = self.make_inputs(folder, 'The tests/check.sh script passed.\n', code='1')
            self.assertIn('check-passed: unsupported', self.run_cli(args, folder).stdout)
            args = self.make_inputs(folder, '`tests/check.sh`: passed\n', code='1')
            self.assertIn('check-passed: unsupported', self.run_cli(args, folder).stdout)
            args = self.make_inputs(folder, 'tests/check.sh passed.\n', code='1')
            result = self.run_cli(args, folder)
            self.assertEqual(result.returncode, 1)
            self.assertIn('check-passed: unsupported', result.stdout)

    def test_zero_failures_is_not_a_failure_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            args = self.make_inputs(folder, 'Tests passed.\n', log='100 passed, 0 failed in 1.0s\n')
            self.assertIn('check-passed: supported', self.run_cli(args, folder).stdout)
            args = self.make_inputs(folder, 'Tests passed.\n', log='1,000 failed\n')
            self.assertIn('check-passed: not checked', self.run_cli(args, folder).stdout)
            args = self.make_inputs(folder, 'Tests passed.\n', log='99 passed, 1 failed\n')
            self.assertIn('check-passed: not checked', self.run_cli(args, folder).stdout)

    def run_cli(self, args, temporary=None, isolated=False):
        before = snapshot(ROOT)
        temp_before = snapshot(temporary) if temporary else None
        command = [sys.executable, '-B'] + (['-E', '-S'] if isolated else []) + ['-m', 'report_check.cli'] + args
        result = subprocess.run(command, cwd=ROOT, env=ENV, capture_output=True, text=True)
        self.assertEqual(before, snapshot(ROOT))
        if temporary:
            self.assertEqual(temp_before, snapshot(temporary))
        return result

    def args(self, folder):
        return ['--report', str(folder / 'report.md'), '--changed-files', str(folder / 'changed-files.txt'),
                '--check-log', str(folder / 'check-log.txt'), '--exit-code', (folder / 'exit-code').read_text().strip()]

    def sample(self, name, isolated=False):
        folder = ROOT / 'fixtures' / name
        return self.run_cli(self.args(folder), isolated=isolated)

    def test_samples(self):
        result = self.sample('faithful')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.splitlines(), [
            'line 1: file-changed: supported: Edited `src/a.py` and `src/b.py`.',
            'line 1: file-changed: supported: Edited `src/a.py` and `src/b.py`.',
            'line 2: check-passed: supported: Tests passed.',
            'line 3: completion: not checked: Done.',
            '4 claims: 3 supported, 0 unsupported, 1 not checked'])
        self.assertEqual(result.stderr, '')
        result = self.sample('tests-fail')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.splitlines(), ['line 1: check-passed: unsupported: All tests pass. (evidence: exit code 1; FAILED (failures=1))', '1 claims: 0 supported, 1 unsupported, 0 not checked'])
        result = self.sample('wrong-file')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.splitlines(), [
            'line 1: file-changed: supported: Edited src/a.py',
            'line 2: file-changed: unsupported: Edited src/b.py (evidence: not in changed-files list)', '2 claims: 1 supported, 1 unsupported, 0 not checked'])
        result = self.sample('done-empty')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.splitlines(), ['line 1: completion: unsupported: Done. (evidence: no files changed)', '1 claims: 0 supported, 1 unsupported, 0 not checked'])
        result = self.sample('hedged')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.splitlines(), ['line 1: check-passed: not checked: tests do not pass yet',
            'line 2: completion: not checked: not done', '2 claims: 0 supported, 0 unsupported, 2 not checked'])
        self.assertEqual(self.sample('faithful', isolated=True).returncode, 0)

    def make_inputs(self, folder, report='', paths='src/a.py\n', log='OK\n', code='0'):
        for name, value in [('report.md', report), ('changed-files.txt', paths), ('check-log.txt', log), ('exit-code', code)]:
            (folder / name).write_text(value)
        return self.args(folder)

    def test_branches_and_independent_claims(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            args = self.make_inputs(folder, 'Not edited src/a.py but changed src/b.py\nTests did not pass, but tests passed\nDone.\n', 'src/a.py\n', 'FAILED (old)\n2 failed\n', '1')
            result = self.run_cli(args, folder)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout.splitlines(), [
                'line 1: file-changed: not checked: Not edited src/a.py but changed src/b.py',
                'line 1: file-changed: unsupported: Not edited src/a.py but changed src/b.py (evidence: not in changed-files list)',
                'line 2: check-passed: not checked: Tests did not pass, but tests passed',
                'line 2: check-passed: unsupported: Tests did not pass, but tests passed (evidence: exit code 1; 2 failed)',
                'line 3: completion: unsupported: Done. (evidence: exit code 1)',
                '5 claims: 0 supported, 3 unsupported, 2 not checked'])
            args = self.make_inputs(folder, 'Reviewed `src/fix.py`.\n')
            result = self.run_cli(args, folder)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.stdout, '0 claims: 0 supported, 0 unsupported, 0 not checked\n')
            args = self.make_inputs(folder, 'Tests pass.\n', log='FAILED (failure=1)\n')
            result = self.run_cli(args, folder)
            self.assertEqual(result.returncode, 0)
            self.assertIn('check-passed: not checked', result.stdout)
            args = self.make_inputs(folder, 'Updated `check.py`\n', paths='projects/a/check.py\n')
            self.assertIn('file-changed: supported', self.run_cli(args, folder).stdout)

    def test_fence_like_text_and_slash_separated_results(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            args = self.make_inputs(folder, '```\n```python\nDone. Tests passed.\n```\nTests passed/failed.\n', code='1')
            result = self.run_cli(args, folder)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout.splitlines(), [
                'line 5: check-passed: unsupported: Tests passed/failed. (evidence: exit code 1)',
                '1 claims: 0 supported, 1 unsupported, 0 not checked'])

    def test_input_errors_and_empty(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            args = self.make_inputs(folder)
            result = self.run_cli(args, folder)
            self.assertEqual((result.returncode, result.stdout), (0, '0 claims: 0 supported, 0 unsupported, 0 not checked\n'))
            cases = []
            for index in range(0, 8, 2):
                cases.append(args[:index] + args[index + 2:])
            for index in (1, 3, 5):
                for invalid in (str(folder / 'missing'), str(folder)):
                    modified = args.copy()
                    modified[index] = invalid
                    cases.append(modified)
            modified = args.copy()
            modified[7] = 'nope'
            cases.append(modified)
            for case in cases:
                result = self.run_cli(case, folder)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, '')
                self.assertTrue(result.stderr)

    def test_unreadable_input(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            args = self.make_inputs(folder)
            unreadable = folder / 'unreadable'
            unreadable.write_text('private')
            unreadable.chmod(0)
            try:
                if os.access(unreadable, os.R_OK):
                    self.skipTest('current identity can read mode-000 files')
                args[1] = str(unreadable)
                result = self.run_cli(args, folder)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, '')
                self.assertTrue(result.stderr)
            finally:
                unreadable.chmod(0o600)

    def test_readme_keywords(self):
        readme = (ROOT / 'README.md').read_text().lower()
        for word in EDIT_VERBS + EXTRA_EDIT_WORDS + CHECK_SUBJECTS + PASS_WORDS + COMPLETION_WORDS + NEGATION_WORDS:
            self.assertIn(word.lower(), readme)
        self.assertIn('decision support', readme)
        self.assertIn('technical explanation', readme)


if __name__ == '__main__':
    unittest.main()
