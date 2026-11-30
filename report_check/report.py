from typing import List
import unicodedata

from .judge import Verdict


def escape_controls(text: str) -> str:
    parts = []
    for char in text:
        value = ord(char)
        if value < 32 or 127 <= value <= 159:
            parts.append('\\x{:02x}'.format(value))
        elif value in (0x2028, 0x2029):
            parts.append('\\u{:04x}'.format(value))
        elif unicodedata.category(char) in ('Cf', 'Mn', 'Mc', 'Me') or (char != ' ' and unicodedata.category(char) == 'Zs'):
            parts.append(('\\u{:04x}' if value <= 0xffff else '\\U{:08x}').format(value))
        else:
            parts.append(char)
    return ''.join(parts)


def claim_line(result: Verdict) -> str:
    claim = result.claim
    line = 'line {}: {}: {}: {}'.format(claim.line, claim.kind, result.verdict, escape_controls(claim.text))
    if result.verdict == 'unsupported':
        line += ' (evidence: {})'.format(escape_controls(result.evidence or ''))
    return line


def summary(results: List[Verdict]) -> str:
    counts = [sum(result.verdict == name for result in results) for name in ('supported', 'unsupported', 'not checked')]
    return '{} claims: {} supported, {} unsupported, {} not checked'.format(len(results), *counts)


def exit_code(results: List[Verdict]) -> int:
    return int(any(result.verdict == 'unsupported' for result in results))
