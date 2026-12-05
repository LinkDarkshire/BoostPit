"""Whitelist-based HTML sanitizer for GameBanana descriptions.

See docs/ARCHITEKTUR.md section 5.9.5. The output contains only a small set of
harmless tags; all attributes except a validated https ``href`` are removed.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser

ALLOWED_TAGS = frozenset(
    {
        "p", "br", "b", "strong", "i", "em", "u", "s", "ul", "ol", "li",
        "h1", "h2", "h3", "h4", "blockquote", "code", "pre", "a", "span",
        "div", "hr", "table", "tr", "td", "th",
    }
)  # fmt: skip
_VOID_TAGS = frozenset({"br", "hr"})
# Tags whose content is dropped together with the tag itself.
_DROP_CONTENT = frozenset(
    {
        "script", "style", "iframe", "img", "object", "embed", "svg", "math",
        "template", "noscript", "textarea", "title", "head", "frameset",
        "frame", "applet", "audio", "video", "canvas", "select", "button",
        "form", "input", "link", "meta", "base",
    }
)  # fmt: skip
_VOID_DROP = frozenset({"img", "input", "link", "meta", "base", "embed", "frame"})
_MAX_DEPTH = 100
MAX_HREF_LENGTH = 2048
_HREF_STRIP = re.compile(r"[\x00-\x20\x7f]")
_HREF_BAD = re.compile(r"[\x00-\x20\x7f\\<>\"'`]")


def _safe_href(value: str | None) -> str | None:
    """
    Function: _safe_href
    Description: Validates a link target; only plain https URLs with a host,
        without credentials and without control characters are accepted.

    Args:
        value (str | None): Raw attribute value.

    Returns:
        str | None: The cleaned URL, or None if it is not acceptable.
    """
    if not value:
        return None
    href = value.strip()
    if len(href) > MAX_HREF_LENGTH or _HREF_BAD.search(href):
        return None
    if not href.lower().startswith("https://"):
        return None
    rest = href[8:]
    host = re.split(r"[/?#]", rest, maxsplit=1)[0]
    if not host or "@" in host:
        return None
    return href


class _Sanitizer(HTMLParser):
    """
    Class: _Sanitizer
    Description: HTMLParser subclass that re-emits only whitelisted tags,
        keeps the output well nested and escapes all text.

    Attributes:
        parts (list[str]): Output fragments collected so far.
    """

    def __init__(self) -> None:
        """
        Function: _Sanitizer.__init__
        Description: Creates an empty sanitizer.

        Args:
            None

        Returns:
            None
        """
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._stack: list[str] = []
        self._skip: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """
        Function: _Sanitizer.handle_starttag
        Description: Emits an allowed start tag without unsafe attributes or
            starts skipping the content of a dropped tag.

        Args:
            tag (str): Lower-case tag name.
            attrs (list[tuple[str, str | None]]): Parsed attributes.

        Returns:
            None
        """
        if self._skip:
            if tag in _DROP_CONTENT and tag not in _VOID_DROP:
                self._skip.append(tag)
            return
        if tag in _DROP_CONTENT:
            if tag not in _VOID_DROP:
                self._skip.append(tag)
            return
        if tag not in ALLOWED_TAGS:
            return
        if tag in _VOID_TAGS:
            self.parts.append(f"<{tag}>")
            return
        if len(self._stack) >= _MAX_DEPTH:
            return
        if tag == "a":
            href = next((_safe_href(v) for k, v in attrs if k == "href"), None)
            if href is None:
                return
            self.parts.append(f'<a href="{html.escape(href, quote=True)}">')
        else:
            self.parts.append(f"<{tag}>")
        self._stack.append(tag)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """
        Function: _Sanitizer.handle_startendtag
        Description: Handles a self-closing tag; non-void tags are treated as
            empty elements so that no skip state leaks.

        Args:
            tag (str): Lower-case tag name.
            attrs (list[tuple[str, str | None]]): Parsed attributes.

        Returns:
            None
        """
        if tag in _VOID_TAGS or tag in _VOID_DROP or tag not in ALLOWED_TAGS | _DROP_CONTENT:
            self.handle_starttag(tag, attrs)
            return
        if self._skip:
            return
        if tag in _DROP_CONTENT:
            return
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        """
        Function: _Sanitizer.handle_endtag
        Description: Closes an open allowed element (and any unclosed children)
            or ends a skipped region.

        Args:
            tag (str): Lower-case tag name.

        Returns:
            None
        """
        if self._skip:
            if tag in self._skip:
                while self._skip and self._skip.pop() != tag:
                    pass
            return
        if tag not in self._stack:
            return
        while self._stack:
            top = self._stack.pop()
            self.parts.append(f"</{top}>")
            if top == tag:
                break

    def handle_data(self, data: str) -> None:
        """
        Function: _Sanitizer.handle_data
        Description: Emits escaped text unless inside a dropped element.

        Args:
            data (str): Text content.

        Returns:
            None
        """
        if not self._skip:
            self.parts.append(html.escape(data, quote=False))

    def close_all(self) -> str:
        """
        Function: _Sanitizer.close_all
        Description: Closes all still-open elements and returns the result.

        Args:
            None

        Returns:
            str: The sanitized HTML.
        """
        while self._stack:
            self.parts.append(f"</{self._stack.pop()}>")
        return "".join(self.parts)


def sanitize_html(html_text: str) -> str:
    """
    Function: sanitize_html
    Description: Removes everything from untrusted description HTML except a
        whitelist of harmless tags. Scripts, styles, frames, images, event
        handler attributes and non-https links are dropped; text is escaped.

    Args:
        html_text (str): Untrusted HTML fragment.

    Returns:
        str: Sanitized, well-nested HTML fragment (empty for non-string input).
    """
    if not isinstance(html_text, str) or not html_text:
        return ""
    parser = _Sanitizer()
    parser.feed(html_text)
    parser.close()
    return parser.close_all()
