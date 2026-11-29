from typing import List
from .judge import Verdict


def claim_line(result: Verdict) -> str:
    claim = result.claim
    line = 'line {}: {}: {}: {}'.format(claim.line, claim.kind, result.verdict, claim.text)
    if result.verdict == 'unsupported':
        line += ' (evidence: {})'.format(result.evidence)
    return line


def summary(results: List[Verdict]) -> str:
    counts = [sum(result.verdict == name for result in results) for name in ('supported', 'unsupported', 'not checked')]
    return '{} claims: {} supported, {} unsupported, {} not checked'.format(len(results), *counts)


def exit_code(results: List[Verdict]) -> int:
    return int(any(result.verdict == 'unsupported' for result in results))
