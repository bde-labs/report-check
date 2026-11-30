import re
from bisect import bisect_left, bisect_right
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


def is_negated_in_clause(line: str, position: int) -> bool:
    # A sentence boundary cannot carry a negation into the next claim.
    boundary = 0
    for match in re.finditer(r'[.!?;](?=\s|$)|\b(?:but|then)\b', line[:position], re.I):
        boundary = match.end()
    previous_claim = None
    for previous_claim in PASS_RE.finditer(line, 0, position):
        pass
    if previous_claim:
        between = line[previous_claim.end():position]
        shared_verbs = re.fullmatch(r'[ \t]*[,;]?[ \t]*(?:and|or)[ \t]*', between, re.I)
        if not shared_verbs and re.search(r'[,;]|[.!?](?=\s|$)|\b(?:and|but)\b', between, re.I):
            boundary = max(boundary, previous_claim.end())
    return is_negated(line[boundary:position], position - boundary)


def check_negation_scopes(line: str, positions: list, reset_positions: set, qualifier_positions: set) -> dict:
    """Track subject and negation boundaries once for all check claims on a line."""
    result = {}
    if not positions:
        return result
    words = iter(WORD_RE.finditer(line))
    word = next(words, None)
    recent = deque(maxlen=3)
    subject_seen = False
    subject_leading_negated = False
    active_negated = False
    qualifier_negated = False
    qualifier_uncertain = False
    subject_end = 0
    claim_seen = False
    scanned_to = 0
    for position in sorted(set(positions)):
        while word is not None and word.end() <= position:
            if re.search(r'[.!?;](?=\s|$)|\b(?:but|then)\b', line[scanned_to:word.start()], re.I):
                recent.clear()
                subject_seen = False
                subject_leading_negated = False
                active_negated = False
                qualifier_negated = False
                qualifier_uncertain = False
                claim_seen = False
            value = word.group().lower().replace('’', "'")
            if (claim_seen and value not in ('and', 'or', 'nor') and not PASS_RE.fullmatch(value)
                    and not SUBJECT_RE.fullmatch(value)):
                recent.clear()
                subject_seen = False
                subject_leading_negated = False
                active_negated = False
                qualifier_negated = False
                qualifier_uncertain = False
                claim_seen = False
            if value in ('but', 'then', 'later'):
                recent.clear()
                subject_seen = False
                subject_leading_negated = False
                active_negated = False
                qualifier_negated = False
                qualifier_uncertain = False
                claim_seen = False
            if subject_seen and word.start() in qualifier_positions:
                qualifier_negated = True
            elif qualifier_negated and value not in ('not', 'no', 'never', 'yet', 'really', 'fully', 'successfully', 'already', 'now', 'still', 'very', 'quite', 'just', 'have', 'has', 'had', 'were', 'was', 'are', 'is', 'did', 'do', 'does', 'been', 'being') and not (claim_seen and value in ('and', 'or', 'nor')) and not PASS_RE.fullmatch(value):
                qualifier_negated = False
                qualifier_uncertain = True
                recent = deque((item for item in recent if item[1] not in qualifier_positions), maxlen=3)
            if SUBJECT_RE.fullmatch(value):
                if not subject_seen:
                    subject_leading_negated = any(item[0] in NEGATION_WORDS or item[0].endswith("n't") for item in recent)
                    active_negated = False
                else:
                    gap = line[subject_end:word.start()]
                    joined = bool(re.fullmatch(r'[ \t]*(?:and|or|,)[ \t]*', gap, re.I))
                    if claim_seen or re.search(r'[,;]|\b(?:and|or)\b', gap, re.I):
                        uncertain_join = (qualifier_uncertain or qualifier_negated or subject_leading_negated) and not claim_seen
                        keep_negation = subject_leading_negated and not claim_seen and joined
                        immediate_negation = bool(recent and (recent[-1][0] in NEGATION_WORDS or recent[-1][0].endswith("n't")))
                        recent.clear()
                        if keep_negation or immediate_negation:
                            recent.append(('not', -1))
                        subject_leading_negated = keep_negation or immediate_negation
                        active_negated = False
                        qualifier_negated = False
                        qualifier_uncertain = uncertain_join
                        claim_seen = False
                subject_seen = True
                subject_end = word.end()
            elif PASS_RE.fullmatch(value):
                claim_seen = True
            recent.append((value, word.start()))
            scanned_to = word.end()
            word = next(words, None)
        if re.search(r'[.!?;](?=\s|$)|\b(?:but|then)\b', line[scanned_to:position], re.I):
            recent.clear()
            subject_seen = False
            subject_leading_negated = False
            active_negated = False
            qualifier_negated = False
            qualifier_uncertain = False
            claim_seen = False
        if position in reset_positions and not claim_seen and (qualifier_negated or qualifier_uncertain):
            qualifier_uncertain = True
        if position in reset_positions and claim_seen:
            recent.clear()
            subject_seen = False
            subject_leading_negated = False
            active_negated = False
            qualifier_negated = False
            qualifier_uncertain = False
            claim_seen = False
        scanned_to = position
        negated = qualifier_negated or (active_negated if claim_seen else False) or any(value in NEGATION_WORDS or value.endswith("n't") for value, _ in recent)
        result[position] = (negated, qualifier_uncertain)
        if position not in reset_positions:
            active_negated = negated
    return result


def is_negated_completion(line: str, position: int) -> bool:
    # A completed check followed by "and" starts a separate completion claim.
    conjunction = None
    for match in re.finditer(r'\band\b', line[:position], re.I):
        conjunction = match
    if conjunction:
        last_pass = None
        for last_pass in PASS_RE.finditer(line, 0, conjunction.start()):
            pass
        if last_pass and not COMPLETION_RE.search(line, last_pass.end(), conjunction.start()):
            return is_negated_in_clause(line[conjunction.end():position], position - conjunction.end())
    return is_negated_in_clause(line, position)


def bare_path(token: str) -> tuple:
    path = token.lstrip('(').rstrip('.,;:!?)')
    # A paired wrapper may be formatting or literal filename characters.
    # Require a backtick-delimited path when the interpretations differ.
    ambiguous = bool(any(char in path for char in '*"\'[]()') or path.endswith('_') or re.search(r'(?:^|/)_[^/\s]*_(?:/|$)', path))
    return path, ambiguous


def ambiguous_bare_path(line: str, start: int, end: int) -> bool:
    span = line[start:end]
    return not span.startswith('`') and (bare_path(span)[1] or (start > 0 and line[start - 1] == '`')
            or (end < len(line) and line[end] == '`'))


def paths_in(line: str) -> list:
    paths = []
    for match in TOKEN_RE.finditer(line):
        token = match.group()
        if token.startswith('`') and token.endswith('`'):
            path = token[1:-1]
            valid = '/' in path or re.search(r'\.[a-zA-Z0-9]+$', path) is not None
        else:
            path, _ = bare_path(token)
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
        prose_chars = list(line)
        escaped_ticks = bool(re.search(r'(?<!\\)(?:\\\\)*\\`', line))
        code_spans = []
        exact_code_spans = {}
        opening = None
        mixed = False
        for run in re.finditer(r'`+', line):
            if opening is None:
                opening, mixed = run, False
            elif len(run.group()) == len(opening.group()):
                start, end = opening.start(), run.end()
                prose_chars[start:end] = ' ' * (end - start)
                if (len(opening.group()) >= 2 or mixed) and '/' in line[start:end]:
                    code_spans.append((start, end))
                    if not mixed and not escaped_ticks:
                        content = line[opening.end():run.start()]
                        if content.startswith(' ') and content.endswith(' ') and content.strip(' '):
                            content = content[1:-1]
                        exact_code_spans[(start, end)] = content[2:] if content.startswith('./') else content
                opening = None
            else:
                mixed = mixed or len(run.group()) >= 2
        if opening and (len(opening.group()) >= 2 or mixed) and '/' in line[opening.start():]:
            code_spans.append((opening.start(), len(line)))
        prose = ''.join(prose_chars)
        markup_spans = [match.span() for match in re.finditer(r'\*{1,3}[^*\r\n]+\*{1,3}|(?<!\w)_[^_\r\n]+_(?!\w)', prose)
                        if '/' in match.group()]
        markup_ends = [end for _, end in markup_spans]
        def in_markup(start: int, end: int) -> bool:
            index = bisect_right(markup_ends, start)
            return index < len(markup_spans) and markup_spans[index][0] < end
        special_spans = list(code_spans)
        for match in re.finditer(r'\[[^][\n]*\]\([^\s)]*\)?', line):
            if prose[match.start()] == '[' and '/' in match.group():
                special_spans.append(match.span())
        special_spans.sort()
        merged = []
        for start, end in special_spans:
            if merged and start < merged[-1][1]:
                merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
            else:
                merged.append((start, end))
        path_chars = list(line)
        for start, end in merged:
            path_chars[start:end] = ' ' * (end - start)
        paths = paths_in(''.join(path_chars))
        paths.extend((start, end, exact_code_spans.get((start, end), line[start:end])) for start, end in merged)
        paths.sort()
        special_set = set(merged)
        masked = list(line)
        negation_masked = list(line)
        for start, end, _ in paths:
            masked[start:end] = ' ' * (end - start)
            for index in range(start, end):
                if line[index].isalnum() or line[index] == '_':
                    negation_masked[index] = 'x'
        search_line = ''.join(masked)
        check_negation_chars = list(search_line)
        qualifier_positions = set()
        ambiguous_subject_ends = []
        subject_matches = list(SUBJECT_RE.finditer(search_line))
        subject_positions = [match.start() for match in subject_matches]
        subject_next_nonspace = []
        previous_link_subject_end = None
        for subject in subject_matches:
            cursor = subject.end()
            while cursor < len(search_line) and search_line[cursor] in (' ', '\t'):
                cursor += 1
            subject_next_nonspace.append(cursor)
        clause_boundaries = [match.end() for match in re.finditer(r'[,;.!?](?=\s|$)|\b(?:but|then)\b', search_line, re.I)]
        for start, end in merged:
            if (start, end) in exact_code_spans:
                continue
            span = line[start:end]
            for link in re.finditer(r'\[[^][\n]*\]\([^\s)]*\)?', span):
                label_start = start + link.start() + 1
                label_end = start + span.index(']', link.start(), link.end())
                label = line[label_start:label_end]
                if SUBJECT_RE.search(label) and any(
                    (value := word.group().lower().replace('’', "'")) in NEGATION_WORDS or value.endswith("n't")
                    for word in WORD_RE.finditer(label)
                ):
                    claims.append(Claim(number, 'ambiguous-span', preview, None, False))
                    ambiguous_subject_ends.append(label_end)
                check_negation_chars[label_start:label_end] = label
                for path_start, path_end, _ in paths_in(label):
                    check_negation_chars[label_start + path_start:label_start + path_end] = ' ' * (path_end - path_start)
                subject_index = bisect_left(subject_positions, label_start)
                boundary_index = bisect_left(clause_boundaries, label_start)
                subject_in_clause = False
                if previous_link_subject_end is not None and not line[previous_link_subject_end:start + link.start()].strip():
                    subject_in_clause = True
                if subject_index > 0 and (boundary_index == 0 or subject_positions[subject_index - 1] >= clause_boundaries[boundary_index - 1]):
                    subject_end = subject_matches[subject_index - 1].end()
                    if subject_next_nonspace[subject_index - 1] >= label_start:
                        subject_in_clause = True
                    elif label_start - subject_end <= 128:
                        gap = search_line[subject_end:label_start]
                        subject_in_clause = bool(re.fullmatch(r'[ \t]*(?:(?:have|has|had|were|was|are|is|did|do|does|been|being)[ \t]+)*', gap, re.I))
                    elif any((value := word.group().lower().replace('’', "'")) in NEGATION_WORDS or value.endswith("n't") for word in WORD_RE.finditer(label)):
                        subject_in_clause = True
                        claims.append(Claim(number, 'ambiguous-span', preview, None, False))
                for word in WORD_RE.finditer(label):
                    value = word.group().lower().replace('’', "'")
                    start_word, end_word = label_start + word.start(), label_start + word.end()
                    if ((value in NEGATION_WORDS or value.endswith("n't")) and subject_in_clause
                            and any(char != ' ' for char in check_negation_chars[start_word:end_word])):
                        qualifier_positions.add(start_word)
                    if ((value in NEGATION_WORDS or value.endswith("n't"))
                            and not subject_in_clause
                            and any(char != ' ' for char in check_negation_chars[start_word:end_word])):
                        check_negation_chars[start_word:end_word] = 'x' * len(word.group())
                if SUBJECT_RE.search(label):
                    previous_link_subject_end = start + link.end()
                else:
                    previous_link_subject_end = None
        check_negation_line = ''.join(check_negation_chars)
        negation_line = ''.join(negation_masked)
        edits = list(EDIT_RE.finditer(search_line))
        subjects_in_line = list(SUBJECT_RE.finditer(line))
        edits_in_line = list(EDIT_RE.finditer(line))
        found = []
        outside_words = iter(WORD_RE.finditer(negation_line))
        outside_word = next(outside_words, None)
        preceding_words = deque(maxlen=3)
        outside_scan = 0
        outside_boundary = 0
        embedded_edits = set()
        last_exact_start = max((start for start, end in merged if (start, end) in exact_code_spans), default=-1)
        for span_index, (start, end) in enumerate(merged):
            for delimiter in re.finditer(r'[.!?;](?=\s|$)|\b(?:but|then)\b', negation_line[outside_scan:start], re.I):
                outside_boundary = outside_scan + delimiter.end()
                preceding_words.clear()
            outside_scan = start
            while outside_word is not None and outside_word.end() <= start:
                if outside_word.start() >= outside_boundary:
                    preceding_words.append(outside_word.group().lower().replace('’', "'"))
                outside_word = next(outside_words, None)
            if (start, end) in exact_code_spans:
                while outside_word is not None and outside_word.end() <= end:
                    outside_word = next(outside_words, None)
                # A conjunction after a path may introduce a different action.
                following = merged[span_index + 1][0] if span_index + 1 < len(merged) else len(line)
                if last_exact_start > start or re.search(r',|\b(?:and|or)\b', line[end:following], re.I) or any(EDIT_RE.fullmatch(word) for word in preceding_words):
                    preceding_words.clear()
                continue
            span = line[start:end]
            visible_chars = list(span)
            for link in re.finditer(r'\[[^][\n]*\]\([^\s)]*\)?', span):
                destination = span.find('](', link.start(), link.end())
                if destination >= 0:
                    visible_chars[destination:link.end()] = ' ' * (link.end() - destination)
                    label_start = link.start() + 1
                    label = span[label_start:destination]
                    for path_start, path_end, _ in paths_in(label):
                        for position in range(label_start + path_start, label_start + path_end):
                            if visible_chars[position].isalnum() or visible_chars[position] == '_':
                                visible_chars[position] = 'x'
            visible = ''.join(visible_chars)
            if EDIT_RE.search(visible):
                embedded_edits.add((start, end))
            matches = list(EDIT_RE.finditer(visible)) + list(COMPLETION_RE.finditer(visible)) + list(EXIT_RE.finditer(visible))
            if SUBJECT_RE.search(visible):
                matches.extend(PASS_RE.finditer(visible))
            words = iter(WORD_RE.finditer(visible))
            word = next(words, None)
            local_words = deque(preceding_words, maxlen=3)
            scanned_to = 0
            boundary = 0
            for match in sorted(matches, key=lambda item: item.start()):
                for delimiter in re.finditer(r'[.!?;](?=\s|$)|\b(?:but|then)\b', visible[scanned_to:match.start()], re.I):
                    boundary = scanned_to + delimiter.end()
                    local_words.clear()
                scanned_to = match.start()
                while word is not None and word.end() <= match.start():
                    if word.start() >= boundary:
                        local_words.append(word.group().lower().replace('’', "'"))
                    word = next(words, None)
                negated = any(word in NEGATION_WORDS or word.endswith("n't") for word in local_words)
                found.append((start + match.start(), Claim(number, 'ambiguous-span', preview, None, negated)))
            preceding_words.clear()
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
        if markup_spans:
            normalized = negation_line.replace('_', ' ')
            known_edit_starts = {edit.start() for edit in edits}
            words = iter(WORD_RE.finditer(normalized))
            word = next(words, None)
            previous_words = deque(maxlen=3)
            scanned_to = 0
            boundary = 0
            for possible_edit in EDIT_RE.finditer(normalized):
                for delimiter in re.finditer(r'[.!?;](?=\s|$)|\b(?:but|then)\b', normalized[scanned_to:possible_edit.start()], re.I):
                    boundary = scanned_to + delimiter.end()
                    previous_words.clear()
                scanned_to = possible_edit.start()
                while word is not None and word.end() <= possible_edit.start():
                    if word.start() >= boundary:
                        previous_words.append(word.group().lower().replace('’', "'"))
                    word = next(words, None)
                if (possible_edit.start() not in known_edit_starts
                        and in_markup(possible_edit.start(), possible_edit.end())):
                    negated = any(word in NEGATION_WORDS or word.endswith("n't") for word in previous_words)
                    found.append((possible_edit.start(), Claim(number, 'ambiguous-span', preview, None, negated)))
        if edits and paths:
            # Each edit is disjoint from the masked path spans. The closest
            # edit is therefore immediately before or after a path.
            edit_starts = [edit.start() for edit in edits]
            path_starts = [start for start, _, _ in paths]
            barrier_starts = sorted(start for start, _ in embedded_edits)
            barrier_ends = sorted(end for _, end in embedded_edits)
            words = iter(WORD_RE.finditer(negation_line))
            word = next(words, None)
            previous_words = deque(maxlen=3)
            negated_edits = []
            edit_scanned_to = 0
            edit_boundary = 0
            for edit in edits:
                for delimiter in re.finditer(r'[.!?;](?=\s|$)|\b(?:but|then)\b', negation_line[edit_scanned_to:edit.start()], re.I):
                    edit_boundary = edit_scanned_to + delimiter.end()
                    previous_words.clear()
                edit_scanned_to = edit.start()
                while word is not None and word.end() <= edit.start():
                    if word.start() >= edit_boundary:
                        previous_words.append(word.group().lower().replace('’', "'"))
                    word = next(words, None)
                negated_edits.append(any(word in NEGATION_WORDS or word.endswith("n't") for word in previous_words))
            for start, end, path in paths:
                span = line[start:end]
                insertion = bisect_left(edit_starts, start)
                candidates = [index for index in (insertion - 1, insertion) if 0 <= index < len(edits)]
                nearest = min(candidates, key=lambda index: min(abs(start - edits[index].end()), abs(edits[index].start() - end)))
                if (start, end) in embedded_edits and edits[nearest].start() >= end:
                    edit = edits[nearest]
                    path_index = bisect_left(path_starts, edit.start())
                    nearby = [index for index in (path_index - 1, path_index) if 0 <= index < len(paths)]
                    nearest_path = min(nearby, key=lambda index: min(abs(paths[index][0] - edit.end()), abs(edit.start() - paths[index][1])))
                    if paths[nearest_path][:2] != (start, end):
                        continue
                edit = edits[nearest]
                if edit.start() >= end:
                    barrier = bisect_left(barrier_starts, end)
                    if barrier < len(barrier_starts) and barrier_starts[barrier] < edit.start():
                        continue
                elif edit.end() <= start:
                    barrier = bisect_right(barrier_ends, edit.end())
                    if barrier < len(barrier_ends) and barrier_ends[barrier] <= start:
                        continue
                ambiguous = escaped_ticks or ambiguous_bare_path(line, start, end) or (not span.startswith('`') and in_markup(start, end))
                ambiguous = (ambiguous or (start, end) in special_set) and (start, end) not in exact_code_spans
                kind = 'ambiguous-span' if ambiguous else 'file-changed'
                found.append((start, Claim(number, kind, preview, path, negated_edits[nearest])))
        path_check_subject = any(SUBJECT_RE.search(path) for _, _, path in paths)
        exit_matches = list(EXIT_RE.finditer(search_line))
        check_matches = list(exit_matches)
        if SUBJECT_RE.search(search_line) or path_check_subject:
            check_matches.extend(PASS_RE.finditer(search_line))
        check_negated = check_negation_scopes(check_negation_line, [match.start() for match in check_matches], {match.start() for match in exit_matches}, qualifier_positions)
        for match in check_matches:
            negated, uncertain = check_negated[match.start()]
            previous_ambiguous = bisect_right(ambiguous_subject_ends, match.start())
            previous_boundary = bisect_right(clause_boundaries, match.start())
            if previous_ambiguous and (not previous_boundary or ambiguous_subject_ends[previous_ambiguous - 1] >= clause_boundaries[previous_boundary - 1]):
                uncertain = True
            kind = 'ambiguous-span' if uncertain else 'check-passed'
            found.append((match.start(), Claim(number, kind, preview, None, False if uncertain else negated)))
        completion_matches = list(COMPLETION_RE.finditer(search_line))
        if len(completion_matches) > 100:
            found.append((completion_matches[0].start(), Claim(number, 'ambiguous-span', preview, None, False)))
            completion_matches = []
        for match in completion_matches:
            negated = is_negated_completion(check_negation_line, match.start())
            original_negated = is_negated_completion(negation_line, match.start())
            uncertain = negated and not original_negated
            found.append((match.start(), Claim(number, 'ambiguous-span' if uncertain else 'completion', preview, None, False if uncertain else negated)))
        claims.extend(claim for _, claim in sorted(found, key=lambda item: item[0]))
    return claims
