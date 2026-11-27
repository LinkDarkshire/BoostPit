"""Parser for Valve KeyValues text (libraryfolders.vdf, appmanifest_*.acf), see ADR-006."""

from __future__ import annotations

from typing import Any

from crosspatch.errors import VdfParseError

_ESCAPES = {"\\": "\\", '"': '"', "n": "\n", "t": "\t"}
_STR = "str"
_OPEN = "{"
_CLOSE = "}"
_Token = tuple[str, str, int]
_MAX_DEPTH = 64


def _tokenize(text: str) -> list[_Token]:
    """
    Function: _tokenize
    Description: Splits KeyValues text into string and brace tokens. Comments and
        platform conditions such as [$WIN32] are dropped.

    Args:
        text (str): The raw KeyValues text.

    Returns:
        list[tuple[str, str, int]]: Tokens as (kind, value, line number).

    Raises:
        VdfParseError: If a quoted string is not terminated.
    """
    tokens: list[_Token] = []
    i, n, line = 0, len(text), 1
    while i < n:
        ch = text[i]
        if ch == "\n":
            line += 1
            i += 1
        elif ch.isspace():
            i += 1
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
        elif ch in "{}":
            tokens.append((ch, ch, line))
            i += 1
        elif ch == '"':
            start_line = line
            i += 1
            buf: list[str] = []
            while True:
                if i >= n:
                    raise VdfParseError(f"Unterminated string starting in line {start_line}")
                c = text[i]
                if c == '"':
                    i += 1
                    break
                if c == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    if nxt in _ESCAPES:
                        buf.append(_ESCAPES[nxt])
                    else:
                        buf.append(c + nxt)
                    if nxt == "\n":
                        line += 1
                    i += 2
                    continue
                if c == "\n":
                    line += 1
                buf.append(c)
                i += 1
            tokens.append((_STR, "".join(buf), start_line))
        else:
            start = i
            while i < n and not text[i].isspace() and text[i] not in '{}"':
                i += 1
            word = text[start:i]
            if not (word.startswith("[") and word.endswith("]")):
                tokens.append((_STR, word, line))
    return tokens


def _parse_block(
    tokens: list[_Token], pos: int, nested: bool, last_line: int, depth: int = 0
) -> tuple[dict[str, Any], int]:
    """
    Function: _parse_block
    Description: Parses key/value pairs until the closing brace (nested) or the
        end of the token list (top level). Duplicate keys: the last one wins.

    Args:
        tokens (list[tuple[str, str, int]]): Token list from _tokenize.
        pos (int): Index of the first token of the block.
        nested (bool): True if the block is enclosed in braces.
        last_line (int): Line number used for errors at the end of input.
        depth (int): Current nesting depth (0 for the top level).

    Returns:
        tuple[dict[str, Any], int]: The parsed block and the index after it.

    Raises:
        VdfParseError: On unbalanced braces, a key without a value or nesting
            deeper than the maximum depth.
    """
    result: dict[str, Any] = {}
    while pos < len(tokens):
        kind, key, line = tokens[pos]
        if kind == _CLOSE:
            if not nested:
                raise VdfParseError(f"Unexpected '}}' in line {line}")
            return result, pos + 1
        if kind == _OPEN:
            raise VdfParseError(f"Unexpected '{{' in line {line}")
        pos += 1
        if pos >= len(tokens):
            raise VdfParseError(f"Key '{key}' in line {line} has no value")
        vkind, value, vline = tokens[pos]
        if vkind == _OPEN:
            if depth + 1 > _MAX_DEPTH:
                raise VdfParseError(f"Nesting deeper than {_MAX_DEPTH} levels in line {vline}")
            result[key], pos = _parse_block(tokens, pos + 1, True, last_line, depth + 1)
        elif vkind == _CLOSE:
            raise VdfParseError(f"Key '{key}' in line {line} has no value (line {vline})")
        else:
            result[key] = value
            pos += 1
    if nested:
        raise VdfParseError(f"Missing '}}' before end of input (line {last_line})")
    return result, pos


def parse_vdf(text: str) -> dict[str, Any]:
    r"""
    Function: parse_vdf
    Description: Parses Valve KeyValues text into nested dictionaries. Supports
        quoted and unquoted tokens, the escapes \\ \" \n \t, // comments and
        skips [$PLATFORM] conditions (the entry itself is kept). For duplicate
        keys the last one wins, regardless of any platform condition. Keys keep
        their case. Nesting is limited to 64 levels.

    Args:
        text (str): The KeyValues text.

    Returns:
        dict[str, Any]: Mapping of keys to strings or nested dictionaries.

    Raises:
        VdfParseError: On unbalanced braces, unterminated strings, a key
            without value or excessive nesting; the message contains the line number.
    """
    text = text.lstrip("\ufeff")
    tokens = _tokenize(text)
    result, _ = _parse_block(tokens, 0, False, text.count("\n") + 1)
    return result
