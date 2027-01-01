"""Entrées privées et création exclusive des pièces hors dépôt."""

from contextlib import contextmanager
import os
from pathlib import Path

from benchmark.storage import _private, _root_path

from .codec import MAX_BYTES, decode, require


@contextmanager
def _file(path, *, create):
    root = _root_path(Path(path).parent)
    _private(root.lstat(), directory=True)
    flags = (os.O_WRONLY | os.O_CREAT | os.O_EXCL) if create else (os.O_RDONLY | os.O_NONBLOCK)
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        _private(os.fstat(directory), directory=True)
        require(os.path.samestat(root.lstat(), os.fstat(directory)), "invalid_output")
        fd = os.open(path.name, flags | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        with os.fdopen(fd, "wb" if create else "rb") as stream:
            _private(os.fstat(fd))
            yield stream
    finally:
        os.close(directory)


def read_bytes(path):
    with _file(path, create=False) as stream:
        initial = os.fstat(stream.fileno())
        content = stream.read(MAX_BYTES + 1)
        final = os.fstat(stream.fileno())
        require(len(content) == initial.st_size == final.st_size <= MAX_BYTES
                and initial.st_mtime_ns == final.st_mtime_ns, "invalid_private_input")
    return content


def read(path):
    return decode(read_bytes(path))


def write(path, content):
    with _file(path, create=True) as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
