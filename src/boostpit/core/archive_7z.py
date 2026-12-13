"""py7zr-based output streams for safe 7z extraction.

Kept in its own module so that importing ``boostpit.core.archive`` does not import py7zr
(start path, ARCHITEKTUR 16.9). Only ``archive._extract_7z`` imports this module.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO

from py7zr.io import Py7zIO, WriterFactory

from boostpit.core import archive
from boostpit.errors import UnsafeArchiveError


class SizeLimitedFile(Py7zIO):
    """
    Class: SizeLimitedFile
    Description: Output stream for one 7z member that counts the bytes really
        written, enforces the global size limit and honours cancellation.

    Attributes:
        counter (list[int]): Shared one-element list holding the total bytes written.
    """

    def __init__(
        self, handle: BinaryIO, counter: list[int], cancel: threading.Event | None
    ) -> None:
        """
        Function: SizeLimitedFile.__init__
        Description: Wraps an already opened destination file.

        Args:
            handle (BinaryIO): Open destination file (binary, write).
            counter (list[int]): Shared total byte counter (one element).
            cancel (threading.Event | None): Cancel event or None.

        Returns:
            None
        """
        self._handle = handle
        self.counter = counter
        self._cancel = cancel
        self._size = 0

    def write(self, s: bytes | bytearray) -> int:
        """
        Function: SizeLimitedFile.write
        Description: Writes a block after checking cancellation and the size limit.

        Args:
            s (bytes | bytearray): Data to write.

        Returns:
            int: Number of bytes written.

        Raises:
            DownloadCancelled: If cancellation was requested.
            UnsafeArchiveError: If the total size limit is exceeded.
        """
        archive._check_cancel(self._cancel)
        self.counter[0] += len(s)
        if self.counter[0] > archive.MAX_TOTAL_UNCOMPRESSED:
            raise UnsafeArchiveError("Archive unpacks to more than the allowed size")
        self._size += len(s)
        return self._handle.write(s)

    def read(self, size: int | None = None) -> bytes:
        """
        Function: SizeLimitedFile.read
        Description: Reading back is not supported; returns no data.

        Args:
            size (int | None): Ignored.

        Returns:
            bytes: Always empty.
        """
        return b""

    def seek(self, offset: int, whence: int = 0) -> int:
        """
        Function: SizeLimitedFile.seek
        Description: Ignored; the stream is write-only and sequential.

        Args:
            offset (int): Ignored.
            whence (int): Ignored. Defaults to 0.

        Returns:
            int: Always 0.
        """
        return 0

    def flush(self) -> None:
        """
        Function: SizeLimitedFile.flush
        Description: Flushes the underlying file.

        Args:
            None

        Returns:
            None
        """
        self._handle.flush()

    def size(self) -> int:
        """
        Function: SizeLimitedFile.size
        Description: Returns the number of bytes written to this member so far.

        Args:
            None

        Returns:
            int: Bytes written.
        """
        return self._size

    def close(self) -> None:
        """
        Function: SizeLimitedFile.close
        Description: Closes the underlying file.

        Args:
            None

        Returns:
            None
        """
        self._handle.close()


class SafeWriterFactory(WriterFactory):
    """
    Class: SafeWriterFactory
    Description: py7zr writer factory that creates every output file itself, so
        the destination path is validated and size/cancel checks run in our code.

    Attributes:
        dest_root (Path): Resolved destination directory.
    """

    def __init__(
        self,
        dest_root: Path,
        progress: Callable[[str], None] | None,
        cancel: threading.Event | None,
    ) -> None:
        """
        Function: SafeWriterFactory.__init__
        Description: Stores the destination and callbacks.

        Args:
            dest_root (Path): Resolved destination directory.
            progress (Callable[[str], None] | None): Progress callback or None.
            cancel (threading.Event | None): Cancel event or None.

        Returns:
            None
        """
        self.dest_root = dest_root
        self._progress = progress
        self._cancel = cancel
        self._counter = [0]
        self._files: list[SizeLimitedFile] = []

    def create(self, filename: str) -> Py7zIO:
        """
        Function: SafeWriterFactory.create
        Description: Opens the output file for one member after path validation.

        Args:
            filename (str): Output path computed by py7zr.

        Returns:
            Py7zIO: Writable stream for the member.

        Raises:
            UnsafeArchiveError: If the path leaves the destination directory.
            DownloadCancelled: If cancellation was requested.
        """
        archive._check_cancel(self._cancel)
        path = Path(filename)
        resolved = path.resolve()
        if self.dest_root not in resolved.parents:
            raise UnsafeArchiveError(f"Archive member escapes destination: {filename!r}")
        if self._progress is not None:
            self._progress(resolved.relative_to(self.dest_root).as_posix())
        path.parent.mkdir(parents=True, exist_ok=True)
        writer = SizeLimitedFile(path.open("wb"), self._counter, self._cancel)
        self._files.append(writer)
        return writer

    def close_all(self) -> None:
        """
        Function: SafeWriterFactory.close_all
        Description: Closes every output file that is still open (error paths).

        Args:
            None

        Returns:
            None
        """
        for writer in self._files:
            writer.close()
        self._files.clear()
