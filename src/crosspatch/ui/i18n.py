"""Qt translation loading and the pseudo translator (NFA-21). Works for tr() and qsTr()."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QLocale, QTranslator

_LOG = logging.getLogger(__name__)
PSEUDO_ENV = "CROSSPATCH_PSEUDO_I18N"


def i18n_dir() -> Path:
    """
    Function: i18n_dir
    Description: Returns the directory holding crosspatch_<lang>.qm files.

    Args:
        None

    Returns:
        Path: ``<package>/i18n``.
    """
    return Path(__file__).resolve().parents[1] / "i18n"


class PseudoTranslator(QTranslator):
    """
    Class: PseudoTranslator
    Description: Prefixes every translatable string to expose untranslated or truncated text.

    Attributes:
        PREFIX (str): Marker prepended to each string.
    """

    PREFIX = "‹ps›"

    def isEmpty(self) -> bool:  # noqa: N802 - Qt override
        """
        Function: PseudoTranslator.isEmpty
        Description: Reports the translator as non-empty so Qt consults it.

        Args:
            None

        Returns:
            bool: Always False.
        """
        return False

    def translate(
        self,
        context: str,
        source_text: str,
        disambiguation: str | None = None,
        n: int = -1,
    ) -> str:
        """
        Function: PseudoTranslator.translate
        Description: Returns the source text with PREFIX in front.

        Args:
            context (str): Translation context.
            source_text (str): Original text.
            disambiguation (str | None): Disambiguation comment (unused).
            n (int): Plural count (unused).

        Returns:
            str: Prefixed text.
        """
        return self.PREFIX + source_text


def install_translator(app: QCoreApplication, locale: QLocale | None = None) -> QTranslator | None:
    """
    Function: install_translator
    Description: Installs the pseudo translator if CROSSPATCH_PSEUDO_I18N=1, otherwise the
        crosspatch_<lang>.qm file for the locale if it exists.

    Args:
        app (QCoreApplication): Application to install the translator on.
        locale (QLocale | None): Locale to use. Defaults to the system locale.

    Returns:
        QTranslator | None: The installed translator or None if nothing was installed.
    """
    if os.environ.get(PSEUDO_ENV) == "1":
        pseudo = PseudoTranslator(app)
        app.installTranslator(pseudo)
        return pseudo
    loc = locale or QLocale()
    lang = loc.name().split("_")[0]
    qm = i18n_dir() / f"crosspatch_{lang}.qm"
    if not qm.is_file():
        return None
    translator = QTranslator(app)
    if not translator.load(str(qm)):
        _LOG.warning("Could not load translation file: %s", qm)
        return None
    app.installTranslator(translator)
    return translator
