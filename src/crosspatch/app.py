"""Application entry point (temporary shim around the legacy v1.1.5 startup code)."""


def main() -> None:
    """
    Function: main
    Description: Starts the application. The Widgets UI (legacy startup routine) is the
        default; CROSSPATCH_UI=qml starts the QML shell instead. Replaced by the real
        startup sequence in T-018.

    Args:
        None

    Returns:
        None
    """
    import os

    if os.environ.get("CROSSPATCH_UI", "").strip().lower() == "qml":
        from crosspatch.ui.qml_app import run

        raise SystemExit(run())

    from crosspatch.legacy.main_legacy import main as legacy_main

    legacy_main()
