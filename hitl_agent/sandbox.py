"""Confines tool file access to one directory."""

from __future__ import annotations

import re
from pathlib import Path

_WINDOWS_RESERVED = re.compile(r"^(con|conin\$|conout\$|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?$", re.IGNORECASE)
MAX_PATH_CHARS = 240


class SandboxError(ValueError):
    """A path that would leave, or cannot safely name a file inside, the sandbox."""


class Sandbox:
    def __init__(self, root: Path) -> None:
        root.mkdir(parents=True, exist_ok=True)
        self.root = root.resolve()

    def resolve(self, relative: str) -> Path:
        """Return the real path for `relative`, or raise SandboxError.

        Rules are the same on every platform, so a path judged here is not
        judged differently on the machine a transcript was made on.
        """
        if not isinstance(relative, str) or not relative.strip():
            raise SandboxError("path is empty")
        if len(relative) > MAX_PATH_CHARS:
            raise SandboxError("path is too long")
        if "\x00" in relative:
            raise SandboxError("path contains a NUL byte")
        unified = relative.replace("\\", "/")
        if unified.startswith("/"):
            raise SandboxError("absolute paths are not allowed")
        if ":" in unified:
            raise SandboxError("drive letters and alternate data streams are not allowed")
        parts = unified.split("/")
        if ".." in parts:
            raise SandboxError("parent directory segments are not allowed")
        for part in parts:
            # Windows silently drops trailing dots and spaces, so "..  " and
            # "a. " can name something other than what they look like.
            if part != part.rstrip(" .") and part != ".":
                raise SandboxError("path segments may not end in a dot or a space")
            if _WINDOWS_RESERVED.match(part):
                raise SandboxError("reserved device names are not allowed")
        candidate = (self.root / unified).resolve()
        if candidate == self.root or not candidate.is_relative_to(self.root):
            raise SandboxError("path resolves outside the sandbox")
        return candidate
