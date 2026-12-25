"""Syntax highlighting for a fenced code block (REND-04).

Claude Code colours code in an answer: keywords, strings, numbers and comments
each get a token, so a 30-line snippet reads as Python rather than as grey text.
This module is the lexer that does it, and it is deliberately small — a
terminal transcript is not an editor. What it recognises is the vocabulary that
actually appears in a code block: comments, strings, numbers, keywords and
builtins, plus a language word for each.

Why hand-written rather than a real grammar: a full lexer per language is a
dependency (Pygments) and a cache, and the value here is *legibility* — that a
comment is dimmer than the code it annotates and a string is visibly quoted —
not correctness. The rules are ordered so that a string containing a keyword
stays a string and a comment containing quotes stays a comment, which is the one
thing a naive keyword pass gets wrong.

The output is a list of ``(text, token)`` runs, so the caller keeps owning the
styling: this module never imports a theme, and a caller with no colour support
can simply concatenate the texts.
"""

from __future__ import annotations

import re
from collections.abc import Collection

from agt.plugins import registry
from agt.tui.parts import guarded, layered, lookup, report

#: The languages with a keyword list. A fence tagged with anything else is drawn
#: in the plain muted style it always was, which is the honest fallback: colouring
#: unknown code with keywords borrowed from another language would be a lie.
KEYWORDS = registry("tui.syntax.keywords", {
    "python": frozenset(
        ["and", "as", "assert", "async", "await", "break", "class", "continue", "def", "del", "elif", "else", "except", "finally", "for", "from", "global", "if", "import", "in", "is", "lambda", "nonlocal", "not", "or", "pass", "raise", "return", "try", "while", "with", "yield", "match", "case"]
    ),
    "javascript": frozenset(
        ["async", "await", "break", "case", "catch", "class", "const", "continue", "debugger", "default", "delete", "do", "else", "export", "extends", "finally", "for", "from", "function", "if", "import", "in", "instanceof", "let", "new", "of", "return", "static", "super", "switch", "this", "throw", "try", "typeof", "var", "void", "while", "with", "yield"]
    ),
    "typescript": frozenset(
        ["abstract", "as", "async", "await", "break", "case", "catch", "class", "const", "continue", "declare", "default", "delete", "do", "else", "enum", "export", "extends", "finally", "for", "from", "function", "if", "implements", "import", "in", "instanceof", "interface", "let", "namespace", "new", "of", "private", "protected", "public", "readonly", "return", "static", "super", "switch", "this", "throw", "try", "type", "typeof", "var", "void", "while", "yield"]
    ),
    "rust": frozenset(
        ["as", "async", "await", "break", "const", "continue", "crate", "dyn", "else", "enum", "extern", "false", "fn", "for", "if", "impl", "in", "let", "loop", "match", "mod", "move", "mut", "pub", "ref", "return", "self", "static", "struct", "super", "trait", "true", "type", "unsafe", "use", "where", "while"]
    ),
    "go": frozenset(
        ["break", "case", "chan", "const", "continue", "default", "defer", "else", "fallthrough", "for", "func", "go", "goto", "if", "import", "interface", "map", "package", "range", "return", "select", "struct", "switch", "type", "var"]
    ),
    "bash": frozenset(
        ["case", "do", "done", "elif", "else", "esac", "fi", "for", "function", "if", "in", "local", "return", "select", "then", "until", "while", "export"]
    ),
    "sql": frozenset(
        ["and", "as", "asc", "by", "case", "create", "delete", "desc", "distinct", "drop", "else", "end", "from", "group", "having", "in", "inner", "insert", "into", "is", "join", "left", "like", "limit", "not", "null", "on", "or", "order", "outer", "right", "select", "set", "table", "then", "union", "update", "values", "when", "where"]
    ),
    "json": frozenset({"true", "false", "null"}),
    "yaml": frozenset({"true", "false", "null", "yes", "no"}),
    "toml": frozenset({"true", "false"}),
    "ruby": frozenset(
        ["alias", "and", "begin", "break", "case", "class", "def", "defined", "do", "else", "elsif", "end", "ensure", "for", "if", "in", "module", "next", "nil", "not", "or", "redo", "rescue", "retry", "return", "self", "super", "then", "undef", "until", "unless", "while", "yield"]
    ),
    "java": frozenset(
        ["abstract", "assert", "break", "case", "catch", "class", "const", "continue", "default", "do", "else", "enum", "extends", "final", "finally", "for", "if", "implements", "import", "instanceof", "interface", "native", "new", "package", "private", "protected", "public", "return", "static", "strictfp", "super", "switch", "synchronized", "this", "throw", "throws", "transient", "try", "void", "volatile", "while"]
    ),
    "c": frozenset(
        ["auto", "break", "case", "char", "const", "continue", "default", "do", "double", "else", "enum", "extern", "float", "for", "goto", "if", "int", "long", "register", "return", "short", "signed", "sizeof", "static", "struct", "switch", "typedef", "union", "unsigned", "void", "volatile", "while"]
    ),
    "cpp": frozenset(
        ["auto", "bool", "break", "case", "catch", "char", "class", "const", "constexpr", "continue", "default", "delete", "do", "double", "else", "enum", "explicit", "extern", "false", "float", "for", "friend", "goto", "if", "inline", "int", "long", "namespace", "new", "nullptr", "operator", "private", "protected", "public", "return", "short", "signed", "sizeof", "static", "struct", "switch", "template", "this", "throw", "true", "try", "typedef", "typename", "union", "unsigned", "using", "virtual", "void", "volatile", "while"]
    ),
}, "Language → its keywords. Adding a language makes its fences colour.")

#: Fence tags that name the same lexer, so a snippet tagged ``py`` colours.
ALIASES = registry("tui.syntax.aliases", {
    "py": "python",
    "python3": "python",
    "js": "javascript",
    "jsx": "javascript",
    "node": "javascript",
    "ts": "typescript",
    "tsx": "typescript",
    "rs": "rust",
    "golang": "go",
    "sh": "bash",
    "shell": "bash",
    "zsh": "bash",
    "console": "bash",
    "postgres": "sql",
    "postgresql": "sql",
    "mysql": "sql",
    "yml": "yaml",
    "rb": "ruby",
    "c++": "cpp",
    "h": "c",
    "hpp": "cpp",
}, "Fence tag → language.")

#: Comments per language family. A ``#`` comment is Python's, ``//`` is the C
#: family's, and a language that uses both (none here) would need its own rule.
_HASH_LANGS = frozenset({"python", "bash", "yaml", "toml", "ruby"})
_SLASH_LANGS = frozenset({"javascript", "typescript", "rust", "go", "java", "c", "cpp", "json"})
_BLOCK_LANGS = frozenset({"javascript", "typescript", "rust", "go", "java", "c", "cpp", "sql"})

#: Where a comment starts, per language: the marker runs to the end of the line,
#: and ``/*`` to its ``*/``.
COMMENTS = registry(
    "tui.syntax.comments",
    {
        language: (
            *(("/*",) if language in _BLOCK_LANGS else ()),
            *(("#",) if language in _HASH_LANGS else ()),
            *(("//",) if language in _SLASH_LANGS else ()),
        )
        for language in sorted(_HASH_LANGS | _SLASH_LANGS | _BLOCK_LANGS)
    },
    "Language → its comment markers.",
)

#: What a token is, as far as the caller's theme is concerned.
TOKENS = ("comment", "string", "number", "keyword", "builtin", "plain")

_NUMBER = re.compile(r"\b(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?)\b")
_WORD = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
#: Names that look like calls in any of these languages, drawn with the accent so
#: a function is visible at a glance.
_BUILTINS = frozenset(
    ["print", "len", "range", "str", "int", "float", "bool", "list", "dict", "set", "tuple", "sorted", "sum", "min", "max", "enumerate", "zip", "open", "read", "write", "append", "extend", "get", "keys", "values", "items", "format", "map", "filter", "type", "isinstance", "super", "self", "cls", "console", "log", "require", "import", "json", "sys", "os", "echo", "cd", "printf", "exit", "return"]
)


#: Whole lexers, for a language five keyword rules cannot colour.
HIGHLIGHTERS = registry(
    "tui.syntax.highlighters", {}, "Language → fn(line, language) -> [(text, token)] that concatenates to line."
)


def language_of(tag: str) -> str:
    """``py`` → ``python``; an unknown tag → ``""`` (draw it plain)."""
    name = (tag or "").strip().lower()
    name = lookup(ALIASES, name, name, str)
    known = lookup(KEYWORDS, name, None, (frozenset, set, list, tuple)) is not None
    return name if known or layered(HIGHLIGHTERS, name) else ""


def highlight(line: str, language: str) -> list[tuple[str, str]]:
    """Split one line of *language* into ``(text, token)`` runs.

    ``token`` is one of :data:`TOKENS`; the caller maps it to a style. Runs
    concatenate back to *line* exactly, whitespace included, so a caller that
    ignores the tokens still draws the source unchanged.

    An unknown *language*, or a line with nothing interesting in it, returns a
    single ``plain`` run — never an empty list, which would silently delete the
    line.
    """
    lang = language_of(language)
    if not lang or not line:
        return [(line, "plain")]
    if layered(HIGHLIGHTERS, lang):
        runs = guarded(HIGHLIGHTERS, lang, _lex, "any", line, lang)
        try:
            # Colour must never change the code: runs that do not add up to the
            # line are not drawn.
            if "".join(text for text, _token in runs) == line:
                return list(runs)
            raise ValueError("the runs do not add up to the line")
        except (TypeError, ValueError) as exc:
            report(HIGHLIGHTERS, lang, exc)
    return _lex(line, lang)


def _lex(line: str, lang: str) -> list[tuple[str, str]]:
    """agt's own lexer for one line of a known language."""
    if lang == "json":
        return _json_line(line)
    markers = lookup(COMMENTS, lang, (), (tuple, list))
    keywords = lookup(KEYWORDS, lang, (), (frozenset, set, list, tuple))
    runs: list[tuple[str, str]] = []
    index = 0
    length = len(line)
    block_comment = False
    while index < length:
        rest = line[index:]
        # A block comment continues from a previous line of the same block; the
        # caller passes one line at a time, so `/* ... */` is matched on the line
        # it opens, which covers every snippet in a transcript.
        if "/*" in markers and (rest.startswith("/*") or block_comment):
            end = rest.find("*/", 2)
            if end == -1:
                runs.append((rest, "comment"))
                return runs
            runs.append((rest[: end + 2], "comment"))
            index += end + 2
            block_comment = False
            continue
        if any(marker != "/*" and rest.startswith(marker) for marker in markers):
            runs.append((rest, "comment"))
            return runs
        char = line[index]
        if char in "\"'`":
            quoted, after = _string(rest, char)
            runs.append((quoted, "string"))
            index += after
            continue
        match = _NUMBER.match(line, index)
        if match and (index == 0 or not _is_word_char(line[index - 1])):
            runs.append((match.group(), "number"))
            index = match.end()
            continue
        match = _WORD.match(line, index)
        if match:
            word = match.group()
            token = _word_token(word, keywords)
            runs.append((word, token))
            index = match.end()
            continue
        # Anything else — punctuation, whitespace — accumulates as plain text
        # one character at a time, and consecutive plain characters are merged
        # at the end so a row does not become a run per space.
        runs.append((char, "plain"))
        index += 1
    return _merge(runs)


def _json_line(line: str) -> list[tuple[str, str]]:
    """JSON's own shape: keys, strings, numbers and the three literals."""
    keywords = lookup(KEYWORDS, "json", (), (frozenset, set, list, tuple))
    runs: list[tuple[str, str]] = []
    index = 0
    while index < len(line):
        char = line[index]
        if char == '"':
            quoted, after = _string(line[index:], '"')
            # A quoted string followed by a colon is a key; ``true``/``false``/
            # ``null`` stay keywords, which is the whole vocabulary of JSON.
            tail = line[index + after :].lstrip()
            runs.append((quoted, "keyword" if tail.startswith(":") else "string"))
            index += after
            continue
        match = _NUMBER.match(line, index)
        if match:
            runs.append((match.group(), "number"))
            index = match.end()
            continue
        match = _WORD.match(line, index)
        if match:
            word = match.group()
            runs.append((word, "keyword" if word in keywords else "plain"))
            index = match.end()
            continue
        runs.append((char, "plain"))
        index += 1
    return _merge(runs)


def _word_token(word: str, keywords: Collection[str]) -> str:
    if word in keywords:
        return "keyword"
    if word in _BUILTINS:
        return "builtin"
    return "plain"


def _is_word_char(char: str) -> bool:
    return char.isalnum() or char == "_"


def _string(text: str, quote: str) -> tuple[str, int]:
    """The string literal starting at ``text[0]``, and how many characters it used.

    An unterminated quote takes the rest of the line, so a snippet whose last
    line is an open string still draws instead of swallowing the block.
    """
    index = 1
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == quote:
            return text[: index + 1], index + 1
        index += 1
    return text, len(text)


def _merge(runs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Join adjacent runs of the same token, so ``= `` is one run, not three."""
    merged: list[tuple[str, str]] = []
    for text, token in runs:
        if not text:
            continue
        if merged and merged[-1][1] == token:
            merged[-1] = (merged[-1][0] + text, token)
        else:
            merged.append((text, token))
    return merged


#: How a token is styled, named by the theme's own tokens rather than colours:
#: ``comment`` is dimmer than the code it annotates, a string is the success
#: colour (what Claude Code uses), a number the accent, a keyword bold text.
TOKEN_STYLES = registry("tui.syntax.tokens", {
    "comment": ("subtle", True),
    "string": ("success", False),
    "number": ("accent", False),
    "keyword": ("text", True),
    "builtin": ("accent", False),
    "plain": ("muted", False),
}, "Token → (palette token, bold).")
