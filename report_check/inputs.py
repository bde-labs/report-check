from dataclasses import dataclass
from typing import Tuple


@dataclass(frozen=True)
class Evidence:
    changed_files: Tuple[str, ...]
    check_log: str
    exit_code: int


class InputError(Exception):
    pass


def read_file(path: str) -> str:
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as source:
            return source.read()
    except (OSError, ValueError) as error:
        raise InputError('cannot read input file: ' + path) from error


def read_inputs(report: str, changed_files: str, check_log: str, exit_code: str) -> Tuple[str, Evidence]:
    try:
        code = int(exit_code)
    except ValueError as error:
        raise InputError('exit code must be an integer') from error
    report_text = read_file(report)
    paths = tuple(line.strip() for line in read_file(changed_files).splitlines() if line.strip())
    return report_text, Evidence(paths, read_file(check_log), code)
