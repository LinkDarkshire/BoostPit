"""Session secret storage in the system keyring with an in-memory fallback.

See docs/ARCHITEKTUR.md section 5.13.3 and ADR-022. The keyring backend is set
explicitly (Secret Service on Linux, Windows Credential Manager on Windows).
``keyring.get_keyring()`` is never used for selection, so plaintext, file or
chainer backends can never be picked up. The secret content is never logged
and never placed in exception messages.
"""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Sequence
from enum import StrEnum
from typing import Any

import keyring.errors

from crosspatch.constants import KEYRING_ACCOUNT, KEYRING_SERVICE

logger = logging.getLogger(__name__)

KEYRING_ENV_VAR = "BOOSTPIT_KEYRING"
KEYRING_ENV_DISABLED = "none"


class SecretBackend(StrEnum):
    """
    Class: SecretBackend
    Description: Identifies where the secret is currently held.

    Attributes:
        KEYRING: The secret lives in the system keyring.
        MEMORY: The secret lives only in process memory.
    """

    KEYRING = "keyring"
    MEMORY = "memory"


def _create_default_backend() -> Any | None:
    """
    Function: _create_default_backend
    Description: Instantiates the platform keyring backend explicitly and checks
        that it is usable, without reading or writing any secret.

    Args:
        None

    Returns:
        Any | None: A keyring backend instance, or None if the platform has no
            supported backend or the backend is not available.
    """
    try:
        if sys.platform.startswith("linux"):
            from keyring.backends import SecretService

            backend: Any = SecretService.Keyring()  # type: ignore[no-untyped-call]
        elif sys.platform == "win32":
            from keyring.backends import Windows

            backend = Windows.WinVaultKeyring()
        else:
            return None
        # Accessing priority raises if the backend cannot be used (no D-Bus etc.).
        float(backend.priority)
    except Exception as exc:  # noqa: BLE001 - any backend problem means fallback
        logger.warning("System keyring unavailable (%s); using memory only", type(exc).__name__)
        return None
    return backend


class SecretStore:
    """
    Class: SecretStore
    Description: Stores one secret string (the serialized session) in the system
        keyring, or in process memory when no keyring can be used.

    Attributes:
        _service (str): Keyring service name.
        _account (str): Keyring account name.
        _origin (Any | None): Selected keyring backend; kept even after a failed
            save so a stale entry can still be removed. None if disabled/unavailable.
        _legacy_services (tuple[str, ...]): Former service names whose entries are taken over.
        _legacy_cleaned (bool): True once old entries were removed in this process.
        _keyring (Any | None): Active keyring backend, or None for memory only.
        _memory (str | None): Secret held in process memory when not in the keyring.
    """

    def __init__(
        self,
        service: str = KEYRING_SERVICE,
        account: str = KEYRING_ACCOUNT,
        *,
        backend: Any | None = None,
        legacy_services: Sequence[str] = (),
    ) -> None:
        """
        Function: SecretStore.__init__
        Description: Selects the backend. An injected backend (tests) is used as
            given; otherwise the platform backend is created explicitly.
            BOOSTPIT_KEYRING=none forces memory-only operation.

        Args:
            service (str): Keyring service name. Defaults to KEYRING_SERVICE.
            account (str): Keyring account name. Defaults to KEYRING_ACCOUNT.
            backend (Any | None): Keyring backend to use instead of the platform
                default. Defaults to None.
            legacy_services (Sequence[str]): Former service names; an entry found
                there is moved to the current service on load(), and delete()
                removes them too. Defaults to ().

        Returns:
            None
        """
        self._legacy_services = tuple(legacy_services)
        self._legacy_cleaned = False
        self._service = service
        self._account = account
        self._memory: str | None = None
        if os.environ.get(KEYRING_ENV_VAR, "").strip().lower() == KEYRING_ENV_DISABLED:
            logger.info("System keyring disabled via %s", KEYRING_ENV_VAR)
            self._origin: Any | None = None
        elif backend is not None:
            self._origin = backend
        else:
            self._origin = _create_default_backend()
        self._keyring: Any | None = self._origin

    @property
    def backend(self) -> SecretBackend:
        """
        Function: SecretStore.backend
        Description: Reports where the secret is currently kept.

        Args:
            None

        Returns:
            SecretBackend: KEYRING if a keyring is active, otherwise MEMORY.
        """
        return SecretBackend.KEYRING if self._keyring is not None else SecretBackend.MEMORY

    def save(self, payload: str) -> SecretBackend:
        """
        Function: SecretStore.save
        Description: Stores the secret in the keyring; on any keyring failure the
            secret is kept in process memory only.

        Args:
            payload (str): The secret to store.

        Returns:
            SecretBackend: Where the secret ended up (KEYRING or MEMORY).
        """
        if self._keyring is not None:
            try:
                self._keyring.set_password(self._service, self._account, payload)
            except Exception as exc:  # noqa: BLE001 - locked, denied, no D-Bus, ...
                logger.warning(
                    "Saving to keyring failed (%s); keeping secret in memory", type(exc).__name__
                )
                self._keyring = None
                self._remove_keyring_entry(include_legacy=False)
            else:
                self._memory = None
                return SecretBackend.KEYRING
        self._memory = payload
        return SecretBackend.MEMORY

    def load(self) -> str | None:
        """
        Function: SecretStore.load
        Description: Returns the stored secret. An entry under the current service
            wins (old entries are then removed once per process). Otherwise an entry
            under a legacy service is moved to the current service and the old one
            is deleted only after the new one was read back identically. Never
            raises; failures yield the memory value or None.

        Args:
            None

        Returns:
            str | None: The secret, or None if nothing is stored or it is unreadable.
        """
        if self._keyring is not None:
            try:
                value = self._keyring.get_password(self._service, self._account)
            except Exception as exc:  # noqa: BLE001 - load must never raise
                logger.warning("Loading from keyring failed (%s)", type(exc).__name__)
                return self._memory
            if value is not None:
                self._cleanup_legacy_once()
                return str(value)
            if self._memory is None:
                return self._migrate_legacy()
        return self._memory

    def _cleanup_legacy_once(self) -> None:
        """
        Function: SecretStore._cleanup_legacy_once
        Description: Best-effort removal of legacy entries, at most once per process.

        Args:
            None

        Returns:
            None
        """
        if self._legacy_cleaned or not self._legacy_services:
            return
        self._legacy_cleaned = True
        for legacy in self._legacy_services:
            self._remove_entry(legacy)

    def _migrate_legacy(self) -> str | None:
        """
        Function: SecretStore._migrate_legacy
        Description: Moves the first legacy entry found to the current service.
            The old entry is removed only if the new one reads back identically;
            on any failure the old entry stays and None is returned.

        Args:
            None

        Returns:
            str | None: The secret after a verified move, otherwise None.
        """
        keyring_backend = self._keyring
        if keyring_backend is None:
            return None
        for legacy in self._legacy_services:
            try:
                value = keyring_backend.get_password(legacy, self._account)
            except Exception as exc:  # noqa: BLE001 - locked keyring etc.
                logger.warning("Reading legacy keyring entry failed (%s)", type(exc).__name__)
                return None
            if value is None:
                continue
            try:
                keyring_backend.set_password(self._service, self._account, value)
                back = keyring_backend.get_password(self._service, self._account)
            except Exception as exc:  # noqa: BLE001 - keep the old entry
                logger.warning("Moving keyring entry failed (%s)", type(exc).__name__)
                return None
            if back != value:
                logger.warning("Moving keyring entry failed (verification mismatch)")
                self._remove_entry(self._service)
                return None
            self._remove_entry(legacy)
            logger.info("Moved keyring entry from legacy service")
            return str(value)
        return None

    def delete(self) -> None:
        """
        Function: SecretStore.delete
        Description: Removes the keyring entries under the current and all legacy
            services and the in-memory value. A missing entry is not an error;
            other keyring failures are logged only.

        Args:
            None

        Returns:
            None
        """
        self._memory = None
        self._remove_keyring_entry(include_legacy=True)

    def _remove_keyring_entry(self, *, include_legacy: bool) -> None:
        """
        Function: SecretStore._remove_keyring_entry
        Description: Best-effort removal of the keyring entry (and optionally the
            legacy entries) through the selected backend, even if saving to it
            failed earlier.

        Args:
            include_legacy (bool): Also remove the entries of all legacy services.

        Returns:
            None
        """
        self._remove_entry(self._service)
        if include_legacy:
            for legacy in self._legacy_services:
                self._remove_entry(legacy)

    def _remove_entry(self, service: str) -> None:
        """
        Function: SecretStore._remove_entry
        Description: Deletes one keyring entry. A missing entry is not an error;
            failures are logged by exception type only.

        Args:
            service (str): Service name of the entry.

        Returns:
            None
        """
        if self._origin is None:
            return
        try:
            self._origin.delete_password(service, self._account)
        except Exception as exc:  # noqa: BLE001 - missing entry or keyring failure
            if isinstance(exc, keyring.errors.PasswordDeleteError):
                logger.debug("No keyring entry to delete")
            else:
                logger.warning("Deleting keyring entry failed (%s)", type(exc).__name__)
