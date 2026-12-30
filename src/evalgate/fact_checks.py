"""Small deterministic typed fact matchers. Ambiguous claims fail closed."""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, InvalidOperation

from evalgate.models import IntegerFieldRule, RequiredConceptRule

_CITATION = re.compile(r"\[\d+(?:\s*[,;]\s*\d+)*\]")
_REQUIRED = r"\b(?:mandatory|required|compulsory|must(?:\s+be)?)\b"
_NEGATED = re.compile(
    r"\b(?:optional|disabled|waived|without|must\s+not|"
    r"not\s+(?:mandatory|required|compulsory|necessary|enabled|needed)|"
    r"(?:does|do)\s+not\s+require|no\s+(?:mandatory|required)|(?:isn|aren|wasn|weren)['’]t\s+(?:mandatory|required))\b"
)
_NUMBER = r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_END_NUMBER = r"(?!\w|[.,]\d|%)"
_ALTERNATIVE = r"(?:/|\bor\b|\band\b|\bto\b|[-–—])"
_SEPARATOR_ROW = re.compile(r":?-+:?")


def _literal_aliases(aliases: list[str]) -> str:
    parts = [
        r"[-\s]+".join(re.escape(word) for word in re.split(r"[-\s]+", alias.casefold().strip()))
        for alias in sorted(aliases, key=len, reverse=True)
    ]
    return rf"(?<!\w)(?:{'|'.join(parts)})(?!\w)"


def _required_concept(rule: RequiredConceptRule, answer: str) -> bool:
    alias = _literal_aliases(rule.aliases)
    # Bounded same-clause grammar, not an unrestricted semantic claim matcher.
    before = rf"{_REQUIRED}(?:(?!\b(?:is|are|was|were|supports?|supported|allows?|optional|not|with)\b).){{0,72}}?{alias}"
    after = rf"{alias}(?:\s+(?:options?|methods?|authentication))?\s*(?:(?:is|are|remains?)\s+)?{_REQUIRED}"
    matched = False
    for clause in re.split(r"[,;\n]|[.!?](?=\s|$)", answer):
        if not re.search(alias, clause):
            continue
        if _NEGATED.search(clause) or re.search(rf"\bno\s+{alias}", clause):
            return False
        if re.search(before, clause) or re.search(after, clause):
            matched = True
    return matched


def _numeric_value(text: str) -> Decimal | None:
    if not re.fullmatch(_NUMBER, text.strip()):
        return None
    try:
        return Decimal(text.strip().replace(",", ""))
    except InvalidOperation:
        return None


def _table_values(answer: str, alias: str) -> list[Decimal] | None:
    values: list[Decimal] = []
    column: int | None = None
    for line in answer.splitlines():
        line = line.strip()
        if not line.startswith("|") or not line.endswith("|"):
            column = None
            continue
        cells = [cell.strip() for cell in line[1:-1].split("|")]
        matching = [i for i, cell in enumerate(cells) if re.fullmatch(alias, cell)]
        if matching:
            if len(matching) != 1:
                return None
            column = matching[0]
            continue
        if column is None or all(_SEPARATOR_ROW.fullmatch(cell) for cell in cells):
            continue
        if column >= len(cells):
            return None
        value = _numeric_value(cells[column])
        if value is None:
            return None
        values.append(value)
    return values


def _integer_field(rule: IntegerFieldRule, answer: str) -> bool:
    alias = _literal_aliases(rule.aliases)
    # A value must belong to the named field or its labeled table column.
    forward = (
        rf"{alias}\s*(?:[:=]\s*|\b(?:is|are|of|equals?)\b\s+)?(?P<number>{_NUMBER}){_END_NUMBER}"
    )
    reverse = rf"(?<![\w.,+-])(?P<number>{_NUMBER})\s+{alias}"
    values = _table_values(answer, alias)
    if values is None:
        return False
    if re.search(rf"{alias}\s*(?:(?:is|are)\s+)?not\s+{_NUMBER}", answer):
        return False
    for pattern in (forward, reverse):
        for match in re.finditer(pattern, answer):
            before = answer[max(0, match.start() - 32) : match.start()]
            after = answer[match.end() : match.end() + 32]
            if re.search(rf"(?:\bnot|\d\s*{_ALTERNATIVE})\s*$", before) or re.match(
                rf"\s*(?:{_ALTERNATIVE}\s*{_NUMBER}|%|percent\b)", after
            ):
                return False
            value = _numeric_value(match.group("number"))
            if value is None:
                return False
            values.append(value)
    return bool(values) and all(value == Decimal(rule.value) for value in values)


def matches_typed_fact(rule: RequiredConceptRule | IntegerFieldRule, answer: str) -> bool:
    # Normalize Unicode presentation and strip citation markers, not evidence.
    answer = _CITATION.sub("", unicodedata.normalize("NFKC", answer)).casefold()
    if isinstance(rule, RequiredConceptRule):
        return _required_concept(rule, answer)
    return _integer_field(rule, answer)
