"""Helpers for recognising source code in extracted documents.

Code is recognised from typography (monospaced fonts, code paragraph styles),
never from content alone, so ordinary prose is not misclassified. The language
guess is a hint for syntax highlighting and filtering; ``None`` means unknown.
"""

from __future__ import annotations

import re

MONO_FONT = re.compile(
    r"mono|courier|consol|menlo|monaco|inconsolata|fira ?code|source ?code|lucida ?console|"
    r"andale|letter ?gothic|ocr ?a|ubuntu ?mono|roboto ?mono|jetbrains|hack\b|cousine|"
    r"liberation ?mono|dejavu ?sans ?mono|sfmono|cascadia|lmtt|cmtt|txtt",
    re.IGNORECASE,
)
CODE_STYLE = re.compile(r"code|source|preformatted|listing|console|terminal|program|verbatim|macro text",
                        re.IGNORECASE)
_CODE_CHARS = re.compile(r"[;{}()\[\]=<>]|^\s*(#|//|\$ |>>> )|"
                         r"^\s*(import \w|from [\w.]+ import |package [\w.]+|using [\w.]+|return\b|pass$|break$)")

_LANGUAGE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("python", re.compile(r"^\s*(def |class \w+(\(.*\))?:|import \w|from \w[\w.]* import |elif |print\()|self\.|>>> ",
                          re.MULTILINE)),
    ("sql", re.compile(r"\b(SELECT|INSERT INTO|UPDATE \w+ SET|CREATE TABLE|DELETE FROM|ALTER TABLE)\b")),
    ("java", re.compile(r"\b(public|private|protected) (static )?(final )?(class|void|int|String|interface)\b|"
                        r"System\.out\.println")),
    ("csharp", re.compile(r"\busing System\b|\bnamespace \w+|Console\.WriteLine|\bpublic async Task\b")),
    ("cpp", re.compile(r"#include\s*<|std::|\bcout\s*<<|template\s*<")),
    ("go", re.compile(r"^\s*(package \w+|func \w*\(|import \()", re.MULTILINE)),
    ("rust", re.compile(r"\bfn \w+\(|\blet mut\b|\bimpl\b.*\{|println!\(")),
    ("typescript", re.compile(r"\binterface \w+ \{|: (string|number|boolean)\b|\bexport (type|interface)\b")),
    ("javascript", re.compile(r"\b(const|let|var) \w+ =|\bfunction\s*\w*\(|=>|console\.log\(|require\(")),
    ("html", re.compile(r"<(html|div|span|body|head|script|p|a)\b[^>]*>", re.IGNORECASE)),
    ("css", re.compile(r"^\s*[.#]?[\w-]+\s*\{\s*$|^\s*[\w-]+:\s*[^;]+;\s*$", re.MULTILINE)),
    ("bash", re.compile(r"^\s*(\$ |sudo |apt(-get)? |brew |pip install|npm (install|run)|cd |export \w+=)",
                        re.MULTILINE)),
    ("json", re.compile(r"^\s*[\[{]\s*$|^\s*\"[\w-]+\"\s*:", re.MULTILINE)),
    ("yaml", re.compile(r"^\s*[\w-]+:\s+\S+\s*$|^\s*- \w+:", re.MULTILINE)),
]


def is_mono_font(font: str, flags: int = 0) -> bool:
    return bool(flags & 8) or bool(MONO_FONT.search(font or ""))


def looks_like_code_line(text: str) -> bool:
    return bool(_CODE_CHARS.search(text))


def guess_language(code: str) -> str | None:
    best, best_hits = None, 0
    for name, pattern in _LANGUAGE_PATTERNS:
        hits = len(pattern.findall(code))
        if hits > best_hits:
            best, best_hits = name, hits
    return best
