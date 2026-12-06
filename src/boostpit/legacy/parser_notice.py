"""Non-blocking "conflict detection unavailable" notice of the legacy UI (T-122)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Final
from urllib.parse import urlsplit

from PySide6.QtCore import QCoreApplication, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QLabel

from boostpit.constants import SOURCE_URL
from boostpit.core import pak_inspector

if TYPE_CHECKING:
    from PySide6.QtWidgets import QMainWindow

_LOG = logging.getLogger(__name__)

_CONTEXT: Final = "LegacyParserNotice"
HELP_URL: Final = SOURCE_URL
ALLOWED_HOSTS: Final[tuple[str, ...]] = ("github.com",)
PARSER_MISSING_MESSAGE: Final = (
    "Pak analysis unavailable: the pak parser was not found. "
    "Pak contents and content conflicts need it."
)


def _tr(text: str) -> str:
    """
    Function: _tr
    Description: Translates a string in the notice context.

    Args:
        text (str): English source text.

    Returns:
        str: The translated text.
    """
    return QCoreApplication.translate(_CONTEXT, text)


def is_allowed_url(url: str) -> bool:
    """
    Function: is_allowed_url
    Description: Tells whether a link may be opened: https and a project host.

    Args:
        url (str): The link to check.

    Returns:
        bool: True if scheme and host are allowed.
    """
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return False
    return parts.scheme == "https" and host in ALLOWED_HOSTS


def open_link(url: str) -> bool:
    """
    Function: open_link
    Description: Opens an allowed link with the system default handler (not $BROWSER).

    Args:
        url (str): The link to open.

    Returns:
        bool: True if the link was handed to the desktop.
    """
    if not is_allowed_url(url):
        _LOG.warning("Refusing to open a link that is not on the allowlist")
        return False
    return bool(QDesktopServices.openUrl(QUrl(url)))


def notice_html(app_name: str, url: str = HELP_URL) -> str:
    """
    Function: notice_html
    Description: Builds the translated rich-text hint. Only the pak analysis is affected;
        the folder-based conflict check keeps working.

    Args:
        app_name (str): Application name for the text.
        url (str): Link target. Defaults to HELP_URL.

    Returns:
        str: Rich text with a link.
    """
    text = _tr(
        "Pak analysis unavailable: the pak parser was not found, so pak contents and content "
        "conflicts cannot be shown. Release packages of %1 include it; when building from "
        "source, run packaging/build_parser.sh (needs the .NET SDK)."
    )
    link = _tr("Project page")
    return f'{text.replace("%1", app_name)} <a href="{url}">{link}</a>'


def install_parser_notice(window: QMainWindow, app_name: str) -> QLabel | None:
    """
    Function: install_parser_notice
    Description: Adds a permanent, non-blocking notice to the status bar when no parser exists.

    Args:
        window (QMainWindow): The main window.
        app_name (str): Application name for the text.

    Returns:
        QLabel | None: The notice label, or None if a parser is available.
    """
    if pak_inspector.find_parser() is None:
        label = QLabel(notice_html(app_name))
        label.setToolTip(PARSER_MISSING_MESSAGE)
        label.setOpenExternalLinks(False)
        label.linkActivated.connect(open_link)
        window.statusBar().addPermanentWidget(label)
        return label
    return None
