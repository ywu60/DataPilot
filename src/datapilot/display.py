"""Safe display of untrusted text in a terminal or a web page.

Text from questions, models, databases, files and error messages may contain line
breaks or control characters that could imitate a line of our own output. Only the
renderer may start a new line, so every such field passes through ``field`` once,
at the moment it is placed into a line. Stored values and JSON stay unchanged.
"""

from __future__ import annotations

import unicodedata

_NAMED = {"\\": "\\\\", "\n": "\\n", "\r": "\\r", "\t": "\\t"}
# Control, format (including text direction), surrogate, private-use and
# unassigned characters, and the line and paragraph separators.
_HIDDEN = frozenset(("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"))


def field(value: object, limit: int | None = None) -> str:
    """Return ``value`` as one printable line, optionally cut to ``limit`` characters.

    Hidden characters become visible escapes such as ``\\n``, ``\\x1b`` or
    ``\\u2028``, and a backslash becomes two, so the result is unambiguous. Other
    text, in any language, is unchanged. Do not apply this to its own output.
    """
    parts: list[str] = []
    length = 0
    for character in str(value):
        shown = _NAMED.get(character) or (
            _escape(ord(character)) if unicodedata.category(character) in _HIDDEN else character
        )
        length += len(shown)
        if limit is not None and length > limit:
            parts.append("…")
            break
        parts.append(shown)
    return "".join(parts)


def visible(value: object) -> str:
    """Return ``value`` for a web page, with hidden characters shown as escapes.

    Line breaks and tabs stay, because HTML layout gives them no power over our own
    text. The result still needs HTML escaping.
    """
    return "".join(
        _escape(ord(character))
        if character not in "\n\t" and unicodedata.category(character) in _HIDDEN
        else character
        for character in str(value)
    )


def _escape(code: int) -> str:
    if code <= 0xFF:
        return f"\\x{code:02x}"
    return f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}"


def block(text: str) -> list[str]:
    """Show genuine multiline text, such as SQL, with every line visibly marked."""
    return [f"  | {field(line)}".rstrip() for line in text.split("\n")]
