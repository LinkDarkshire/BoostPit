"""Command line handed to Qt: only the program name (security, T-018)."""

from __future__ import annotations


def qt_argv(argv: list[str]) -> list[str]:
    """
    Function: qt_argv
    Description: Reduces a command line to the program name before it is given to
        QApplication. Qt evaluates its own options (-platform, -platformpluginpath,
        -plugin, -style, -qmljsdebugger, ...) from that list, and a crosspatch: URL with a
        quote can add extra arguments on Windows, which could load foreign code.

    Args:
        argv (list[str]): Full command line.

    Returns:
        list[str]: At most the first element; ["boostpit"] if argv is empty.
    """
    return argv[:1] if argv else ["boostpit"]
