import re
from dataclasses import dataclass
from typing import Optional
from .inputs import Evidence
from .patterns import Claim

@dataclass(frozen=True)
class Verdict:
    claim: Claim
    verdict: str
    evidence: Optional[str] = None


def judge(claim: Claim, evidence: Evidence) -> Verdict:
    if claim.kind == 'ambiguous-separator':
        return Verdict(claim, 'unsupported', 'ambiguous invisible character requires review')
    if claim.kind == 'ambiguous-span':
        return Verdict(claim, 'unsupported', 'ambiguous claim requires review')
    if claim.negated:
        return Verdict(claim, 'not checked')
    if claim.kind == 'file-changed':
        path = claim.subject or ''
        if any(item == path or item.endswith('/' + path) for item in evidence.changed_files):
            return Verdict(claim, 'supported')
        return Verdict(claim, 'unsupported', 'not in changed-files list')
    if claim.kind == 'check-passed':
        failures = [line.strip() for line in (evidence.check_log.splitlines() + re.sub(r'\x1b\[[0-9;:]*m', '', evidence.check_log).splitlines())
                    if re.search(r'(?:^|\])\s*FAILED\s*\(', line, re.I)
                    or re.match(r'^\s*(?:\[[^]\r\n]*\][ \t]*)*(?:FAILED|ERROR)[ \t]+[^\r\n]*\.py::\S+', line, re.I)
                    or re.match(r'^\s*(?:\[[^]\r\n]*\][ \t]*)*(?:FAILED|ERROR)[ \t]+[^\r\n]+\.py[ \t]+-[ \t]+\S', line, re.I)
                    or re.fullmatch(r'\s*(?:\[[^]\r\n]*\][ \t]*)*(?:BUILD FAILED(?:[ \t]+in[ \t]+[0-9]+(?:\.[0-9]+)?(?:ms|s|m|h)(?:[ \t]+[0-9]+(?:\.[0-9]+)?(?:ms|s|m|h))*)?|FAIL(?:[ \t]+\S+(?:[ \t]+(?:[0-9]+(?:\.[0-9]+)?s|\[(?:build|setup) failed\]))?)?)[ \t]*', line, re.I)
                    or any(match.group(1).replace(',', '').strip('0')
                        for pattern in (r'(?:(?<![\w,])|(?<=[A-Za-z],))([0-9][0-9,]*)\s+(?:failed|errors?)\b', r'\b(?:failures?|errors?)\s*[:=]\s*([0-9][0-9,]*)\b')
                        for match in re.finditer(pattern, line, re.I))]
        if evidence.exit_code != 0:
            reason = 'exit code ' + str(evidence.exit_code)
            if failures:
                reason += '; ' + failures[-1]
            return Verdict(claim, 'unsupported', reason)
        return Verdict(claim, 'not checked' if failures else 'supported')
    if not evidence.changed_files:
        return Verdict(claim, 'unsupported', 'no files changed')
    if evidence.exit_code != 0:
        return Verdict(claim, 'unsupported', 'exit code ' + str(evidence.exit_code))
    return Verdict(claim, 'not checked')
