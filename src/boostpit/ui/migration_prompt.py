"""Dialog shown when the takeover of the old user data failed (ADR-044)."""

from __future__ import annotations

import sys
from enum import StrEnum

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication, QMessageBox

from boostpit.constants import APP_NAME, LEGACY_APP_DIR_NAME
from boostpit.migration import MigrationReport
from boostpit.platform.qt_args import qt_argv

_CONTEXT = "MigrationPrompt"


class MigrationChoice(StrEnum):
    """
    Class: MigrationChoice
    Description: The user's decision after a failed takeover.

    Attributes:
        QUIT: Leave; the next start tries again.
        START_FRESH: Start without the old data; never ask again.
    """

    QUIT = "quit"
    START_FRESH = "start_fresh"


def _tr(text: str) -> str:
    """
    Function: _tr
    Description: Translates a string in the dialog context.

    Args:
        text (str): English source text.

    Returns:
        str: The translated text.
    """
    return QCoreApplication.translate(_CONTEXT, text)


def ask_migration_failure(report: MigrationReport) -> MigrationChoice:
    """
    Function: ask_migration_failure
    Description: Shows the failure dialog with "Quit" (default and Escape) and
        "Start without old data". Reuses the running QApplication or creates one.

    Args:
        report (MigrationReport): The failed report (cause and next step).

    Returns:
        MigrationChoice: The user's decision; closing the dialog means QUIT.
    """
    existing = QApplication.instance()
    if not isinstance(existing, QApplication):
        QApplication(qt_argv(sys.argv))
    box = QMessageBox()
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle(APP_NAME)
    box.setText(
        _tr("%1 could not take over your data from %2.")
        .replace("%1", APP_NAME)
        .replace("%2", LEGACY_APP_DIR_NAME)
    )
    details = [part for part in (report.user_hint, report.error) if part]
    if report.user_hint:
        box.setInformativeText(
            report.user_hint
            + "\n\n"
            + _tr(
                "Your old data was not changed. If you start without it, %1 begins empty."
            ).replace("%1", APP_NAME)
        )
    if details:
        box.setDetailedText("\n".join(details))
    quit_button = box.addButton(_tr("Quit"), QMessageBox.ButtonRole.RejectRole)
    fresh_button = box.addButton(_tr("Start without old data"), QMessageBox.ButtonRole.AcceptRole)
    box.setDefaultButton(quit_button)
    box.setEscapeButton(quit_button)
    box.exec()
    return (
        MigrationChoice.START_FRESH if box.clickedButton() is fresh_button else MigrationChoice.QUIT
    )
