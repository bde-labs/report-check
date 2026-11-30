import re
from bisect import bisect_left
from collections import deque
import unicodedata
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
RESULT_PASS = r'(?:pass|passes|passed|passing|success|successful|succeed|succeeds|succeeded|succeeding)'
RESULT_FAIL = r'(?:fail|fails|failed|failing|failure)'
RESULT_PAIR_RE = re.compile(r'\b(?:' + RESULT_PASS + r'[ \t]*/[ \t]*' + RESULT_FAIL
                            + r'|' + RESULT_FAIL + r'[ \t]*/[ \t]*' + RESULT_PASS + r')\b', re.I)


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


CONTAINER_PREFIX = re.compile(r'[ \t]*(?:>[ \t]?|[-+*][ \t]+|[0-9]{1,9}[.)][ \t]+)')
HTML_START = re.compile(r'[ \t]*<(?:!--|/?[A-Za-z]|[!?])')
OUTER_QUOTE_PREFIX = re.compile(r'[ \t]*>[ \t]?')


def html_like_block_start(line: str) -> bool:
    position = 0
    while True:
        prefix = CONTAINER_PREFIX.match(line, position)
        if prefix is None:
            break
        position = prefix.end()
    return HTML_START.match(line, position) is not None


def nested_quote_content(line: str, outer_depth: int, indent: int, inner_depth: int):
    position = 0
    for _ in range(outer_depth):
        outer = OUTER_QUOTE_PREFIX.match(line, position)
        if outer is None:
            return None
        position = outer.end()
    remainder = line[position:]
    spaces = len(remainder) - len(remainder.lstrip(' '))
    if not indent <= spaces <= indent + 3:
        return None
    position = spaces
    for _ in range(inner_depth):
        if position >= len(remainder) or remainder[position] != '>':
            return None
        position += 1
        if position < len(remainder) and remainder[position] == ' ':
            position += 1
    return remainder[position:]


def find_claims(report_text: str) -> List[Claim]:
    claims = []  # type: List[Claim]
    fence = None  # type: Optional[tuple]
    nested_fence = None  # type: Optional[tuple]
    list_context = []  # type: list
    previous_line = ""
    # Markdown line endings are CR, LF, or CRLF; other Unicode separators
    # remain part of the line and cannot turn fence text into a close marker.
    for number, line in enumerate(re.split(r'\r\n|\r|\n', report_text), 1):
        prior_line = previous_line
        previous_line = line
        if nested_fence is not None:
            char, length, outer_depth, nested_indent, inner_depth = nested_fence
            nested_content = nested_quote_content(line, outer_depth, nested_indent, inner_depth)
            if nested_content is not None and not re.match(r'^ *\t', nested_content):
                close = FENCE_RE.match(nested_content)
                if close and close.group(1)[0] == char and len(close.group(1)) >= length and not nested_content[close.end():].strip(' \t'):
                    nested_fence = None
                continue
            if line.strip() and not re.match(r'^ {0,3}(?:[-+*]|[0-9]{1,9}[.)]) +', line):
                claims.append(Claim(number, 'ambiguous-span', line.strip()[:120], None, False))
            nested_fence = None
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
        list_marker = None
        if fence is None:
            base_indent = list_context[-1][1] if list_context else 0
            list_marker = re.match(r'^ {0,3}(?:[-+*]|[0-9]{1,9}[.)]) +', content[base_indent:])
            if list_marker:
                list_indent = base_indent + list_marker.end()
                marker_content = content[list_indent:]
                # A non-1 ordered marker cannot interrupt a paragraph. Keep
                # the uncertainty for later fences within the same list item.
                ordered = re.match(r'^ {0,3}([0-9]{1,9})([.)]) +', content[base_indent:])
                previous_quote = re.match(r'^(?:[ \t]*>[ \t]?)+', prior_line)
                previous_depth = previous_quote.group().count('>') if previous_quote else 0
                previous_content = prior_line[previous_quote.end():] if previous_quote else prior_line
                previous_content = previous_content.expandtabs(4)
                previous_ordered = re.match(r'^ {0,3}([0-9]{1,9})([.)]) +', previous_content[base_indent:])
                continuing = (previous_depth == depth and previous_ordered and ordered
                              and int(previous_ordered.group(1)) == 1
                              and previous_content[base_indent + previous_ordered.end():].strip()
                              and previous_ordered.group(2) == ordered.group(2))
                uncertain = bool(ordered and (int(ordered.group(1)) != 1 or not marker_content.strip())
                                 and previous_content.strip() and not continuing)
                list_context.append((depth, list_indent, uncertain))
            elif list_context:
                list_indent = list_context[-1][1]
                marker_content = content[list_indent:]
        elif fence[3]:
            marker_content = content[fence[3]:]
        preview = line.strip()[:120]
        unusual = (re.search(r'[\v\f\x1c-\x1e\x85\u2028\u2029]', line)
                   or any(char not in (' ', '\t') and unicodedata.category(char) in ('Cc', 'Cf', 'Mn', 'Mc', 'Me', 'Zs')
                          for char in line))
        if fence is None and unusual:
            claims.append(Claim(number, 'ambiguous-separator', preview, None, False))
        # HTML blocks can change whether later fence-looking lines are code.
        # This scanner does not parse HTML blocks, so require review.
        if fence is None and html_like_block_start(line):
            claims.append(Claim(number, 'ambiguous-span', preview, None, False))
        if (fence is None and list_marker is not None
                and (not quote or len(re.match(r'^[ \t]*', line).group().expandtabs(4)) < 4)
                and len(list_marker.group()) - len(list_marker.group().rstrip(' ')) <= 4):
            nested_quote = re.match(r'^(?:>[ ]?)+', marker_content)
            if nested_quote:
                inner_content = marker_content[nested_quote.end():]
                inner_marker = FENCE_RE.match(inner_content)
                if inner_marker and not (inner_marker.group(1)[0] == '`' and '`' in inner_content[inner_marker.end():]):
                    if (any(context[2] for context in list_context)
                            or '\t' in line
                            or (quote and re.search(r'> {5,}>', quote.group()))):
                        claims.append(Claim(number, 'ambiguous-span', preview, None, False))
                    run = inner_marker.group(1)
                    nested_fence = (run[0], len(run), depth, list_indent, nested_quote.group().count('>'))
                    continue
        marker = FENCE_RE.match(marker_content)
        if marker and fence is None and marker.group(1)[0] == '`' and '`' in marker_content[marker.end():]:
            marker = None
        if marker:
            run = marker.group(1)
            if fence is None and any(context[2] for context in list_context):
                claims.append(Claim(number, 'ambiguous-span', preview, None, False))
            if fence is None:
                fence = (run[0], len(run), depth, list_indent)
            elif (run[0] == fence[0] and len(run) >= fence[1]
                  and not marker_content[marker.end():].strip(' \t')):
                fence = None
            continue
        if fence is not None:
            continue
        if unusual:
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
        subjects_in_line = list(SUBJECT_RE.finditer(line))
        edits_in_line = list(EDIT_RE.finditer(line))
        found = []
        result = RESULT_PAIR_RE.search(line)
        if result and (SUBJECT_RE.search(line) or EDIT_RE.search(line)):
            found.append((result.start(), Claim(number, 'ambiguous-span', preview, result.group(), False)))
        # Multiword code may be a path or prose containing claims. Do not
        # silently discard claims hidden by path masking; require review.
        for start, end, path in paths:
            span = line[start:end]
            outside_subject = bool(subjects_in_line) and (subjects_in_line[0].start() < start or subjects_in_line[-1].end() > end)
            outside_edit = bool(edits_in_line) and (edits_in_line[0].start() < start or edits_in_line[-1].end() > end)
            inside_claim = any(char.isspace() for char in path) and (
                EDIT_RE.search(path) or COMPLETION_RE.search(path) or EXIT_RE.search(path)
                or (subjects_in_line and PASS_RE.search(path)))
            result_path = SUBJECT_RE.search(path) and PASS_RE.search(path) and (
                not outside_edit or not re.search(r'\.[a-zA-Z0-9]+$', path))
            if ((span.startswith('`') and inside_claim) or result_path
                    or (outside_subject and PASS_RE.search(path))):
                found.append((start, Claim(number, 'ambiguous-span', preview, path, False)))
        if edits and paths:
            # Each edit is disjoint from the masked path spans. The closest
            # edit is therefore immediately before or after a path.
            edit_starts = [edit.start() for edit in edits]
            words = iter(WORD_RE.finditer(negation_line))
            word = next(words, None)
            previous_words = deque(maxlen=3)
            negated_edits = []
            for edit in edits:
                while word is not None and word.end() <= edit.start():
                    previous_words.append(word.group().lower().replace('’', "'"))
                    word = next(words, None)
                negated_edits.append(any(word in NEGATION_WORDS or word.endswith("n't") for word in previous_words))
            for start, end, path in paths:
                insertion = bisect_left(edit_starts, start)
                candidates = [index for index in (insertion - 1, insertion) if 0 <= index < len(edits)]
                nearest = min(candidates, key=lambda index: min(abs(start - edits[index].end()), abs(edits[index].start() - end)))
                found.append((start, Claim(number, 'file-changed', preview, path, negated_edits[nearest])))
        path_check_subject = any(SUBJECT_RE.search(path) for _, _, path in paths)
        if SUBJECT_RE.search(search_line) or path_check_subject:
            for match in PASS_RE.finditer(search_line):
                found.append((match.start(), Claim(number, 'check-passed', preview, None, is_negated(search_line, match.start()))))
        for match in EXIT_RE.finditer(search_line):
            found.append((match.start(), Claim(number, 'check-passed', preview, None, is_negated(search_line, match.start()))))
        for match in COMPLETION_RE.finditer(search_line):
            found.append((match.start(), Claim(number, 'completion', preview, None, is_negated(search_line, match.start()))))
        claims.extend(claim for _, claim in sorted(found, key=lambda item: item[0]))
    return claims
