"""Per-user testing profile reservations backed by process-held flock locks."""

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re

AGENT_NAME = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{0,29}")


def agent_prefix(agent):
    """Validate an agent name and return its normalized lowercase profile prefix."""
    if not isinstance(agent, str) or not AGENT_NAME.fullmatch(agent):
        raise ValueError("agent name must be 1–30 characters starting with a letter (letters, digits, '-' or '_')")
    slug = re.sub(r"[^a-z0-9-]+", "-", agent.lower()).strip("-")
    if not slug or not slug[0].isalpha():
        raise ValueError("agent name must start with a letter")
    return f"{slug}-"


def lock_path(instance):
    return Path("/run/user") / str(os.getuid()) / "waydroid-manager" / f"{instance}.lock"


def owner(instance):
    try:
        with lock_path(instance).open() as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return handle.read(128).strip() or "agent"
    except FileNotFoundError:
        pass
    return None


def reserve(instance, label):
    path = lock_path(instance)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.ftruncate(fd, 0)
        os.write(fd, label.encode())
    except BlockingIOError:
        os.close(fd)
        return None
    except BaseException:
        os.close(fd)
        raise
    return fd


@contextmanager
def lifecycle_lock(instance):
    fd = reserve(f"{instance}.lifecycle", "lifecycle")
    if fd is None:
        raise ValueError(f"instance {instance} has a lifecycle operation in progress")
    try:
        yield
    finally:
        os.close(fd)
