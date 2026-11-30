import re
from dataclasses import dataclass
from typing import List, Optional

EDIT_VERBS = ('edit', 'add', 'update', 'change', 'modify', 'create', 'write', 'fix', 'delete', 'remove', 'rename', 'move')
EXTRA_EDIT_WORDS = ('wrote', 'written')
CHECK_SUBJECTS = ('test', 'tests', 'check', 'checks', 'suite', 'build', 'CI', 'unittest', 'pytest')
PASS_WORDS = ('pass', 'passes', 'passed', 'passing', 'green', 'succeed', 'succeeds', 'succeeded')
COMPLETION_WORDS = ('done', 'fixed', 'implemented', 'complete', 'completed', 'finished', 'resolved')
NEGATION_WORDS = ('not', 'no', 'never', 'cannot', 'without')

@dataclass(frozen=True)
class Claim:
    line: int
    kind: str
    text: str
    subject: Optional[str]
    negated: bool


def alternatives(words: tuple) -> str:
    return r'\b(?:' + '|'.join(re.escape(word) for word in sorted(words, key=len, reverse=True)) + r')\b'


# Include regular suffixes and ordinary spelling changes for inflected verbs.
def edit_forms() -> tuple:
    forms = set(EXTRA_EDIT_WORDS)
    for verb in EDIT_VERBS:
        forms.update(verb + suffix for suffix in ('', 's', 'es', 'd', 'ed', 'ing'))
        if verb.endswith('e'):
            forms.add(verb[:-1] + 'ing')
        if verb.endswith('y'):
            forms.update((verb[:-1] + 'ies', verb[:-1] + 'ied'))
        if verb in ('edit',):
            forms.update((verb + 'ted', verb + 'ting'))
    return tuple(forms)

EDIT_RE = re.compile(alternatives(edit_forms()), re.I)
SUBJECT_RE = re.compile(alternatives(CHECK_SUBJECTS), re.I)
PASS_RE = re.compile(alternatives(PASS_WORDS), re.I)
COMPLETION_RE = re.compile(alternatives(COMPLETION_WORDS), re.I)
EXIT_RE = re.compile(r'\b(?:exits\s+0|exit\s+code\s+0)\b', re.I)
WORD_RE = re.compile(r"\b[\w]+(?:['’]t)?\b", re.UNICODE)
TOKEN_RE = re.compile(r'`[^`\r\n]+`|[^\s`]+')
FENCE_RE = re.compile(r'^ {0,3}(`{3,}|~{3,})')


def is_negated(line: str, position: int) -> bool:
    words = [match.group().lower().replace('’', "'") for match in WORD_RE.finditer(line[:position])]
    return any(word in NEGATION_WORDS or word.endswith("n't") for word in words[-3:])


def paths_in(line: str) -> list:
    paths = []
    for match in TOKEN_RE.finditer(line):
        token = match.group()
        if token.startswith('`') and token.endswith('`'):
            path = token[1:-1]
            valid = '/' in path or re.search(r'\.[a-zA-Z0-9]+$', path) is not None
        else:
            path = token.lstrip('(').rstrip('.,;:!?)')
            valid = ('/' in path and '://' not in path
                     and not re.fullmatch(r'(?:pass|passes|passed|passing)/(?:fail|fails|failed|failing)', path, re.I))
        if valid:
            paths.append((match.start(), match.end(), path[2:] if path.startswith('./') else path))
    return paths


def find_claims(report_text: str) -> List[Claim]:
    claims = []  # type: List[Claim]
    fence = None  # type: Optional[tuple]
    list_context = []  # type: list
    for number, line in enumerate(report_text.splitlines(), 1):
        quote = re.match(r'^(?:[ \t]*>[ \t]?)+', line)
        depth = quote.group().count('>') if quote else 0
        content = line[quote.end():] if quote else line
        if fence is not None:
            if depth < fence[2]:
                fence = None
            elif depth > fence[2]:
                prefixes = list(re.finditer(r'[ \t]*>[ \t]?', line))
                boundary = prefixes[fence[2] - 1].end() if fence[2] else 0
                remainder = line[boundary:].expandtabs(4)
                indent = len(remainder) - len(remainder.lstrip())
                if fence[3] and indent < fence[3]:
                    fence = None
                else:
                    continue
            elif fence[3] and content.strip() and len(content.expandtabs(4)) - len(content.expandtabs(4).lstrip()) < fence[3]:
                fence = None
        content = content.expandtabs(4)
        indent = len(content) - len(content.lstrip(' '))
        while list_context and (depth != list_context[-1][0] or (content.strip() and indent < list_context[-1][1])):
            list_context.pop()
        marker_content = content
        list_indent = 0
        if fence is None:
            base_indent = list_context[-1][1] if list_context else 0
            list_marker = re.match(r'^ {0,3}(?:[-+*]|[0-9]{1,9}[.)]) +', content[base_indent:])
            if list_marker:
                list_indent = base_indent + list_marker.end()
                list_context.append((depth, list_indent))
                marker_content = content[list_indent:]
            elif list_context:
                list_indent = list_context[-1][1]
                marker_content = content[list_indent:]
        elif fence[3]:
            marker_content = content[fence[3]:]
        marker = FENCE_RE.match(marker_content)
        if marker:
            run = marker.group(1)
            if fence is None:
                fence = (run[0], len(run), depth, list_indent)
            elif (run[0] == fence[0] and len(run) >= fence[1]
                  and not marker_content[marker.end():].strip()):
                fence = None
            continue
        if fence is not None:
            continue
        paths = paths_in(line)
        masked = list(line)
        negation_masked = list(line)
        for start, end, _ in paths:
            masked[start:end] = ' ' * (end - start)
            for index in range(start, end):
                if line[index].isalnum() or line[index] == '_':
                    negation_masked[index] = 'x'
        search_line = ''.join(masked)
        negation_line = ''.join(negation_masked)
        edits = list(EDIT_RE.finditer(search_line))
        found = []
        # Multiword code may be a path or prose containing claims. Do not
        # silently discard claims hidden by path masking; require review.
        for start, end, path in paths:
            span = line[start:end]
            if (span.startswith('`') and any(char.isspace() for char in path)
                    and (EDIT_RE.search(path) or COMPLETION_RE.search(path) or EXIT_RE.search(path)
                         or (SUBJECT_RE.search(line) and PASS_RE.search(path)))):
                found.append((start, Claim(number, 'ambiguous-span', line.strip()[:120], path, False)))
        for start, end, path in paths:
            if edits:
                edit = min(edits, key=lambda item: min(abs(start - item.end()), abs(item.start() - end)))
                found.append((start, Claim(number, 'file-changed', line.strip()[:120], path, is_negated(negation_line, edit.start()))))
        path_check_subject = any(SUBJECT_RE.search(path) for _, _, path in paths)
        if SUBJECT_RE.search(search_line) or path_check_subject:
            for match in PASS_RE.finditer(search_line):
                found.append((match.start(), Claim(number, 'check-passed', line.strip()[:120], None, is_negated(search_line, match.start()))))
        for match in EXIT_RE.finditer(search_line):
            found.append((match.start(), Claim(number, 'check-passed', line.strip()[:120], None, is_negated(search_line, match.start()))))
        for match in COMPLETION_RE.finditer(search_line):
            found.append((match.start(), Claim(number, 'completion', line.strip()[:120], None, is_negated(search_line, match.start()))))
        claims.extend(claim for _, claim in sorted(found, key=lambda item: item[0]))
    return claims
