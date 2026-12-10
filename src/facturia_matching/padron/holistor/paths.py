"""Resolve Holistor fixture / config paths (package data, env, repo docs)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional


_PKG_DATA = Path(__file__).resolve().parent / "data"


def package_data_dir() -> Path:
    return _PKG_DATA


def _repo_fixtures_dir() -> Optional[Path]:
    """Walk up from this file looking for docs/fixtures/holistor."""
    here = Path(__file__).resolve().parent
    for parent in [here, *here.parents]:
        candidate = parent / "docs" / "fixtures" / "holistor"
        if candidate.is_dir():
            return candidate
    return None


def resolve_holistor_file(*names: str, env_var: str = "") -> Path:
    """First existing path among env, package data, and repo fixtures.

    ``names`` are tried in order within each root (e.g. demo then legacy).
    """
    env = (os.getenv(env_var) or "").strip() if env_var else ""
    if env:
        p = Path(env)
        if p.is_file():
            return p

    roots = [_PKG_DATA]
    repo = _repo_fixtures_dir()
    if repo is not None:
        roots.append(repo)

    for root in roots:
        for name in names:
            p = root / name
            if p.is_file():
                return p

    # Stable fallback (may not exist — callers check is_file()).
    return _PKG_DATA / (names[0] if names else "missing.csv")
