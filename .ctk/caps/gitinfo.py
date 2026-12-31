"""Resolve the current git SHA / branch for PR-scoped waivers."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path


def _run_git(root: Path, *args: str) -> str | None:
    try:
        out = subprocess.check_output(
            ["git", "-C", str(root), *args],
            stderr=subprocess.DEVNULL,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return out.strip() or None


def current_sha(root: str | Path | None = None) -> str | None:
    """Prefer CI-provided SHAs, then `git rev-parse HEAD`."""
    for key in ("GITHUB_SHA", "CAPS_WAIVER_SHA", "VERIFY_SHA"):
        val = os.environ.get(key)
        if val:
            return val.strip()
    if root is None:
        return None
    return _run_git(Path(root), "rev-parse", "HEAD")


def current_branch(root: str | Path | None = None) -> str | None:
    """Prefer CI-provided branch refs, then `git branch --show-current`."""
    for key in (
        "GITHUB_HEAD_REF",
        "GITHUB_REF_NAME",
        "CAPS_WAIVER_BRANCH",
        "VERIFY_BRANCH",
    ):
        val = os.environ.get(key)
        if val:
            return val.strip().removeprefix("refs/heads/")
    if root is None:
        return None
    return _run_git(Path(root), "branch", "--show-current")
