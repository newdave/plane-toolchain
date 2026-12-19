"""Replace a file so that a crash leaves the old text or the new one, never a part of it.

Stdlib only: the installer scripts import this module without the package being installed.
"""

import os


def stage(temporary, data, mode=None):
    """Create temporary exclusively, never through a symlink, and flush data to disk in it.

    An explicit mode is set exactly. Without one the file gets 0644 less the umask."""
    if temporary.is_symlink():
        raise ValueError("Refusing a symlinked temporary file")
    temporary.unlink(missing_ok=True)  # left behind by an interrupted run
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(temporary, flags, 0o644 if mode is None else 0o600)
    except OSError:
        raise ValueError("Cannot create a temporary file safely") from None
    with os.fdopen(descriptor, "wb") as output:
        if mode is not None:
            os.fchmod(output.fileno(), mode)
        output.write(data)
        output.flush()
        os.fsync(output.fileno())


def write_atomic(path, data, mode=None):
    """Write data to path through a temporary file beside it, for one writer at a time.

    The temporary name is fixed, so the next write clears one that an interrupted run left."""
    temporary = path.with_name(f".{path.name}.tmp")
    try:
        stage(temporary, data, mode)
        os.replace(temporary, path)
    finally:
        if not temporary.is_symlink():
            temporary.unlink(missing_ok=True)
