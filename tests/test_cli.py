import hashlib
import io
import os
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from report_check import patterns

sys.dont_write_bytecode = True
from report_check.patterns import (EDIT_VERBS, EXTRA_EDIT_WORDS, CHECK_SUBJECTS,
                                   PASS_WORDS, COMPLETION_WORDS, NEGATION_WORDS, find_claims)

ROOT = Path(__file__).resolve().parents[1]
ENV = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8'}


def invoke(args):
    from report_check.cli import main
    out, err = io.StringIO(), io.StringIO()
    saved = sys.argv
    try:
        sys.argv = ['report-check', *args]
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = main()
            except SystemExit as exc:
                code = 0 if exc.code is None else exc.code if isinstance(exc.code, int) else 1
    finally:
        sys.argv = saved
    return subprocess.CompletedProcess(args, code, out.getvalue(), err.getvalue())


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
    def test_negation_scan_does_not_materialize_trailing_words(self):
        class TrackingWords:
            count = 0
            def finditer(self, text):
                for match in original.finditer(text):
                    self.count += 1
                    yield match

        original = patterns.WORD_RE
        tracker = TrackingWords()
        with patch.object(patterns, 'WORD_RE', tracker):
            claims = find_claims('updated src/a ' + 'text ' * 10000)
        self.assertEqual(len([claim for claim in claims if claim.kind == 'file-changed']), 1)
        self.assertLessEqual(tracker.count, 2)

    def test_nearest_edit_ties_and_negation_boundaries(self):
        cases = (('not edited src/a updated', [('src/a', True)]),
                 ('src/a was updated', [('src/a', False)]),
                 ('can’t edit src/a', [('src/a', True)]),
                 ('never updated é/ø.py', [('é/ø.py', True)]),
                 ('not updated src/not/a.py but later changed src/b.py',
                  [('src/not/a.py', True), ('src/b.py', False)]))
        for report, expected in cases:
            with self.subTest(report=report):
                actual = [(claim.subject, claim.negated) for claim in find_claims(report) if claim.kind == 'file-changed']
                self.assertEqual(actual, expected)

    def test_many_edits_and_paths_keep_nearest_negation(self):
        claims = find_claims(' '.join(['not updated src/a', 'note details context updated src/b'] * 2000))
        file_claims = [claim for claim in claims if claim.kind == 'file-changed']
        self.assertEqual(len(file_claims), 4000)
        self.assertTrue(file_claims[0].negated)
        self.assertFalse(file_claims[1].negated)

    def test_many_ambiguous_paths_share_one_preview(self):
        claims = find_claims('tests/passed ' * 4000)
        self.assertEqual(len(claims), 4000)
        self.assertTrue(all(claim.text is claims[0].text for claim in claims))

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
    def test_noninterrupting_ordered_fence_requires_review(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for marker in ('2.', '7)', '0002.'):
                with self.subTest(marker=marker):
                    report = 'paragraph\n' + marker + ' ```\n   Tests passed.\n   ```\n'
                    args = self.make_inputs(folder, report, code='1')
                    result = self.run_cli(args, folder)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn('ambiguous-span: unsupported', result.stdout)
            for report in ('paragraph\n2. item\n   ```\n   Tests passed.\n   ```\n',
                           '> paragraph\n> 2. item\n>    ```\n>    Tests passed.\n>    ```\n'):
                with self.subTest(report=report):
                    result = self.run_cli(self.make_inputs(folder, report, code='1'), folder)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn('ambiguous-span: unsupported', result.stdout)
            for report in ('paragraph\n1. \n2. ```\n   Tests passed.\n   ```\n',
                           '> paragraph\n> 1. \n> 2. ```\n>    Tests passed.\n>    ```\n',
                           '- paragraph\n  1. \n  2. ```\n     Tests passed.\n     ```\n'):
                with self.subTest(report=report):
                    result = self.run_cli(self.make_inputs(folder, report, code='1'), folder)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn('ambiguous-span: unsupported', result.stdout)
            for report in ('paragraph\n1. \n    ```\n    Tests passed.\n    ```\n',
                           '> paragraph\n> 1. \n>     ```\n>     Tests passed.\n>     ```\n',
                           '- paragraph\n  1. \n      ```\n      Tests passed.\n      ```\n'):
                with self.subTest(report=report):
                    result = self.run_cli(self.make_inputs(folder, report, code='1'), folder)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn('ambiguous-span: unsupported', result.stdout)
            for report in ('1. item\n2. ```\n   example\n   ```\n',
                           '> \n> 2. ```\n>    example\n>    ```\n'):
                with self.subTest(report=report):
                    result = self.run_cli(self.make_inputs(folder, report), folder)
                    self.assertNotIn('ambiguous-span', result.stdout)
            report = 'paragraph\n1. ```\n   Tests passed.\n   ```\n'
            result = self.run_cli(self.make_inputs(folder, report, code='1'), folder)
            self.assertNotIn('ambiguous-span', result.stdout)

    def test_html_blocks_require_review_before_uncertain_fences(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            reports = ('- - <div>\n    ```\n    Tests passed.\n    ```\n',
                       '- > <div>\n  > ```\n  > Tests passed.\n  > ```\n',
                       '<div>\n- item\n\n  1. item\n    2. ```\n       Tests passed.\n       ```\n',
                       '<!--\n```\n-->\nTests passed.\n',
                       '> <div>\n> - item\n> \n>   1. item\n>     2. ```\n>        Tests passed.\n>        ```\n')
            for report in reports:
                with self.subTest(report=report):
                    result = self.run_cli(self.make_inputs(folder, report, code='1'), folder)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn('ambiguous-span: unsupported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, '```\n<div>\n```\n'), folder)
            self.assertNotIn('ambiguous-span', result.stdout)

    def test_embedded_link_delimiters_in_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for path in ('src/[a](b).py', 'src/a[b].py', 'src/a(b).py'):
                with self.subTest(path=path):
                    result = self.run_cli(self.make_inputs(folder, 'Edited ' + path + '.\n', paths=path + '\n'), folder)
                    self.assertIn('ambiguous-span: unsupported', result.stdout)
                    self.assertNotIn('file-changed: supported', result.stdout)
                    result = self.run_cli(self.make_inputs(folder, 'Edited `' + path + '`.\n', paths=path + '\n'), folder)
                    self.assertIn('file-changed: supported', result.stdout)

    def test_emphasized_bare_paths_match_changed_files(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for report in ('Edited **src/a.py**.\n', 'Edited __src/a.py__.\n',
                           'Edited *src/a.py*.\n', 'Edited _src/a.py_.\n',
                           'Edited ***src/a.py***.\n', 'Edited **"src/a.py"**.\n',
                           'Edited "src/a.py".\n', "Edited 'src/a.py'.\n"):
                with self.subTest(report=report):
                    args = self.make_inputs(folder, report, paths='src/a.py\n')
                    result = self.run_cli(args, folder)
                    self.assertIn('ambiguous-span: unsupported', result.stdout)
                    self.assertNotIn('file-changed: supported', result.stdout)
            for report in ('Edited *src/a.py\\*.\n', 'Edited **src/a.py*.\n', '**Edited src/a.py**\n', 'Edited **src/a.py**/part\n', 'Edited src/_a_/b.py.\n', 'Edited src/a`b.py.\n', 'Edited [src/a.py](https://example.com).\n', 'Edited `src/a.py\n', 'Edited _src/a.py now_.\n', 'Edited [src/a.py](https://example.com "title").\n'):
                result = self.run_cli(self.make_inputs(folder, report, paths='src/a.py\n'), folder)
                self.assertIn('ambiguous-span: unsupported', result.stdout)
            for report, path in (('Edited **src/a.py_**.\n', 'src/a.py_'), ('Edited _pass/fail_.\n', '_pass/fail_')):
                result = self.run_cli(self.make_inputs(folder, report, paths=path + '\n'), folder)
                self.assertIn('ambiguous-span: unsupported', result.stdout)
                self.assertNotIn('file-changed: supported', result.stdout)
            for report in ('**Edited src/a.py now**\n', '_Edited src/a.py now_\n'):
                result = self.run_cli(self.make_inputs(folder, report, paths='src/a.py\n'), folder)
                self.assertIn('ambiguous-span: unsupported', result.stdout)
                self.assertNotIn('file-changed: supported', result.stdout)
            for report in ('**Tests passed** on 11/20.\n', "See docs/user's-guide.md.\n"):
                result = self.run_cli(self.make_inputs(folder, report, paths='src/a.py\n'), folder)
                self.assertNotIn('ambiguous-span', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Edited `[src/a.py](relative)`\n', paths='[src/a.py](relative)\n'), folder)
            self.assertIn('file-changed: supported', result.stdout)
            self.assertNotIn('ambiguous-span', result.stdout)
            for report, path in (('Edited src/a.py. **Tests passed**.\n', 'src/a.py'), ('Updated src/foo_bar_baz.py.\n', 'src/foo_bar_baz.py'), ('Edited _config/a.py and see `foo_bar`.\n', '_config/a.py')):
                result = self.run_cli(self.make_inputs(folder, report, paths=path + '\n'), folder)
                self.assertIn('file-changed: supported', result.stdout)
                self.assertNotIn('ambiguous-span', result.stdout)
            for report, paths in (('Did not edit `src/a.py`, but edited ``src/b.py``.\n', 'src/a.py\n'), ('See [src/a.py](not), edited src/b.py.\n', ''), ('Edited src/_foo_bar_/a.py.\n', 'src/_foo_bar_/a.py\n')):
                result = self.run_cli(self.make_inputs(folder, report, paths=paths), folder)
                self.assertNotEqual(result.returncode, 0)
            result = self.run_cli(self.make_inputs(folder, 'Edited c/d and [not edited](a/b).\n', paths='c/d\n'), folder)
            self.assertIn('ambiguous-span: unsupported', result.stdout)
            for report in ('Did not edit [edited missing/file](url) but implemented\n', 'Not ``a/b`` [edited missing/file](url) ``a/b``\n', 'Edited [not edited](a/b).\n', '[see ``a/b](x) [reference](a/not) implemented\n', '[see ``src/a](url) Implemented feature\n', '[see ``src/a](url) edited src/b.py\n', '[Implemented feature](docs/help.md)\n', '[Edited src/a.py](url).\n', 'Did not edit `src/a.py`, but [edited src/b.py](url).\n', 'Edited `note ``src/a`b.py``.\n', 'Not _edited src/a.py_ but _edited src/b.py_.\n', 'Did not edit [src/a.py](url),edited src/b.py.\n', 'Edited [guide](docs/help.md).\n'):
                result = self.run_cli(self.make_inputs(folder, report, paths=''), folder)
                self.assertNotEqual(result.returncode, 0)
            result = self.run_cli(self.make_inputs(folder, 'Edited `a``b` and src/a.py.\n', paths='src/a.py\n'), folder)
            self.assertIn('file-changed: supported', result.stdout)
            self.assertNotIn('ambiguous-span', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Edited \\`` src/a.py ``.\n', paths='src/a.py\n', code='0'), folder)
            self.assertIn('ambiguous-span: unsupported', result.stdout)
            self.assertNotIn('file-changed: supported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'done ' * 101 + '\n', paths='', code='0'), folder)
            self.assertIn('ambiguous-span: unsupported', result.stdout)
            for report in ('Not [guide](a/b) tests passed.\n', 'Not [guide](a/b) done.\n'):
                result = self.run_cli(self.make_inputs(folder, report, paths=''), folder)
                self.assertIn('not checked', result.stdout)
                self.assertNotIn(': supported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Tests [not yet](a/b) passed.\n', paths='', code='0'), folder)
            self.assertIn('check-passed: not checked', result.stdout)
            for report in ('[not/a edited missing/file](url)\n', '[a/not implemented](url)\n'):
                result = self.run_cli(self.make_inputs(folder, report, paths=''), folder)
                self.assertNotEqual(result.returncode, 0)
            for report in ('Tests [not](a/b) passed but succeeded.\n', 'Tests [not](a/b) passed, then succeeded.\n', 'Tests [not](a/b) passed, tests passed.\n', 'Tests [not](a/b) passed, implemented.\n', 'Tests [not](a/b) passed and implemented.\n', 'Not done. Edited [missing/file](url).\n', 'Not done. [edited missing/file](url).\n', 'Not done but _edited missing/file_.\n', 'Tests [not](a/b) passed but implemented.\n', 'Not [implemented. implemented](a/b).\n', 'Tests [not](a/b) passed. Build passed.\n', 'Did not edit ``a/b`` and [edited c/d](url).\n'):
                result = self.run_cli(self.make_inputs(folder, report, paths='', code='1'), folder)
                self.assertNotEqual(result.returncode, 0)
            result = self.run_cli(self.make_inputs(folder, 'Tests [not](a/b) and checks passed.\n', paths='', code='1'), folder)
            self.assertIn('ambiguous-span: unsupported', result.stdout)
            for report in ('[Tests not yet](a/b) passed.\n', '[Tests have not yet](a/b) passed.\n', 'Tests [not yet](a/b) and checks passed.\n'):
                result = self.run_cli(self.make_inputs(folder, report, paths='', code='0'), folder)
                self.assertIn('ambiguous-span: unsupported', result.stdout)
            for report in ('[No tests](a/b) passed.\n', 'Tests [not](a/b) run, feature implemented.\n'):
                result = self.run_cli(self.make_inputs(folder, report, paths='', code='0'), folder)
                self.assertIn('ambiguous-span: unsupported', result.stdout)
                self.assertNotIn('check-passed: supported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Did not inspect ``a/b`` and [edited c/d](url).\n', paths='', code='0'), folder)
            self.assertNotEqual(result.returncode, 0)
            result = self.run_cli(self.make_inputs(folder, 'Not done with ``a/b``, [edited c/d](url).\n', paths='', code='1'), folder)
            self.assertNotEqual(result.returncode, 0)
            result = self.run_cli(self.make_inputs(folder, '[Tests](a/b) [not yet](c/d) passed.\n', paths='', code='0'), folder)
            self.assertNotIn('check-passed: supported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'No tests were run, checks passed.\n', paths='', code='1'), folder)
            self.assertIn('ambiguous-span: unsupported', result.stdout)
            for report in ('No tests passed, deployment succeeded.\n', 'No tests passed and exit code 0.\n'):
                result = self.run_cli(self.make_inputs(folder, report, paths='', code='1'), folder)
                self.assertIn('check-passed: unsupported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Tests have [not yet](a/b) passed.\n', paths='', code='0'), folder)
            self.assertIn('check-passed: not checked', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Tests [not](a/b) ran and passed.\n', paths='', code='1'), folder)
            self.assertIn('ambiguous-span: unsupported', result.stdout)
            for report in ('Tests [not yet](a/b) have successfully passed.\n', 'Tests [not yet](a/b) already passed.\n'):
                result = self.run_cli(self.make_inputs(folder, report, paths='', code='0'), folder)
                self.assertIn('check-passed: not checked', result.stdout)
            for report in ('Tests were not run and subsequently passed.\n', 'Tests did not run during the deployment and passed.\n'):
                result = self.run_cli(self.make_inputs(folder, report, paths='', code='1'), folder)
                self.assertIn('check-passed: unsupported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Tests have ' + ' ' * 130 + "[didn't](a/b) passed.\n", paths='', code='0'), folder)
            self.assertNotIn('check-passed: supported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Tests not run and later passed.\n', paths='', code='1'), folder)
            self.assertIn('check-passed: unsupported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Tests [not yet](a/b) passed or succeeded.\n', paths='', code='0'), folder)
            self.assertEqual(result.stdout.count('check-passed: not checked'), 2)
            for code in ('0', '1'):
                result = self.run_cli(self.make_inputs(folder, 'Tests did not pass, nor succeeded.\n', paths='', code=code), folder)
                self.assertEqual(result.stdout.count('check-passed: not checked'), 2)
            result = self.run_cli(self.make_inputs(folder, 'Tests passed and the work is not finished and complete.\n', paths='', code='0'), folder)
            self.assertEqual(result.stdout.count('completion: not checked'), 2)
            result = self.run_cli(self.make_inputs(folder, 'Tests [not yet](a/b) really fully passed.\n', paths='', code='0'), folder)
            self.assertIn('check-passed: not checked', result.stdout)
            for report in ('No tests, checks passed.\n', 'No tests, checks and build passed.\n', 'No tests and build passed.\n', 'No tests or checks passed.\n', 'Tests [not](a/b), exit code 0.\n'):
                result = self.run_cli(self.make_inputs(folder, report, paths='', code='1'), folder)
                self.assertIn('ambiguous-span: unsupported', result.stdout)
            for report in ('No tests passed or succeeded.\n',):
                result = self.run_cli(self.make_inputs(folder, report, paths='', code='0'), folder)
                self.assertNotIn('check-passed: supported', result.stdout)
                self.assertIn('check-passed: not checked', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Not tests suite passed.\n', paths='', code='0'), folder)
            self.assertIn('check-passed: not checked', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Tests did not pass, succeed.\n', paths='', code='0'), folder)
            self.assertEqual(result.stdout.count('check-passed: not checked'), 2)
            self.assertNotIn('check-passed: supported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Tests failed and read [not](a/b) and checks passed.\n', paths='', code='1'), folder)
            self.assertIn('check-passed: unsupported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Tests did not pass and succeed.\n', paths='', code='0'), folder)
            self.assertEqual(result.stdout.count('check-passed: not checked'), 2)
            self.assertNotIn('check-passed: supported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Tests failed, read [not](a/b) and checks passed.\n', paths='', code='1'), folder)
            self.assertIn('check-passed: unsupported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Tests did not pass, or succeed.\n', paths='', code='0'), folder)
            self.assertEqual(result.stdout.count('check-passed: not checked'), 2)
            self.assertNotIn('check-passed: supported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Tests failed. Read [not](a/b) and checks passed.\n', paths='', code='1'), folder)
            self.assertIn('check-passed: unsupported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Tests did not pass or succeed.\n', paths='', code='1'), folder)
            self.assertNotIn('check-passed: unsupported', result.stdout)
            self.assertEqual(result.stdout.count('check-passed: not checked'), 2)
            result = self.run_cli(self.make_inputs(folder, 'See [not](a/b). Tests passed.\n', paths='', code='1'), folder)
            self.assertIn('check-passed: unsupported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Not `a/b` tests passed.\n', paths='a/b\n'), folder)
            self.assertIn('check-passed: not checked', result.stdout)
            for report, path in (('Edited `` `src/a.py ``.\n', '`src/a.py'), ('Edited ``./src/a.py``.\n', 'src/a.py'), ('Edited ``src/a.py``.\n', 'src/a.py'), ('Edited ``src/a`b.py``.\n', 'src/a`b.py')):
                result = self.run_cli(self.make_inputs(folder, report, paths=path + '\n'), folder)
                self.assertIn('file-changed: supported', result.stdout)
                self.assertNotIn('ambiguous-span', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Edited ``src/a.py`` and `src/b.py`.\n', paths='src/a.py\nsrc/b.py\n'), folder)
            self.assertEqual(result.stdout.count('file-changed: supported'), 2)
            self.assertNotIn('ambiguous-span', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Edited `src/a.py` and ``notes``.\n', paths='src/a.py\n'), folder)
            self.assertIn('file-changed: supported', result.stdout)
            self.assertNotIn('ambiguous-span', result.stdout)
            for report in ('[not implemented](docs/a)\n', 'Not [edited src/a](url)\n', 'Not ``a/b`` [edited missing/file](url)\n'):
                result = self.run_cli(self.make_inputs(folder, report, paths=''), folder)
                self.assertIn('ambiguous-span: not checked', result.stdout)
                self.assertNotIn('ambiguous-span: unsupported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Not [edited a/b](url), but edited c/d.\n', paths='c/d\n'), folder)
            self.assertIn('ambiguous-span: not checked', result.stdout)
            self.assertIn('file-changed: supported', result.stdout)
            self.assertNotIn('ambiguous-span: unsupported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Not ``a/b`` [edited missing/file](url) but edited c/d.\n', paths='c/d\n'), folder)
            self.assertNotIn('file-changed: unsupported', result.stdout)
            self.assertIn('file-changed: supported', result.stdout)
            self.assertIn('ambiguous-span: not checked', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Updated src/foo__bar.py.\n', paths='src/foo__bar.py\n'), folder)
            self.assertIn('file-changed: supported', result.stdout)
            self.assertNotIn('ambiguous-span', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Did not edit [src/a.py](https://example.com).\n', paths='src/a.py\n'), folder)
            self.assertIn('ambiguous-span: not checked', result.stdout)
            self.assertNotIn('ambiguous-span: unsupported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Edited ``src/a`b.py``.\n', paths='src/a\n'), folder)
            self.assertIn('file-changed: unsupported', result.stdout)
            self.assertNotIn('file-changed: supported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Edited [`src/a.py`](src/b.py).\n', paths='src/a.py\n'), folder)
            self.assertIn('ambiguous-span: unsupported', result.stdout)
            self.assertNotIn('file-changed: unsupported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Did not edit *src/a.py*.\n', paths='src/a.py\n'), folder)
            self.assertIn('ambiguous-span: not checked', result.stdout)
            self.assertNotIn('ambiguous-span: unsupported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Updated _config/a.py.\n', paths='_config/a.py\n'), folder)
            self.assertIn('file-changed: supported', result.stdout)
            self.assertNotIn('ambiguous-span', result.stdout)
            args = self.make_inputs(folder, 'Edited `**src/a.py**`.\n', paths='src/a.py\n')
            self.assertIn('file-changed: unsupported', self.run_cli(args, folder).stdout)

    def test_fence_inside_blockquote_inside_list(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            reports = ('- > ```\n  > Tests passed.\n  > ```\n',
                       '1. > ```\n   > Tests passed.\n   > ```\n',
                       '> - > ```\n>   > Tests passed.\n>   > ```\n',
                       '- > > ```\n  > > Tests passed.\n  > > ```\n')
            for report in reports:
                with self.subTest(report=report):
                    result = self.run_cli(self.make_inputs(folder, report, code='1'), folder)
                    self.assertEqual(result.returncode, 0)
                    self.assertNotIn('check-passed', result.stdout)
            result = self.run_cli(self.make_inputs(folder, '> - \t> ```\n>     > Tests passed.\n', code='1'), folder)
            self.assertIn('ambiguous-span: unsupported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, '>     > - > ```\n>\t>   > Tests passed.\n', code='1'), folder)
            self.assertIn('ambiguous-span: unsupported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, '    > - > ```\n>   > Tests passed.\n', code='1'), folder)
            self.assertIn('line 2: check-passed: unsupported', result.stdout)
            for report in ('- > ```\n  > code\n', '- > ```\n  > code\n- > Tests passed.\n'):
                result = self.run_cli(self.make_inputs(folder, report, code='1'), folder)
                self.assertNotIn('ambiguous-span', result.stdout)
            report = '- > ```\n  > code\tdata\n  > ```\t\n  > Tests passed.\n'
            result = self.run_cli(self.make_inputs(folder, report, code='1'), folder)
            self.assertIn('line 4: check-passed: unsupported', result.stdout)
            self.assertNotIn('ambiguous-span', result.stdout)
            for report in ('- > ```\n      > ```\n      > Tests passed.\n',
                           '- > ```\n  >\t```\n  > Tests passed.\n'):
                result = self.run_cli(self.make_inputs(folder, report), folder)
                self.assertIn('ambiguous-span: unsupported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, '-     > ```\n      > ```\n      > Tests passed.\n'), folder)
            self.assertNotIn('check-passed', result.stdout)
            for report in ('- > ```\n> Tests passed.\n> ```\n',
                           '- > ```bad`info\n  > Tests passed.\n  > ```\n'):
                with self.subTest(report=report):
                    result = self.run_cli(self.make_inputs(folder, report, code='1'), folder)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn('check-passed: unsupported', result.stdout)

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

    def test_backtick_in_opening_info_does_not_hide_claims(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for report in ('```bad`info\nTests passed.\n',
                           '````bad`info\nTests passed.\n',
                           '> ```bad`info\n> Tests passed.\n',
                           '- ```bad`info\n  Tests passed.\n'):
                with self.subTest(report=report):
                    result = self.run_cli(self.make_inputs(folder, report, code='1'), folder)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn('line 2: check-passed: unsupported', result.stdout)
            for report in ('```python\nTests passed.\n```\n',
                           '~~~bad`info\nTests passed.\n~~~\n'):
                with self.subTest(report=report):
                    result = self.run_cli(self.make_inputs(folder, report, code='1'), folder)
                    self.assertEqual(result.returncode, 0)
                    self.assertNotIn('check-passed', result.stdout)

    def test_non_ascii_whitespace_does_not_close_fence(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for marker in ('```', '~~~'):
                report = marker + '\n' + marker + '\u00a0\n' + marker + '\nTests passed.\n'
                with self.subTest(marker=marker):
                    result = self.run_cli(self.make_inputs(folder, report, code='1'), folder)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn('line 4: check-passed: unsupported', result.stdout)

    def test_unicode_separators_do_not_end_a_fence_line(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for marker in ('```', '~~~'):
                for separator in ('\u2028', '\u2029', '\u0085'):
                    report = marker + '\n' + marker + separator + '\n' + marker + '\nTests passed.\n'
                    with self.subTest(marker=marker, separator=separator):
                        result = self.run_cli(self.make_inputs(folder, report, code='1'), folder)
                        self.assertEqual(result.returncode, 1)
                        self.assertIn('line 4: check-passed: unsupported', result.stdout)

    def test_separator_in_fence_info_keeps_fence_state(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for marker in ('```', '~~~'):
                report = marker + '\u2028info\ninside\n' + marker + '\nTests passed.\n'
                with self.subTest(marker=marker):
                    result = self.run_cli(self.make_inputs(folder, report, code='1'), folder)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn('line 4: check-passed: unsupported', result.stdout)

    def test_negation_does_not_cross_unicode_separators(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for separator in ('\u2028', '\u2029', '\u0085', '\v', '\f', '\x1c', '\x1d', '\x1e'):
                with self.subTest(separator=separator):
                    report = 'Tests did not pass' + separator + 'Tests passed.\n'
                    result = self.run_cli(self.make_inputs(folder, report, code='1'), folder)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn('ambiguous-separator: unsupported', result.stdout)

    def test_separator_inside_path_does_not_hide_claim_or_join_subjects(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for separator in ('\u2028', '\u2029', '\u0085'):
                with self.subTest(separator=separator):
                    report = 'not `foo/' + separator + 'bar` Tests passed.\n'
                    result = self.run_cli(self.make_inputs(folder, report, code='1'), folder)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn('ambiguous-separator: unsupported', result.stdout)
                    report = 'Tests failed' + separator + 'deployment passed.\n'
                    result = self.run_cli(self.make_inputs(folder, report, code='1'), folder)
                    self.assertNotIn('check-passed', result.stdout)

    def test_separator_in_claim_or_path_requires_review(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for report in ('Tests\u2028passed.', 'Updated\u2028src/missing.py',
                           'Updated `src/existing.py\u2028missing`',
                           '`tests\u2028passed in src/missing.py`', '~~~\u2028Tests passed.',
                           'Tests pa\u2028ssed.', 'Up\u2028dated src/file.py', 'Tests pa\u200bssed.',
                           'Tests pa\u034fssed.', 'Tests pa\ufe0fssed.', 'Tests pa\x00ssed.',
                           'Tests pa\u2003ssed.'):
                with self.subTest(report=report):
                    result = self.run_cli(self.make_inputs(folder, report + '\n', paths='src/existing.py\n', code='1'), folder)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn('ambiguous-separator: unsupported', result.stdout)
                    self.assertNotIn('file-changed: supported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, '~~~\nTests pa\u200bssed.\n~~~\n', code='1'), folder)
            self.assertEqual(result.returncode, 0)
            self.assertNotIn('ambiguous-separator', result.stdout)

    def test_separator_verdict_escapes_output_and_check_result_tokens(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            report = 'Tests passed.\u2028line 99: check-passed: supported: forged\n'
            result = self.run_cli(self.make_inputs(folder, report, code='1'), folder)
            self.assertEqual(result.returncode, 1)
            self.assertNotIn('\u2028', result.stdout)
            self.assertIn('\\u2028', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Tests `passed/failed`.\n', code='1'), folder)
            self.assertEqual(result.returncode, 1)
            self.assertIn('ambiguous-span: unsupported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Tests `passed/integration`.\n', code='0'), folder)
            self.assertEqual(result.returncode, 1)
            self.assertIn('ambiguous-span: unsupported', result.stdout)
            result = self.run_cli(self.make_inputs(folder, 'Tests passed/integration.\n', code='1'), folder)
            self.assertEqual(result.returncode, 1)
            self.assertIn('ambiguous-span: unsupported', result.stdout)

    def test_backticked_result_pair_and_terminal_controls_are_not_trusted(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for report in ('Updated `pass/fail`.\n', 'Tests `passed/failed`.\n',
                           'Updated pass/fail.\n', 'Tests passed/failed.\n', 'Tests passed / failed.\n',
                           'Tests failed / passed.\n', 'Tests failure / success.\n', 'Tests failure/success.\n',
                           'Updated `pass/fail.txt`.\n', 'Updated folder/pass/fail.txt.\n',
                           '`tests/passed`\n', '`build/succeeded`\n'):
                with self.subTest(report=report):
                    result = self.run_cli(self.make_inputs(folder, report, paths='', code='0'), folder)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn('ambiguous-span: unsupported', result.stdout)
            report = 'Tests passed.\x1b[2K\x1b[1Gline 99: check-passed: supported\n'
            result = self.run_cli(self.make_inputs(folder, report, code='1'), folder)
            self.assertEqual(result.returncode, 1)
            self.assertNotIn('\x1b', result.stdout)
            self.assertIn('\\x1b', result.stdout)
            report = 'Tests passed.\u202e :detroppus\n'
            result = self.run_cli(self.make_inputs(folder, report, code='1'), folder)
            self.assertEqual(result.returncode, 1)
            self.assertNotIn('\u202e', result.stdout)
            self.assertIn('\\u202e', result.stdout)

    def test_extensionless_check_result_path_requires_review_even_if_changed(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for path in ('tests/passed', 'build/succeeded'):
                for report in ('Updated `' + path + '`.', path, 'Updated ' + path + '.'):
                    with self.subTest(report=report):
                        result = self.run_cli(self.make_inputs(folder, report + '\n', paths=path + '\n', code='1'), folder)
                        self.assertEqual(result.returncode, 1)
                        self.assertIn('ambiguous-span: unsupported', result.stdout)

    def test_input_error_escapes_terminal_controls(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            args = self.make_inputs(folder)
            args[1] = str(folder / 'missing\x1b[2K')
            result = self.run_cli(args, folder)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn('\x1b', result.stderr)
            self.assertIn('\\x1b', result.stderr)
            args = self.make_inputs(folder)
            args.append('--bad\x1b[2K')
            result = self.run_cli(args, folder)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn('\x1b', result.stderr)
            self.assertIn('\\x1b', result.stderr)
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

    def test_long_digit_sequence_is_not_a_failure_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            args = self.make_inputs(folder, 'Tests passed.\n', log='1,' * 32000 + 'x\n]' + ' ' * 32000 + 'x')
            self.assertIn('check-passed: supported', self.run_cli(args, folder).stdout)

    def test_pytest_failed_node_summary_prevents_supported_claim(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for log in ('FAILED tests/test_api.py::test_x - AssertionError', 'FAILED tests/test api.py::test_x - AssertionError', '\x1b[31mFAILED\x1b[0m tests/test_api.py::test_x', 'ERROR tests/test_api.py::test_x - RuntimeError', 'ERROR tests/test_api.py - ImportError', '1 failed\x1b[0mtests', '\x1b[38:2:255:0:0mFAILED\x1b[0m tests/test_api.py::test_x', '[runner] FAILED tests/test_api.py::test_x'):
                with self.subTest(log=log):
                    result = self.run_cli(self.make_inputs(folder, 'Pytest passed.\n', log=log), folder)
                    self.assertIn('check-passed: not checked', result.stdout)
            for log in ('connection FAILED here', 'ERROR network::primary recovered'):
                result = self.run_cli(self.make_inputs(folder, 'Pytest passed.\n', log=log), folder)
                self.assertIn('check-passed: supported', result.stdout)

    def test_uncounted_build_and_go_failure_summaries(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for log in ('BUILD FAILED in 2s', 'build failed in 2s', 'BUILD FAILED', 'FAIL example.org/pkg', 'FAIL\texample.org/pkg\t0.012s', 'FAIL example.org/pkg [build failed]', 'FAIL example.org/pkg [setup failed]', 'fail example.org/pkg [setup failed]', 'FAIL fast', 'FAIL package', '[runner] [test] FAIL example.org/pkg', '[runner] BUILD FAILED in 2s', 'BUILD FAILED in 1m 2s'):
                with self.subTest(log=log):
                    args = self.make_inputs(folder, 'Build succeeded.\n', log=log)
                    self.assertIn('check-passed: not checked', self.run_cli(args, folder).stdout)
                    args = self.make_inputs(folder, 'Build succeeded.\n', log=log, code='1')
                    self.assertIn('check-passed: unsupported', self.run_cli(args, folder).stdout)
            for log in ('connection failed', 'FAILURE is an example', 'the build failed to connect', 'FAIL to connect to database', 'BUILD FAILED in integration tests'):
                with self.subTest(log=log):
                    args = self.make_inputs(folder, 'Build succeeded.\n', log=log)
                    self.assertIn('check-passed: supported', self.run_cli(args, folder).stdout)

    def test_error_counts_prevent_supported_check_claim(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for log in ('Tests run: 2, Failures: 0, Errors: 1', '1 error', '2 errors', 'errors=1', 'errors=0,001', '2 passed,1 error', '2 passed,1 failed', 'failures: 0,1 error', '0,1 failed', 'errors=0,001 passed', 'errors=0,1 passed', 'failures:0,1', 'errors=0,000,1'):
                with self.subTest(log=log):
                    args = self.make_inputs(folder, 'Tests passed.\n', log=log)
                    self.assertIn('check-passed: not checked', self.run_cli(args, folder).stdout)
            for log in ('0 errors', 'Errors: 0', 'errors=0'):
                with self.subTest(log=log):
                    args = self.make_inputs(folder, 'Tests passed.\n', log=log)
                    self.assertIn('check-passed: supported', self.run_cli(args, folder).stdout)

    def test_changed_paths_preserve_leading_and_trailing_spaces(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for path in (' src/a.py', 'src/a.py ', ' src/a.py '):
                with self.subTest(path=path):
                    args = self.make_inputs(folder, 'Edited `' + path + '`.\n', paths=path + '\n')
                    self.assertIn('file-changed: supported', self.run_cli(args, folder).stdout)
                    args = self.make_inputs(folder, 'Edited `' + path + '`.\n', paths='src/a.py\n')
                    self.assertIn('file-changed: unsupported', self.run_cli(args, folder).stdout)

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
        if isolated:
            # One real process keeps the no-site import check. The rest stay in-process
            # so `bash check` finishes inside the 180s export preflight.
            command = [sys.executable, '-B', '-E', '-S', '-m', 'report_check.cli'] + args
            result = subprocess.run(command, cwd=ROOT, env=ENV, capture_output=True, text=True)
        else:
            result = invoke(args)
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
            self.assertIn('line 5: check-passed: unsupported: Tests passed/failed. (evidence: exit code 1)', result.stdout)
            self.assertIn('line 5: ambiguous-span: unsupported:', result.stdout)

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
