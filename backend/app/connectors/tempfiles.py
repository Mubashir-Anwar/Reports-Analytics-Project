"""Folders in the system's temporary folder (TMPDIR; TEMP / TMP on Windows), and what people read when it cannot be used.

Database files, uploads and scripts need a file on disk for a moment. When the folder is missing, full or closed to the
service's account, every such place says the same thing; the folder's path goes to the service log only.
"""
from __future__ import annotations

import logging
import os
import shutil
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from backend.app.connectors.errors import ConnectorQueryError

LOG = logging.getLogger("reporting.temp")
MESSAGE = ("The server cannot write to its temporary folder. Ask an administrator to give the service's account a "
           "writable temporary folder (TMPDIR, or TEMP and TMP on Windows) with free space, then try again")


class TempFolderError(ConnectorQueryError, ValueError):
    """The temporary folder cannot be used. A ValueError too: scripts, pipelines and imports answer with those."""


def problem(exc: OSError) -> TempFolderError:
    LOG.error("The temporary folder cannot be used: %s", exc)
    return TempFolderError(MESSAGE)


def make_folder(prefix: str) -> str:
    """A new folder only this account can read. The caller removes it."""
    try:
        return tempfile.mkdtemp(prefix=prefix)
    except OSError as exc:
        raise problem(exc) from None


@contextmanager
def folder(prefix: str = "rs-") -> Iterator[str]:
    """A new folder for the length of a `with`; removed afterwards, also after an error."""
    path = make_folder(prefix)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def cache_root(name: str) -> Path:
    """A folder that stays between calls, under a name of our own: on a machine shared with other people it carries the
    account's number, and a folder (or a link) that somebody else put there first is refused."""
    own = f"{name}-{os.getuid()}" if hasattr(os, "getuid") else name
    try:
        path = Path(tempfile.gettempdir()) / own
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        found = path.lstat()
        if not stat.S_ISDIR(found.st_mode) or (hasattr(os, "getuid") and found.st_uid != os.getuid()):
            raise PermissionError(f"{path} belongs to somebody else")
        if hasattr(os, "getuid") and found.st_mode & 0o077:
            path.chmod(0o700)
    except OSError as exc:
        raise problem(exc) from None
    return path
