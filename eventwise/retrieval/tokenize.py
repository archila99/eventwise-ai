"""Keyword tokenisation for BM25.

Keeps identifiers and numbers searchable:
- ``CW-AGR-2026-003`` -> the whole identifier, its contiguous sub-identifiers
  (``agr-2026-003``, ...) and its parts, so a partial ID still matches;
- ``£176,400`` / ``176,400.00`` -> ``176400``; ``16.8%`` -> ``16.8``.

Programming terms are kept as well:
- language names with symbols or a single letter: ``C++``, ``C#``, ``F#``, ``C``, ``R``;
- identifiers with underscores (``snake_case_name``, ``__init__``) keep the whole
  identifier and its parts; in code, camelCase/PascalCase names (``getUserById``) add their parts;
- control-flow keywords (``for``, ``while``, ``if``, ``not``, ``do``, ``this``) are not stopwords.

Words are lower-cased, accent-folded and lightly singularised. The same
function is used for documents and queries.
"""

from __future__ import annotations

import re
import unicodedata

_TOKEN = re.compile(
    r"[A-Za-z]\+\+|[A-Za-z]#(?![\w#])"            # C++, C#, F#
    r"|\d{1,3}(?:,\d{3})+(?:\.\d+)?"             # 1,234 or 1,234.56
    r"|_{0,2}[^\W_]+(?:[-/.'\u2019_][^\W_]+)*_{0,2}"  # words, decimals, compound and snake_case identifiers
)
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_COMPOUND_SPLIT = re.compile(r"[-/._]")
_CAMEL_PART = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
_CAMEL = re.compile(r"[a-z][A-Z]|[A-Z]{2}[a-z]")
MAX_COMPOUND_PARTS = 6
KEEP_SINGLE_UPPER = frozenset("BCDEFGHJKLMNOPQRSTUVWXYZ")  # "A" and "I" are ordinary words

_PROGRAMMING_KEYWORDS = frozenset({"for", "while", "if", "not", "do", "this"})
STOPWORDS = frozenset("""
a about above after again against all also am an and any are as at be because been before being below between
both but by can could did do does doing down during each few for from further had has have having he her here hers
herself him himself his how i if in into is it its itself just me more most my myself no nor not now of off on once
only or other our ours ourselves out over own same she should so some such than that the their theirs them
themselves then there these they this those through to too under until up very was we were what when where which
while who whom why will with would you your yours yourself yourselves
""".split()) - _PROGRAMMING_KEYWORDS


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c))


def _canonical_number(token: str) -> str:
    token = token.replace(",", "")
    if "." in token:
        token = token.rstrip("0").rstrip(".")
    if token.isdigit():
        return token.lstrip("0") or "0"
    return token


def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def _word(token: str) -> str | None:
    if token in STOPWORDS or (len(token) == 1 and token.isalpha()):
        return None
    return _stem(token) if token.isalpha() else token


def _camel_parts(original: str) -> list[str]:
    """Parts of real identifiers only: ``LLMs``, ``PhD``, ``arXiv`` and ``LinkedIn`` are not split."""
    if not _CAMEL.search(original):
        return []
    parts = [p.lower() for p in _CAMEL_PART.findall(original) if len(p) >= 3]
    return parts if len(parts) >= 2 else []


def tokenize(text: str, camel_parts: bool = False) -> list[str]:
    """``camel_parts`` is for code: in prose, names like ``GitHub`` or ``SynthLLM`` should stay whole."""
    tokens: list[str] = []
    for match in _TOKEN.finditer(_fold(text)):
        original = match.group(0)
        token = original.lower()
        if token.endswith(("++", "#")):
            tokens.append(token)
            continue
        if "'" in token or "\u2019" in token:  # possessives and contractions: keep the stem
            cut = re.split(r"['\u2019]", token)[0]
            original, token = original[:len(cut)], cut
        if len(original) == 1 and original in KEEP_SINGLE_UPPER:
            tokens.append(token)
            continue
        if _NUMBER.fullmatch(token.replace(",", "")):
            tokens.append(_canonical_number(token))
            continue
        core = token.strip("_")
        parts = [p for p in _COMPOUND_SPLIT.split(core) if p]
        if core != token:  # __init__, _private
            tokens.append(token)
        if len(parts) == 1:
            word = _word(core)
            if word:
                tokens.append(word)
            for part in _camel_parts(original) if camel_parts else ():
                word = _word(part)
                if word and word != core:
                    tokens.append(word)
            continue
        tokens.append(core)
        seps = _COMPOUND_SPLIT.findall(core)
        if len(parts) <= MAX_COMPOUND_PARTS:
            for size in range(2, len(parts)):
                for start in range(len(parts) - size + 1):
                    piece = parts[start]
                    for i in range(start + 1, start + size):
                        piece += seps[i - 1] + parts[i]
                    tokens.append(piece)
        for part in parts:
            word = _word(part)
            if word:
                tokens.append(_canonical_number(word) if word.isdigit() else word)
    return tokens
