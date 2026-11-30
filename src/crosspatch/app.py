"""Application entry point (temporary shim around the legacy v1.1.5 startup code)."""

import logging


def _take_over_old_data() -> None:
    """
    Function: _take_over_old_data
    Description: Runs the one-time takeover of the old data before any other
        start-up step (ADR-044), prepares directories and logging, and asks the
        user what to do if the takeover failed.

    Args:
        None

    Returns:
        None

    Raises:
        SystemExit: With code 1 if the user chose to quit after a failure.
    """
    from crosspatch.logging_setup import setup_logging
    from crosspatch.migration import (
        MigrationStatus,
        log_migration_report,
        mark_skipped,
        migrate_user_data,
    )
    from crosspatch.paths import ensure_dirs, resolve_app_paths

    paths = resolve_app_paths()
    report = migrate_user_data(paths)
    ensure_dirs(paths)
    setup_logging(paths)
    log_migration_report(report)
    if report.status is MigrationStatus.FAILED:
        from crosspatch.ui.migration_prompt import MigrationChoice, ask_migration_failure

        if ask_migration_failure(report) is MigrationChoice.QUIT:
            logging.getLogger(__name__).info("Quit after failed data migration")
            raise SystemExit(1)
        mark_skipped(paths, report)


def main() -> None:
    """
    Function: main
    Description: Starts the application. The data takeover runs first; then the
        Widgets UI (legacy startup routine) is the default, and BOOSTPIT_UI=qml
        starts the QML shell instead. Replaced by the real startup sequence in T-018.

    Args:
        None

    Returns:
        None
    """
    import os

    _take_over_old_data()

    if os.environ.get("BOOSTPIT_UI", "").strip().lower() == "qml":
        from crosspatch.ui.qml_app import run

        raise SystemExit(run())

    from crosspatch.legacy.main_legacy import main as legacy_main

    legacy_main()
