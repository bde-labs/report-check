# report-check

Verify file-edit, test-pass, and completion claims in a Markdown work report offline against changed-files lists, check logs, and exit codes.

[![Checks](https://github.com/bde-labs/report-check/actions/workflows/checks.yml/badge.svg)](https://github.com/bde-labs/report-check/actions/workflows/checks.yml) ![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue) ![Zero Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen) ![MIT License](https://img.shields.io/badge/license-MIT-green)

## Quickstart

Run directly with `uvx`, install with `pipx`, or run the module from a clone (Python 3.9+, standard library only):

```sh
# Run without installing
uvx --from git+https://github.com/bde-labs/report-check report-check \
  --report path/to/report.md \
  --changed-files path/to/changed-files.txt \
  --check-log path/to/check-log.txt \
  --exit-code 0

# Or install as a CLI command
pipx install git+https://github.com/bde-labs/report-check
report-check --report path/to/report.md --changed-files path/to/changed-files.txt --check-log path/to/check-log.txt --exit-code 0

# Or clone and run on bundled fixtures
git clone https://github.com/bde-labs/report-check.git && cd report-check
python3 -B -m report_check.cli \
  --report fixtures/faithful/report.md \
  --changed-files fixtures/faithful/changed-files.txt \
  --check-log fixtures/faithful/check-log.txt \
  --exit-code 0
bash check
```

Example output on `fixtures/faithful` (exits `0`):

```text
line 1: file-changed: supported: Edited `src/a.py` and `src/b.py`.
line 1: file-changed: supported: Edited `src/a.py` and `src/b.py`.
line 2: check-passed: supported: Tests passed.
line 3: completion: not checked: Done.
4 claims: 3 supported, 0 unsupported, 1 not checked
```

Example output on `fixtures/wrong-file` (exits `1`):

```text
line 1: file-changed: supported: Edited src/a.py
line 2: file-changed: unsupported: Edited src/b.py (evidence: not in changed-files list)
2 claims: 1 supported, 1 unsupported, 0 not checked
```

## CLI options and inputs

All four options (`--report`, `--changed-files`, `--check-log`, `--exit-code`) are required.

- `--report`: Markdown report file.
- `--changed-files`: one path per line; blank lines are ignored, whitespace in nonblank paths is preserved, and an empty list is valid.
- `--check-log`: plain text check output. An uncounted `FAIL` followed by one word is treated as a possible Go failure summary, even if it is incidental text. Ambiguous comma-grouped counts are treated as numbers, which may leave a claim not checked.
- `--exit-code`: any integer; `0` means passed, any other value failed.
- Inputs are decoded as UTF-8 with replacement. The tool reads inputs only and creates no files when run with `-B`.

## Patterns

Matching ignores case and fenced code blocks. HTML-like block starts outside fences require review because HTML blocks are not parsed. A fence in an empty first or non-1 ordered item following a nonblank line may require review because it may be paragraph text. An immediate continuation after a nonempty first item with the same marker delimiter may be accepted when its enclosing list context is unambiguous. File claims combine a path with an edit verb: edit, add, update, change, modify, create, write, fix, delete, remove, rename, move; base forms and -s, -es, -d, -ed, -ing forms, plus wrote and written, are recognized. Paths are backticked tokens containing `/` or ending in a dot and letters or digits, or bare tokens containing `/` without `://`.

Lines outside fenced code with unusual control characters, non-ASCII spaces, Unicode separators that are not Markdown line endings, format characters, or combining marks are reported as ambiguous and require review. Ordinary spaces and tabs are allowed.
Backticked paths may contain spaces. A backticked command can resemble a path. If the line also has an edit verb, the tool may report it as an unsupported file claim. Multiword code spans that resemble both a path and a claim are reported as unsupported `ambiguous-span` claims. Review these claims manually.
Bare paths containing Markdown or quote delimiters require review because those characters may be part of the filename. Use backticks to state the exact path. Common `passed/failed`-style result phrases are not treated as paths.
When paired with check or edit wording, these mixed-result phrases require review.

Check subjects are test, tests, check, checks, suite, build, CI, unittest, pytest. Pass words are pass, passes, passed, passing, green, succeed, succeeds, succeeded. A subject and pass word, or exits 0 or exit code 0, is a check claim. Completion words are done, fixed, implemented, complete, completed, finished, resolved. Negations are not, no, never, cannot, without, or a word ending in n't, within three words before the claim keyword.
A path containing a check subject can identify a check claim when a pass word also appears outside paths on the line.

## Results, exit codes, and limits

Each claim is supported, unsupported, or not checked. Unsupported lines include evidence. File claims are supported if the path matches a changed path exactly or as a suffix at a slash boundary. A check claim is unsupported on a nonzero exit; on zero it is supported unless the log contains a failure summary, when it is not checked. Completion is unsupported with no changed files or a nonzero exit; otherwise it is not checked. Negated claims are not checked. Completion is never supported.

- `0`: no unsupported claims
- `1`: at least one unsupported claim
- `2`: input or usage error

This tool is decision support, not a verdict. It cannot judge a technical explanation, causes, or requirement coverage; test counts are not compared. Only claims matching these patterns are found. Bare file names without a `/` or backticks are not seen. Renamed files show only the new name in `git diff --name-only`, so a claim about the old name is unsupported. The three-word negation window is crude. Bare tokens with a `/` that are not paths, such as `pass/fail`, `and/or`, or `11/20`, can be falsely unsupported on a line with an edit verb. Backticked tokens like `v1.2` count as paths. A line reporting both passes and failures is a pass claim and is unsupported when the exit code is nonzero.

Tests use the standard-library `tempfile` module for temporary files under the system temp directory, never inside the repository.

## Contributing

Bug reports, fixtures, and questions are welcome via [GitHub Issues](https://github.com/bde-labs/report-check/issues) and [GitHub Discussions](https://github.com/bde-labs/report-check/discussions). Run `bash check` before opening a pull request.
