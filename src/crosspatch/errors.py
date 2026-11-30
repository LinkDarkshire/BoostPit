"""Exception hierarchy for all domain errors (see docs/ARCHITEKTUR.md section 7.1)."""

from __future__ import annotations


class CrossPatchError(Exception):
    """
    Class: CrossPatchError
    Description: Base class of all CrossPatch domain errors. Carries an English
        log message and an optional plain-language hint for the user.

    Attributes:
        user_hint (str | None): Translatable text for the user, or None.
    """

    def __init__(self, message: str, *, user_hint: str | None = None) -> None:
        """
        Function: CrossPatchError.__init__
        Description: Creates the error with a log message and an optional user hint.

        Args:
            message (str): English message intended for the log file.
            user_hint (str | None): Plain-language hint shown to the user. Defaults to None.

        Returns:
            None
        """
        super().__init__(message)
        self.user_hint = user_hint


class ConfigError(CrossPatchError):
    """
    Class: ConfigError
    Description: Configuration file cannot be read, written or is invalid.

    Attributes:
        user_hint (str | None): Inherited, see CrossPatchError.
    """


class VdfParseError(CrossPatchError):
    """
    Class: VdfParseError
    Description: A Valve KeyValues (VDF/ACF) text could not be parsed.

    Attributes:
        user_hint (str | None): Inherited, see CrossPatchError.
    """


class InvalidGameFolderError(CrossPatchError):
    """
    Class: InvalidGameFolderError
    Description: The selected folder is not a valid game installation.

    Attributes:
        user_hint (str | None): Inherited, see CrossPatchError.
    """


class LaunchError(CrossPatchError):
    """
    Class: LaunchError
    Description: The game could not be started.

    Attributes:
        user_hint (str | None): Inherited, see CrossPatchError.
    """


class UiLoadError(CrossPatchError):
    """
    Class: UiLoadError
    Description: The QML user interface could not be loaded (missing or broken QML files).

    Attributes:
        user_hint (str | None): Inherited, see CrossPatchError.
    """


class ModInfoError(CrossPatchError):
    """
    Class: ModInfoError
    Description: A mod's info.json could not be written.

    Attributes:
        user_hint (str | None): Inherited, see CrossPatchError.
    """


class ArchiveError(CrossPatchError):
    """
    Class: ArchiveError
    Description: Base class for archive handling errors.

    Attributes:
        user_hint (str | None): Inherited, see CrossPatchError.
    """


class UnsafeArchiveError(ArchiveError):
    """
    Class: UnsafeArchiveError
    Description: The archive contains unsafe entries (path traversal, symlinks, bombs).

    Attributes:
        user_hint (str | None): Inherited, see CrossPatchError.
    """


class UnsupportedArchiveError(ArchiveError):
    """
    Class: UnsupportedArchiveError
    Description: The archive format is not supported.

    Attributes:
        user_hint (str | None): Inherited, see CrossPatchError.
    """


class MissingToolError(ArchiveError):
    """
    Class: MissingToolError
    Description: A required external extraction tool is missing.

    Attributes:
        user_hint (str | None): Inherited, see CrossPatchError.
    """


class GameBananaError(CrossPatchError):
    """
    Class: GameBananaError
    Description: Base class of errors that originate from talking to GameBanana.

    Attributes:
        user_hint (str | None): Inherited, see CrossPatchError.
        retryable (bool): True if repeating the request may succeed.
    """

    def __init__(
        self, message: str, *, user_hint: str | None = None, retryable: bool = False
    ) -> None:
        """
        Function: GameBananaError.__init__
        Description: Creates the error and records whether a retry makes sense.

        Args:
            message (str): English message intended for the log file.
            user_hint (str | None): Plain-language hint for the user. Defaults to None.
            retryable (bool): True if a retry may succeed. Defaults to False.

        Returns:
            None
        """
        super().__init__(message, user_hint=user_hint)
        self.retryable = retryable


class NetworkError(GameBananaError):
    """
    Class: NetworkError
    Description: Connection failure or timeout; always retryable by default.

    Attributes:
        retryable (bool): Defaults to True.
    """

    def __init__(
        self, message: str, *, user_hint: str | None = None, retryable: bool = True
    ) -> None:
        """
        Function: NetworkError.__init__
        Description: Creates a network error that is retryable unless stated otherwise.

        Args:
            message (str): English message intended for the log file.
            user_hint (str | None): Plain-language hint for the user. Defaults to None.
            retryable (bool): True if a retry may succeed. Defaults to True.

        Returns:
            None
        """
        super().__init__(message, user_hint=user_hint, retryable=retryable)


class ApiError(GameBananaError):
    """
    Class: ApiError
    Description: GameBanana answered with an error or an unparsable response.

    Attributes:
        status (int | None): HTTP status code, if known.
        code (str | None): GameBanana error code (for example "RATE_LIMITED"), if known.
    """

    def __init__(
        self,
        message: str,
        *,
        user_hint: str | None = None,
        retryable: bool = False,
        status: int | None = None,
        code: str | None = None,
    ) -> None:
        """
        Function: ApiError.__init__
        Description: Creates the API error with optional HTTP status and error code.

        Args:
            message (str): English message intended for the log file.
            user_hint (str | None): Plain-language hint for the user. Defaults to None.
            retryable (bool): True if a retry may succeed. Defaults to False.
            status (int | None): HTTP status code. Defaults to None.
            code (str | None): GameBanana error code. Defaults to None.

        Returns:
            None
        """
        super().__init__(message, user_hint=user_hint, retryable=retryable)
        self.status = status
        self.code = code


class OneClickUrlError(CrossPatchError):
    """
    Class: OneClickUrlError
    Description: A crosspatch: URL is malformed or fails validation.

    Attributes:
        user_hint (str | None): Inherited, see CrossPatchError.
    """


class DownloadError(CrossPatchError):
    """
    Class: DownloadError
    Description: A download failed.

    Attributes:
        user_hint (str | None): Inherited, see CrossPatchError.
    """


class DownloadCancelled(DownloadError):  # noqa: N818 - name fixed by the architecture
    """
    Class: DownloadCancelled
    Description: The user cancelled a download or extraction.

    Attributes:
        user_hint (str | None): Inherited, see CrossPatchError.
    """


class UrlHandlerError(CrossPatchError):
    """
    Class: UrlHandlerError
    Description: The crosspatch: URL handler could not be registered.

    Attributes:
        user_hint (str | None): Inherited, see CrossPatchError.
    """


class LoginError(GameBananaError):
    """
    Class: LoginError
    Description: Base class of all sign-in errors.

    Attributes:
        retryable (bool): Inherited, see GameBananaError.
    """


class InvalidCredentialsError(LoginError):
    """
    Class: InvalidCredentialsError
    Description: Unknown user name or wrong password; never retryable.

    Attributes:
        retryable (bool): Inherited, see GameBananaError.
    """


class LoginChallengeError(LoginError):
    """
    Class: LoginChallengeError
    Description: Two-factor, captcha or e-mail confirmation is required.

    Attributes:
        retryable (bool): Inherited, see GameBananaError.
    """


class LoginUnavailableError(LoginError):
    """
    Class: LoginUnavailableError
    Description: Login endpoint is missing or its schema changed; login gets disabled.

    Attributes:
        retryable (bool): Inherited, see GameBananaError.
    """


class SessionExpiredError(LoginError):
    """
    Class: SessionExpiredError
    Description: The stored GameBanana session is no longer valid.

    Attributes:
        retryable (bool): Inherited, see GameBananaError.
    """


class SecretStoreError(CrossPatchError):
    """
    Class: SecretStoreError
    Description: The system keyring is unavailable, locked or refused access.

    Attributes:
        user_hint (str | None): Inherited, see CrossPatchError.
    """


class ParserError(CrossPatchError):
    """
    Class: ParserError
    Description: The external pak parser failed fatally (start failure, exit code 1,
        timeout, oversized or invalid output). Partially unreadable archives are
        not an error, they are reported in the parse report.

    Attributes:
        user_hint (str | None): Inherited, see CrossPatchError.
    """


class InstallError(CrossPatchError):
    """
    Class: InstallError
    Description: A mod could not be installed (invalid input, unsuitable item or
        file system problem). The mods folder is left unchanged.

    Attributes:
        user_hint (str | None): Inherited, see CrossPatchError.
    """


class ImageDecodeError(CrossPatchError):
    """
    Class: ImageDecodeError
    Description: A preview image could not be decoded (unsupported format, damaged
        data or exceeded size limits). Never shown to the user, the placeholder stays.

    Attributes:
        user_hint (str | None): Inherited, see CrossPatchError.
    """
