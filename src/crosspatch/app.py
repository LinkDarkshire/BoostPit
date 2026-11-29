"""Application entry point (temporary shim around the legacy v1.1.5 startup code)."""


def main() -> None:
    """
    Function: main
    Description: Starts the application by delegating to the legacy startup
        routine. Replaced by the real startup sequence in a later task.

    Args:
        None

    Returns:
        None
    """
    from crosspatch.legacy.main_legacy import main as legacy_main

    legacy_main()
